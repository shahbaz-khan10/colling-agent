"""The AI brain's turn loop: context → prompt → model → guardrails → storage.

One turn:
  1. Load the conversation and its last N messages (AI_CONTEXT_MESSAGES).
  2. Ask the knowledge retriever for verified facts (the product catalogue, Phase 6).
  3. Build the system prompt for the conversation's response mode.
  4. Generate (complete or streamed).
  5. Shape the reply: plain speech, length limits, unverified-claim checks.
  6. Store the user message and the final reply together.

Turns on the same conversation are serialised with a per-conversation lock,
so concurrent requests cannot interleave history. Nothing is stored when
generation fails, so a retry does not duplicate the user's message.
"""

from __future__ import annotations

import asyncio
import time
import uuid
import weakref
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from dataclasses import dataclass, replace
from typing import Any

from app.ai.knowledge import KnowledgeRetriever, KnowledgeSnippet
from app.ai.prompts import Persona, ResponseLimits, build_system_prompt
from app.ai.providers import ChatMessage, ChatResult, LLMError
from app.ai.safety import PolicyOutcome, ResponseShaper, VerifiedFacts
from app.ai.services.conversation_store import AssistantReply, ConversationStore
from app.ai.services.llm_service import LLMService
from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.sales.service import SalesService, TurnPlan
from app.models import Conversation, ConversationChannel, ConversationMessage, MessageRole, ResponseMode

logger = get_logger("app.ai.conversation")

# Text chat may run a little longer than a spoken reply.
_CHAT_MODE_MULTIPLIER = 3
_WHOLE = 1000  # messages; far more than a call has


class MessageTooLongError(AppError):
    status_code = 422
    code = "message_too_long"


class TurnSupersededError(AppError):
    """The caller withdrew the turn before it was saved (e.g. the customer kept talking)."""

    status_code = 409
    code = "turn_superseded"


class StreamingDisabledError(AppError):
    status_code = 400
    code = "streaming_disabled"


@dataclass
class TurnResult:
    conversation: Conversation
    user_message: ConversationMessage
    assistant_message: ConversationMessage
    outcome: PolicyOutcome
    result: ChatResult | None
    total_ms: float
    model_ms: float
    first_token_ms: float | None


@dataclass
class _Prepared:
    conversation: Conversation
    messages: list[ChatMessage]
    shaper: ResponseShaper
    knowledge: list[KnowledgeSnippet]
    knowledge_ms: float
    plan: TurnPlan | None = None

    @property
    def knowledge_used(self) -> int:
        return len(self.knowledge)


