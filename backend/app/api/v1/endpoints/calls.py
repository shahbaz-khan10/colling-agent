"""Phone calls (Phase 8).

Everything needs the X-API-Key header except the provider's webhooks, which are
checked by the provider's signature, and its audio WebSocket, which needs a
token that only we can issue."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query, Request, Response, WebSocket, status
from fastapi.responses import StreamingResponse

from app.core.exceptions import AppError, NotFoundError
from app.models import Call, CallDirection, CallStatus, MessageRole
from app.telephony.numbers import normalize
from app.telephony.providers.twilio import TwilioProvider
from app.telephony.runtime import CallServiceDep, RuntimeDep, TelephonyRuntime, require_key
from app.telephony.schemas import (
    CallDetail,
    CallList,
    CallRead,
    OutboundCallRequest,
    TranscriptLine,
    TransferRequest,
)

# Not behind the key: checked by signature or token.
webhooks = APIRouter(prefix="/calls", tags=["calls"])
secured = APIRouter(prefix="/calls", tags=["calls"], dependencies=[Depends(require_key)])


class WebhookRejectedError(AppError):
    status_code = 403
    code = "invalid_signature"


def _read(call: Call) -> CallRead:
    out = CallRead.model_validate(call)
    out.recording_available = call.recording_name is not None and call.ended_at is not None
    return out


@secured.post(
    "/outbound",
    response_model=CallRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Call a customer who agreed to it",
    responses={
        200: {"description": "This Idempotency-Key already created the call", "model": CallRead},
        403: {"description": "On the do-not-call list, outside calling hours, or a number that may not be called"},
        409: {"description": "A call to this number is already in progress"},
        429: {"description": "Rate limit or capacity reached"},
        503: {"description": "Telephony or the voice engine is not available"},
    },
)
async def start_outbound_call(
    body: OutboundCallRequest,
    service: CallServiceDep,
    response: Response,
    idempotency_key: Annotated[str | None, Header(max_length=100)] = None,
) -> CallRead:
    call, created = await service.place_call(body, idempotency_key=idempotency_key)
    if not created:
        response.status_code = status.HTTP_200_OK
    return _read(call)


@secured.get("", response_model=CallList, summary="Call history")
async def list_calls(
    runtime: RuntimeDep,
    direction: CallDirection | None = None,
    status: CallStatus | None = None,  # noqa: A002
    phone_number: Annotated[str | None, Query(max_length=30)] = None,
    lead_id: uuid.UUID | None = None,
    active: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CallList:
    items, total = await runtime.store.list(
        direction=direction, status=status, lead_id=lead_id, active=active, limit=limit, offset=offset,
        phone_number=normalize(phone_number, runtime.settings) if phone_number else None,
    )
    return CallList(items=[_read(c) for c in items], total=total)


@secured.get("/{call_id}", response_model=CallDetail, summary="One call, with what was said")
async def get_call(call_id: uuid.UUID, runtime: RuntimeDep, request: Request) -> CallDetail:
    call = await runtime.store.get(call_id)
    lines: list[TranscriptLine] = []
    if call.conversation_id is not None:
        messages = await request.app.state.ai.conversations.store.messages(call.conversation_id, limit=500)
        lines = [
            TranscriptLine(role="customer" if m.role is MessageRole.USER else "agent", text=m.content, at=m.created_at)
            for m in messages
        ]
    return CallDetail(**_read(call).model_dump(), consent=call.consent, transcript=lines)


async def _after(runtime: TelephonyRuntime, call_id: uuid.UUID) -> CallRead:
    return _read(await runtime.store.get(call_id))


@secured.post("/{call_id}/hangup", response_model=CallRead, status_code=202, summary="End a call")
async def hang_up(call_id: uuid.UUID, service: CallServiceDep, runtime: RuntimeDep) -> CallRead:
    await runtime.store.get(call_id)
    await service.hangup(call_id)
    return await _after(runtime, call_id)


@secured.post(
    "/{call_id}/transfer",
    response_model=CallRead,
    status_code=202,
    summary="Ring a human colleague and hand the call over",
    description="`handoff_status` becomes `completed` only when the colleague has answered. "
    "If nobody answers, the AI continues the conversation.",
)
async def transfer(call_id: uuid.UUID, service: CallServiceDep, runtime: RuntimeDep, body: TransferRequest | None = None) -> CallRead:
    await runtime.store.get(call_id)
    await service.transfer(call_id, body.target if body else None)
    return await _after(runtime, call_id)


@secured.post("/{call_id}/hold", response_model=CallRead, summary="Put a call on hold (Asterisk)")
async def hold(call_id: uuid.UUID, service: CallServiceDep, runtime: RuntimeDep) -> CallRead:
    await runtime.store.get(call_id)
    await service.hold(call_id)
    return await _after(runtime, call_id)


@secured.post("/{call_id}/resume", response_model=CallRead, summary="Continue a call that is on hold")
async def resume(call_id: uuid.UUID, service: CallServiceDep, runtime: RuntimeDep) -> CallRead:
    await runtime.store.get(call_id)
    await service.resume(call_id)
    return await _after(runtime, call_id)


async def _recording(call_id: uuid.UUID, runtime: TelephonyRuntime) -> Call:
    call = await runtime.store.get(call_id)
    if call.recording_name is None or call.ended_at is None:
        raise NotFoundError("This call has no recording.")
    return call


@secured.get("/{call_id}/recording", summary="Download a recording (WAV)", response_class=StreamingResponse)
async def get_recording(call_id: uuid.UUID, service: CallServiceDep, runtime: RuntimeDep) -> StreamingResponse:
    call = await _recording(call_id, runtime)
    chunks = service.provider.read_recording(call.recording_name or "")
    first = await anext(aiter(chunks), b"")  # errors must surface before the response starts

    async def body():  # type: ignore[no-untyped-def]
        yield first
        async for chunk in chunks:
            yield chunk

    return StreamingResponse(body(), media_type="audio/wav", headers={"Cache-Control": "no-store"})


@secured.delete("/{call_id}/recording", status_code=204, summary="Delete a recording now")
async def delete_recording(call_id: uuid.UUID, service: CallServiceDep, runtime: RuntimeDep) -> Response:
    await service.delete_recording(await _recording(call_id, runtime))
    return Response(status_code=204)


# --- provider webhooks ------------------------------------------------------------------------


async def _signed_form(request: Request, service: CallServiceDep) -> tuple[TwilioProvider, dict[str, str]]:
    provider = service.provider
    if not isinstance(provider, TwilioProvider):
        # Asterisk reports calls over our own connection to it; nothing may be posted here.
        raise NotFoundError("The configured telephony provider does not use webhooks.")
    async with request.form(max_files=0, max_fields=100) as form:
        params = {k: v for k, v in form.items() if isinstance(v, str)}
    given = request.headers.get("x-twilio-signature")
    if not provider.is_authentic(request.url.path, request.url.query, params, given):
        raise WebhookRejectedError("The webhook signature is missing or wrong.")
    return provider, params


SignedForm = Annotated[tuple[TwilioProvider, dict[str, str]], Depends(_signed_form)]


@webhooks.post("/inbound/webhook", summary="Incoming call (called by Twilio)", response_class=Response)
async def inbound_webhook(signed: SignedForm) -> Response:
    provider, params = signed
    return Response(await provider.incoming(params), media_type="application/xml")


@webhooks.post("/{call_id}/webhook/{kind}", summary="Call progress (called by Twilio)", response_class=Response)
async def progress_webhook(
    call_id: uuid.UUID,
    kind: Literal["answered", "status", "transfer-status", "transfer-result"],
    signed: SignedForm,
) -> Response:
    provider, params = signed
    return Response(await provider.webhook(call_id, kind, params), media_type="application/xml")


@webhooks.websocket("/media")
async def media_stream(ws: WebSocket) -> None:
    service = ws.app.state.telephony.service
    if service is None or not isinstance(service.provider, TwilioProvider):
        return await ws.close(code=1008)
    await ws.accept()
    await service.provider.serve_media(ws)

