"""AI brain endpoints: chat, conversations, models and model health."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import StreamingResponse

from app.ai.providers import LLMError
from app.ai.runtime import ConversationServiceDep, LLMServiceDep
from app.ai.schemas import (
    AIHealthResponse,
    ChatRequest,
    ChatResponse,
    ConversationCreate,
    ConversationList,
    ConversationRead,
    GuardrailRead,
    KnowledgeSourceRead,
    KnowledgeUsedRead,
    LatencyRead,
    MessageList,
    MessageRead,
    ModelRead,
    ModelsResponse,
    TokenUsageRead,
)
from app.ai.services import TurnResult
from app.ai.providers.ollama_provider import normalize_model_name
from app.api.deps import SettingsDep
from app.core.exceptions import AppError, NotFoundError
from app.core.logging import get_logger, request_id_ctx
from app.models import ConversationChannel, ResponseMode

logger = get_logger(__name__)

router = APIRouter(prefix="/ai", tags=["ai"])


async def _public_conversation(conversation_id: uuid.UUID, service: ConversationServiceDep) -> uuid.UUID:
    """These endpoints need no sign-in, so phone calls with customers are not available here."""
    if (await service.store.get(conversation_id)).channel is ConversationChannel.PHONE:
        raise NotFoundError("Phone calls are shown in the CRM.")
    return conversation_id


PublicId = Annotated[uuid.UUID, Depends(_public_conversation)]


def _chat_response(turn: TurnResult) -> ChatResponse:
    meta = turn.assistant_message.meta or {}
    usage = None
    if turn.result is not None and turn.result.usage is not None:
        u = turn.result.usage
        usage = TokenUsageRead(
            prompt_tokens=u.prompt_tokens, completion_tokens=u.completion_tokens, total_tokens=u.total_tokens
        )
    return ChatResponse(
        conversation_id=turn.conversation.id,
        user_message=MessageRead.model_validate(turn.user_message),
        reply=MessageRead.model_validate(turn.assistant_message),
        model=turn.assistant_message.model or "",
        usage=usage,
        latency=LatencyRead(
            total_ms=turn.total_ms, model_ms=turn.model_ms, first_token_ms=turn.first_token_ms
        ),
        guardrails=GuardrailRead(
            triggered=turn.outcome.guardrail_triggered,
            rules=turn.outcome.triggered_rules,
            truncated=turn.outcome.truncated,
        ),
        knowledge=KnowledgeUsedRead(
            snippets=meta.get("knowledge_snippets", 0),
            retrieval_ms=meta.get("knowledge_ms"),
            products=meta.get("knowledge_products", []),
            sources=[KnowledgeSourceRead.model_validate(s) for s in meta.get("knowledge_sources", [])],
        ),
    )


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


@router.post(
    "/chat",
    response_model=ChatResponse,
    summary="Send a message and get the assistant's reply",
    responses={
        200: {"description": "JSON reply, or `text/event-stream` when `stream` is true"},
        404: {"description": "Conversation not found"},
        503: {"description": "Model server unreachable or model not installed"},
        504: {"description": "Model did not answer in time"},
    },
)
async def chat(body: ChatRequest, service: ConversationServiceDep) -> Any:
    if not body.stream:
        turn = await service.chat(
            body.message, conversation_id=body.conversation_id, mode=body.mode, channel=body.channel
        )
        return _chat_response(turn)

    events = service.chat_stream(
        body.message, conversation_id=body.conversation_id, mode=body.mode, channel=body.channel
    )
    # Pull the first event now so validation, "not found" and "model missing"
    # errors become normal JSON error responses instead of a broken stream.
    first_event, first_payload = await anext(events)
    request_id = request_id_ctx.get()

    async def body_iter() -> AsyncIterator[str]:
        token = request_id_ctx.set(request_id)
        try:
            yield _sse(
                "start",
                {"conversation_id": str(first_payload.id), "model": service.llm.model},
            )
            async for event, payload in events:
                if event == "delta":
                    yield _sse("delta", {"text": payload})
                elif event == "done":
                    yield _sse("done", _chat_response(payload).model_dump(mode="json"))
        except (LLMError, AppError) as exc:
            yield _sse("error", {"code": exc.code, "message": exc.message, "request_id": request_id})
        except Exception:
            logger.exception("Unhandled error during streamed chat")
            yield _sse(
                "error",
                {"code": "internal_error", "message": "An unexpected error occurred", "request_id": request_id},
            )
        finally:
            await events.aclose()
            request_id_ctx.reset(token)

    assert first_event == "start"
    return StreamingResponse(
        body_iter(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/conversations",
    response_model=ConversationRead,
    status_code=status.HTTP_201_CREATED,
    summary="Start a new, empty conversation",
)
async def create_conversation(body: ConversationCreate, service: ConversationServiceDep) -> ConversationRead:
    conversation = await service.store.create(
        mode=body.mode, channel=body.channel, title=body.title, external_ref=body.external_ref
    )
    return ConversationRead.model_validate(conversation)


@router.get("/conversations", response_model=ConversationList, summary="List recent conversations")
async def list_conversations(
    service: ConversationServiceDep,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> ConversationList:
    items, total = await service.store.list(limit=limit, offset=offset)
    return ConversationList(
        items=[ConversationRead.model_validate(c) for c in items], total=total, limit=limit, offset=offset
    )


@router.get("/conversations/{conversation_id}", response_model=ConversationRead, summary="Get a conversation")
async def get_conversation(conversation_id: PublicId, service: ConversationServiceDep) -> ConversationRead:
    return ConversationRead.model_validate(await service.store.get(conversation_id))


@router.get(
    "/conversations/{conversation_id}/messages",
    response_model=MessageList,
    summary="Messages of one conversation, oldest first",
)
async def get_messages(
    conversation_id: PublicId,
    service: ConversationServiceDep,
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> MessageList:
    messages = await service.store.messages(conversation_id, limit=limit, offset=offset)
    return MessageList(
        conversation_id=conversation_id, items=[MessageRead.model_validate(m) for m in messages]
    )


@router.post(
    "/conversations/{conversation_id}/reset",
    response_model=ConversationRead,
    summary="Clear all messages but keep the conversation",
)
async def reset_conversation(conversation_id: PublicId, service: ConversationServiceDep) -> ConversationRead:
    return ConversationRead.model_validate(await service.store.reset(conversation_id))


@router.delete(
    "/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a conversation and its messages",
)
async def delete_conversation(conversation_id: PublicId, service: ConversationServiceDep) -> Response:
    await service.store.delete(conversation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/models",
    response_model=ModelsResponse,
    summary="Models installed in the provider",
    responses={503: {"description": "Model server unreachable"}},
)
async def list_models(llm: LLMServiceDep) -> ModelsResponse:
    models = await llm.models()
    configured = normalize_model_name(llm.model)
    items = [
        ModelRead(
            name=m.name,
            size_bytes=m.size_bytes,
            family=m.family,
            parameter_size=m.parameter_size,
            quantization=m.quantization,
            capabilities=list(m.capabilities) if m.capabilities is not None else None,
            context_length=m.context_length,
            is_configured=normalize_model_name(m.name) == configured,
        )
        for m in models
    ]
    return ModelsResponse(
        provider=llm.provider.name,
        configured_model=llm.model,
        configured_model_installed=any(i.is_configured for i in items),
        models=items,
    )


@router.get(
    "/health",
    response_model=AIHealthResponse,
    summary="Model server and configured-model status",
    responses={503: {"model": AIHealthResponse, "description": "Provider unreachable or model unavailable"}},
)
async def ai_health(llm: LLMServiceDep, settings: SettingsDep, response: Response) -> AIHealthResponse:
    s = await llm.status()
    if s.status != "ok":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return AIHealthResponse(
        status=s.status,  # type: ignore[arg-type]
        provider=s.provider,
        provider_reachable=s.provider_reachable,
        provider_version=s.provider_version,
        model=s.model,
        model_available=s.model_available,
        model_loaded=s.model_loaded,
        capabilities=list(s.capabilities) if s.capabilities is not None else None,
        streaming_enabled=settings.ai_streaming_enabled,
        default_mode=ResponseMode.PHONE,
        english_variant=settings.ai_english_variant,
        latency_ms=s.latency_ms,
        message=s.message,
    )