class ConversationService:
    def __init__(
        self,
        *,
        llm: LLMService,
        store: ConversationStore,
        knowledge: KnowledgeRetriever,
        settings: Settings,
        sales: SalesService | None = None,
    ) -> None:
        self.sales = sales
        if sales is not None:
            store.on_change = sales.on_messages_changed
        self.llm = llm
        self.store = store
        self.knowledge = knowledge
        self.settings = settings
        self._locks: weakref.WeakValueDictionary[uuid.UUID, asyncio.Lock] = weakref.WeakValueDictionary()

    # --- helpers ----------------------------------------------------------------

    def _lock_for(self, conversation_id: uuid.UUID) -> asyncio.Lock:
        lock = self._locks.get(conversation_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[conversation_id] = lock
        return lock

    def persona(self) -> Persona:
        s = self.settings
        return Persona(
            assistant_name=s.ai_assistant_name.strip(),
            company_name=s.ai_company_name.strip(),
            assistant_name_urdu=s.ai_assistant_name_urdu.strip(),
            english_variant=s.ai_english_variant,
        )

    def limits(self, mode: ResponseMode) -> ResponseLimits:
        s = self.settings
        factor = 1 if mode is ResponseMode.PHONE else _CHAT_MODE_MULTIPLIER
        return ResponseLimits(
            max_sentences=s.ai_phone_max_sentences * factor, max_chars=s.ai_phone_max_chars * factor
        )

    def _validate_text(self, text: str) -> str:
        text = text.strip()
        if len(text) > self.settings.ai_max_input_chars:
            raise MessageTooLongError(
                f"Message is too long ({len(text)} characters). "
                f"The limit is {self.settings.ai_max_input_chars}."
            )
        return text

    async def _resolve(
        self, conversation_id: uuid.UUID | None, mode: ResponseMode | None, channel: ConversationChannel
    ) -> Conversation:
        if conversation_id is not None:
            return await self.store.get(conversation_id)
        return await self.store.create(mode=mode or ResponseMode.PHONE, channel=channel)

    async def _prepare(self, conversation: Conversation, text: str, call_context: str | None = None) -> _Prepared:
        limit = self.settings.ai_context_messages
        # The sales state needs the whole conversation; the model gets the recent part.
        everything = await self.store.context(conversation.id, _WHOLE if self.sales else limit)
        history = everything[-limit:] if limit else []
        while history and history[0].role is not MessageRole.USER:
            history.pop(0)
        started = time.perf_counter()
        try:
            snippets = await self.knowledge.retrieve(text, conversation_id=conversation.id, history=history)
        except Exception:
            # Knowledge must never break the conversation: answer without it
            # (every product detail is then treated as unknown).
            logger.exception("Knowledge retrieval failed", extra={"conversation_id": str(conversation.id)})
            snippets = []
        plan: TurnPlan | None = None
        if self.sales is not None:
            try:
                plan = await self.sales.plan(text, everything, snippets, conversation_id=conversation.id, focus=call_context)
                snippets = plan.snippets
            except Exception:
                logger.exception("Sales guidance failed", extra={"conversation_id": str(conversation.id)})
        knowledge_ms = round((time.perf_counter() - started) * 1000, 2)
        limits = self.limits(conversation.response_mode)
        turn_parts: list[str] = []
        system = build_system_prompt(
            persona=self.persona(),
            mode=conversation.response_mode.value,  # type: ignore[arg-type]
            limits=limits,
            knowledge=snippets,
            call_context=call_context,
            sales_guidance=plan.guidance if plan else None,
            per_turn=turn_parts,
        )
        # The unchanged rules first, then the conversation, then this turn's knowledge: the
        # model keeps its work on everything before this turn's part (see build_system_prompt).
        messages = [ChatMessage("system", system)]
        messages += [ChatMessage(m.role.value, m.content) for m in history]  # type: ignore[arg-type]
        messages.append(ChatMessage("system", "\n\n".join(turn_parts)))
        messages.append(ChatMessage("user", text))
        catalogue = any(s.product_id or s.kind != "fact" for s in snippets)
        facts = VerifiedFacts.from_snippets(snippets) if catalogue else None
        if facts is not None and plan is not None:
            facts = replace(facts, budget=plan.budget)
        shaper = ResponseShaper(
            max_sentences=limits.max_sentences,
            max_chars=limits.max_chars,
            has_verified_knowledge=bool(snippets),
            # Catalogue knowledge: every price/discount/stock claim must match it.
            facts=facts,
            unwanted=plan.unwanted if plan else None,
            instead=plan.instead if plan else None,
            roman_urdu=bool(plan and plan.meta.get("language") in ("roman_ur", "ur")),
        )
        return _Prepared(conversation, messages, shaper, snippets, knowledge_ms, plan)

    def _reply(
        self,
        outcome: PolicyOutcome,
        result: ChatResult | None,
        *,
        mode: ResponseMode,
        total_ms: float,
        first_token_ms: float | None,
        streamed: bool,
        knowledge: list[KnowledgeSnippet],
        knowledge_ms: float,
        plan: TurnPlan | None = None,
    ) -> AssistantReply:
        meta: dict[str, Any] = {
            "mode": mode.value,
            "streamed": streamed,
            "guardrail_rules": outcome.triggered_rules,
            "truncated": outcome.truncated,
            "knowledge_snippets": len(knowledge),
            "knowledge_ms": knowledge_ms,
            # What the reply was based on (product facts vs. AI wording stay separable).
            "knowledge_sources": [
                {"source": k.source, "kind": k.kind, "product_id": k.product_id, **k.meta} for k in knowledge
            ],
            "knowledge_products": list(dict.fromkeys(k.product_id for k in knowledge if k.product_id)),
            "first_token_ms": first_token_ms,
        }
        if plan is not None:
            meta["sales"] = plan.meta | {"left_out": outcome.left_out}
        if result is not None:
            meta["provider_timings_ms"] = {
                "load": result.timings.load_ms,
                "prompt_eval": result.timings.prompt_eval_ms,
                "generation": result.timings.generation_ms,
                "total": result.timings.total_ms,
            }
        finish = result.finish_reason if result else None
        if outcome.guardrail_triggered:
            finish = "guardrail"
        elif outcome.truncated:
            finish = "length_limit"
        return AssistantReply(
            content=outcome.text,
            model=result.model if result else self.llm.model,
            prompt_tokens=result.usage.prompt_tokens if result and result.usage else None,
            completion_tokens=result.usage.completion_tokens if result and result.usage else None,
            latency_ms=total_ms,
            finish_reason=finish,
            meta=meta,
        )

    def _log_turn(self, conversation_id: uuid.UUID, outcome: PolicyOutcome) -> None:
        if outcome.guardrail_triggered:
            logger.warning(
                "Guardrail replaced part of a reply",
                extra={"conversation_id": str(conversation_id), "rules": outcome.triggered_rules, "blocked": outcome.blocked},
            )

    # --- public API -----------------------------------------------------------------

    async def chat(
        self,
        text: str,
        *,
        conversation_id: uuid.UUID | None = None,
        mode: ResponseMode | None = None,
        channel: ConversationChannel = ConversationChannel.API,
        before_commit: Callable[[], bool] | None = None,
        call_context: str | None = None,
    ) -> TurnResult:
        """`call_context` tells the model about the phone call it is on. `before_commit` runs just before the exchange is saved; returning False
        drops the turn (nothing is stored) and raises TurnSupersededError."""
        text = self._validate_text(text)
        started = time.perf_counter()
        await self.llm.ensure_ready()
        conversation = await self._resolve(conversation_id, mode, channel)
        async with self._lock_for(conversation.id):
            prepared = await self._prepare(conversation, text, call_context)
            result: ChatResult | None = None
            model_ms = 0.0
            if prepared.plan is not None and prepared.plan.reply is not None:
                outcome = PolicyOutcome(text=prepared.plan.reply)
            else:
                result, metrics = await self.llm.generate(prepared.messages)
                model_ms = metrics.wall_ms
                outcome = prepared.shaper.shape(result.content)
            total_ms = round((time.perf_counter() - started) * 1000, 2)
            reply = self._reply(
                outcome,
                result,
                mode=conversation.response_mode,
                total_ms=total_ms,
                first_token_ms=None,
                streamed=False,
                knowledge=prepared.knowledge,
                knowledge_ms=prepared.knowledge_ms, plan=prepared.plan,
            )
            if before_commit is not None and not before_commit():
                raise TurnSupersededError("The turn was withdrawn before it was saved.")
            conversation, user_msg, assistant_msg = await self.store.append_exchange(
                conversation.id, text, reply
            )
        self._log_turn(conversation.id, outcome)
        return TurnResult(
            conversation, user_msg, assistant_msg, outcome, result, total_ms, model_ms, None
        )

    async def chat_stream(
        self,
        text: str,
        *,
        conversation_id: uuid.UUID | None = None,
        mode: ResponseMode | None = None,
        channel: ConversationChannel = ConversationChannel.API,
        before_commit: Callable[[], bool] | None = None,
        call_context: str | None = None,
    ) -> AsyncIterator[tuple[str, Any]]:
        """Yields ("start", Conversation), ("delta", sentence) ..., then ("done", TurnResult).
        Each delta is a complete sentence that already passed the guardrails. `call_context` and
        `before_commit` work as in `chat`: a False from `before_commit` saves nothing and raises
        TurnSupersededError after the last sentence."""
        if not self.llm.streaming_enabled:
            raise StreamingDisabledError("Streaming is disabled (AI_STREAMING_ENABLED=false).")
        text = self._validate_text(text)
        started = time.perf_counter()
        await self.llm.ensure_ready()
        conversation = await self._resolve(conversation_id, mode, channel)
        async with self._lock_for(conversation.id):
            prepared = await self._prepare(conversation, text, call_context)
            shaper = prepared.shaper
            yield "start", conversation

            result: ChatResult | None = None
            first_token_ms: float | None = None
            model_ms = 0.0
            if prepared.plan is not None and prepared.plan.reply is not None:
                tail, outcome = [prepared.plan.reply], PolicyOutcome(text=prepared.plan.reply)
            else:
                async with aclosing(self.llm.stream(prepared.messages)) as chunks:
                    async for chunk, metrics in chunks:
                        first_token_ms, model_ms = metrics.first_token_ms, metrics.wall_ms
                        if chunk.done:
                            result = chunk.result
                            break
                        for sentence in shaper.feed(chunk.delta):
                            yield "delta", sentence
                        if shaper.stopped:
                            # Limit reached or rule broken: stop the model generating more.
                            break
                tail, outcome = shaper.finish()
            for sentence in tail:
                yield "delta", sentence

            total_ms = round((time.perf_counter() - started) * 1000, 2)
            reply = self._reply(
                outcome,
                result,
                mode=conversation.response_mode,
                total_ms=total_ms,
                first_token_ms=first_token_ms,
                streamed=True,
                knowledge=prepared.knowledge,
                knowledge_ms=prepared.knowledge_ms, plan=prepared.plan,
            )
            if before_commit is not None and not before_commit():
                raise TurnSupersededError("The turn was withdrawn before it was saved.")
            conversation, user_msg, assistant_msg = await self.store.append_exchange(
                conversation.id, text, reply
            )
        self._log_turn(conversation.id, outcome)
        yield "done", TurnResult(
            conversation, user_msg, assistant_msg, outcome, result, total_ms, model_ms, first_token_ms
        )


__all__ = [
    "ConversationService",
    "LLMError",
    "MessageTooLongError",
    "StreamingDisabledError",
    "TurnSupersededError",
    "TurnResult",
]
