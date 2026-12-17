"""Conversation persistence (PostgreSQL).

Every query is scoped by `conversation_id`; there is no code path that reads
messages across conversations. The database layer is synchronous, so each
operation runs in a worker thread to keep the event loop free while the
model is generating.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from typing import Any, TypeVar

import anyio
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError
from app.models import (
    Conversation,
    ConversationChannel,
    ConversationMessage,
    MessageRole,
    ResponseMode,
)

T = TypeVar("T")

_TITLE_MAX = 80


class ConversationNotFoundError(NotFoundError):
    code = "conversation_not_found"

    def __init__(self, conversation_id: uuid.UUID) -> None:
        super().__init__(f"Conversation {conversation_id} was not found.")


@dataclass
class AssistantReply:
    content: str
    model: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    latency_ms: float | None
    finish_reason: str | None
    meta: dict[str, Any] = field(default_factory=dict)


def _title_from(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= _TITLE_MAX else text[: _TITLE_MAX - 1].rstrip() + "…"


class ConversationStore:
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory
        # Called with the conversation id after its messages changed. Must not raise.
        self.on_change: Callable[[uuid.UUID], Awaitable[None]] | None = None

    async def _changed(self, conversation_id: uuid.UUID) -> None:
        if self.on_change is not None:
            await self.on_change(conversation_id)

    async def _run(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        return await anyio.to_thread.run_sync(partial(fn, *args, **kwargs))

    # --- sync implementations -----------------------------------------------------

    def _get_or_raise(self, session: Session, conversation_id: uuid.UUID, *, lock: bool = False) -> Conversation:
        stmt = select(Conversation).where(Conversation.id == conversation_id)
        if lock:
            stmt = stmt.with_for_update()
        conversation = session.scalars(stmt).one_or_none()
        if conversation is None:
            raise ConversationNotFoundError(conversation_id)
        return conversation

    def _create(
        self,
        *,
        mode: ResponseMode,
        channel: ConversationChannel,
        title: str | None,
        external_ref: str | None,
    ) -> Conversation:
        with self._session_factory() as session:
            conversation = Conversation(
                response_mode=mode, channel=channel, title=title, external_ref=external_ref
            )
            session.add(conversation)
            session.commit()
            session.refresh(conversation)
            return conversation

    def _get(self, conversation_id: uuid.UUID) -> Conversation:
        with self._session_factory() as session:
            return self._get_or_raise(session, conversation_id)

    def _list(self, limit: int, offset: int) -> tuple[list[Conversation], int]:
        """Without phone calls: those belong to customers and are only shown in the CRM."""
        public = Conversation.channel != ConversationChannel.PHONE
        with self._session_factory() as session:
            total = session.scalar(select(func.count()).select_from(Conversation).where(public)) or 0
            items = session.scalars(
                select(Conversation)
                .where(public)
                .order_by(func.coalesce(Conversation.last_message_at, Conversation.created_at).desc())
                .limit(limit)
                .offset(offset)
            ).all()
            return list(items), total

    def _messages(self, conversation_id: uuid.UUID, limit: int, offset: int) -> list[ConversationMessage]:
        with self._session_factory() as session:
            self._get_or_raise(session, conversation_id)
            return list(
                session.scalars(
                    select(ConversationMessage)
                    .where(ConversationMessage.conversation_id == conversation_id)
                    .order_by(ConversationMessage.sequence)
                    .limit(limit)
                    .offset(offset)
                ).all()
            )

    def _context(self, conversation_id: uuid.UUID, max_messages: int) -> list[ConversationMessage]:
        """The most recent user/assistant messages, oldest first."""
        if max_messages <= 0:
            return []
        with self._session_factory() as session:
            recent = list(
                session.scalars(
                    select(ConversationMessage)
                    .where(
                        ConversationMessage.conversation_id == conversation_id,
                        ConversationMessage.role.in_([MessageRole.USER, MessageRole.ASSISTANT]),
                    )
                    .order_by(ConversationMessage.sequence.desc())
                    .limit(max_messages)
                ).all()
            )
        recent.reverse()
        # Start the window on a user turn so the model never sees a reply without its question.
        while recent and recent[0].role is not MessageRole.USER:
            recent.pop(0)
        return recent

    def _append_exchange(
        self, conversation_id: uuid.UUID, user_content: str, reply: AssistantReply
    ) -> tuple[Conversation, ConversationMessage, ConversationMessage]:
        with self._session_factory() as session:
            # Row lock: sequence numbers stay gap-free even with concurrent writers.
            conversation = self._get_or_raise(session, conversation_id, lock=True)
            now = datetime.now(UTC)
            seq = conversation.message_count
            user_msg = ConversationMessage(
                conversation_id=conversation_id,
                sequence=seq + 1,
                role=MessageRole.USER,
                content=user_content,
            )
            assistant_msg = ConversationMessage(
                conversation_id=conversation_id,
                sequence=seq + 2,
                role=MessageRole.ASSISTANT,
                content=reply.content,
                model=reply.model,
                prompt_tokens=reply.prompt_tokens,
                completion_tokens=reply.completion_tokens,
                latency_ms=reply.latency_ms,
                finish_reason=reply.finish_reason,
                meta=reply.meta,
            )
            session.add_all([user_msg, assistant_msg])
            conversation.message_count = seq + 2
            conversation.last_message_at = now
            conversation.model = reply.model or conversation.model
            if not conversation.title:
                conversation.title = _title_from(user_content)
            session.commit()
            for obj in (conversation, user_msg, assistant_msg):
                session.refresh(obj)
            return conversation, user_msg, assistant_msg

    def _record_interruption(
        self, conversation_id: uuid.UUID, message_id: uuid.UUID, spoken_text: str
    ) -> ConversationMessage:
        """The customer cut the reply short: keep in memory only what was said aloud."""
        with self._session_factory() as session:
            self._get_or_raise(session, conversation_id, lock=True)
            msg = session.scalars(
                select(ConversationMessage).where(
                    ConversationMessage.id == message_id,
                    ConversationMessage.conversation_id == conversation_id,
                    ConversationMessage.role == MessageRole.ASSISTANT,
                )
            ).one()
            spoken = spoken_text.strip()
            if spoken and spoken != msg.content:
                msg.meta = {**(msg.meta or {}), "interrupted": True, "full_reply": msg.content}
                msg.content = spoken
            else:
                msg.meta = {**(msg.meta or {}), "interrupted": True}
            session.commit()
            session.refresh(msg)
            return msg

    def _discard_exchange(
        self, conversation_id: uuid.UUID, user_message_id: uuid.UUID, assistant_message_id: uuid.UUID
    ) -> None:
        """Remove the latest exchange (the customer kept talking, so the question was incomplete)."""
        with self._session_factory() as session:
            conversation = self._get_or_raise(session, conversation_id, lock=True)
            ids = {user_message_id, assistant_message_id}
            rows = list(
                session.scalars(
                    select(ConversationMessage).where(
                        ConversationMessage.conversation_id == conversation_id,
                        ConversationMessage.id.in_(ids),
                    )
                ).all()
            )
            top = {conversation.message_count, conversation.message_count - 1}
            if len(rows) != 2 or {m.sequence for m in rows} != top:
                return  # not the latest exchange any more; never leave a gap
            for m in rows:
                session.delete(m)
            conversation.message_count -= 2
            if conversation.message_count == 0:
                conversation.title = None
                conversation.last_message_at = None
            session.commit()

    def _reset(self, conversation_id: uuid.UUID) -> Conversation:
        with self._session_factory() as session:
            conversation = self._get_or_raise(session, conversation_id, lock=True)
            session.execute(
                delete(ConversationMessage).where(ConversationMessage.conversation_id == conversation_id)
            )
            conversation.message_count = 0
            conversation.last_message_at = None
            conversation.title = None
            session.commit()
            session.refresh(conversation)
            return conversation

    def _delete(self, conversation_id: uuid.UUID) -> None:
        with self._session_factory() as session:
            conversation = self._get_or_raise(session, conversation_id)
            session.delete(conversation)
            session.commit()

    # --- async API ------------------------------------------------------------------

    async def create(
        self,
        *,
        mode: ResponseMode = ResponseMode.PHONE,
        channel: ConversationChannel = ConversationChannel.API,
        title: str | None = None,
        external_ref: str | None = None,
    ) -> Conversation:
        return await self._run(self._create, mode=mode, channel=channel, title=title, external_ref=external_ref)

    async def get(self, conversation_id: uuid.UUID) -> Conversation:
        return await self._run(self._get, conversation_id)

    async def list(self, *, limit: int = 20, offset: int = 0) -> tuple[list[Conversation], int]:
        return await self._run(self._list, limit, offset)

    async def messages(
        self, conversation_id: uuid.UUID, *, limit: int = 200, offset: int = 0
    ) -> list[ConversationMessage]:
        return await self._run(self._messages, conversation_id, limit, offset)

    async def context(self, conversation_id: uuid.UUID, max_messages: int) -> list[ConversationMessage]:
        return await self._run(self._context, conversation_id, max_messages)

    async def append_exchange(
        self, conversation_id: uuid.UUID, user_content: str, reply: AssistantReply
    ) -> tuple[Conversation, ConversationMessage, ConversationMessage]:
        result = await self._run(self._append_exchange, conversation_id, user_content, reply)
        await self._changed(conversation_id)
        return result

    async def record_interruption(
        self, conversation_id: uuid.UUID, message_id: uuid.UUID, spoken_text: str
    ) -> ConversationMessage:
        message = await self._run(self._record_interruption, conversation_id, message_id, spoken_text)
        await self._changed(conversation_id)
        return message

    async def discard_exchange(
        self, conversation_id: uuid.UUID, user_message_id: uuid.UUID, assistant_message_id: uuid.UUID
    ) -> None:
        await self._run(self._discard_exchange, conversation_id, user_message_id, assistant_message_id)
        await self._changed(conversation_id)

    async def reset(self, conversation_id: uuid.UUID) -> Conversation:
        conversation = await self._run(self._reset, conversation_id)
        await self._changed(conversation_id)
        return conversation

    async def delete(self, conversation_id: uuid.UUID) -> None:
        await self._run(self._delete, conversation_id)
