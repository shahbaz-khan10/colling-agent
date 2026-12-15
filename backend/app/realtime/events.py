"""Conversation event log: what happened in a voice session, and how long it took.

Events hold timings, sizes, states and error codes, never what was said (the
words of each turn are already stored as conversation messages). Writing is
best-effort and happens in the background; a database problem is logged and
never interrupts the conversation."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import anyio
from sqlalchemy import select

from app.core.logging import get_logger
from app.database.session import get_sessionmaker
from app.models import ConversationEvent

logger = get_logger("app.realtime.events")


@dataclass
class EventRecord:
    session_id: uuid.UUID
    event_type: str
    conversation_id: uuid.UUID | None = None
    turn: int | None = None
    state: str | None = None
    duration_ms: float | None = None
    data: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class EventSink(Protocol):
    def record(self, event: EventRecord) -> None: ...

    async def aclose(self) -> None: ...


class MemoryEventSink:
    def __init__(self) -> None:
        self.events: list[EventRecord] = []

    def record(self, event: EventRecord) -> None:
        self.events.append(event)

    def types(self) -> list[str]:
        return [e.event_type for e in self.events]

    async def aclose(self) -> None:
        return None


class DatabaseEventSink:
    """Queues events and writes them in small batches from a background task."""

    def __init__(self, *, flush_interval_s: float = 0.5, max_queue: int = 5000) -> None:
        self._queue: asyncio.Queue[EventRecord] = asyncio.Queue(maxsize=max_queue)
        self._interval = flush_interval_s
        self._task: asyncio.Task[None] | None = None
        self.dropped = 0

    def record(self, event: EventRecord) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._writer())
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            self.dropped += 1

    async def _writer(self) -> None:
        while True:
            await asyncio.sleep(self._interval)
            await self._flush()

    async def _flush(self) -> None:
        batch: list[EventRecord] = []
        while not self._queue.empty():
            batch.append(self._queue.get_nowait())
        if not batch:
            return
        try:
            await anyio.to_thread.run_sync(_write_batch, batch)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not store %d conversation events: %s", len(batch), type(exc).__name__)

    async def aclose(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        await self._flush()


def _write_batch(batch: list[EventRecord]) -> None:
    with get_sessionmaker()() as session:
        session.add_all(
            ConversationEvent(
                session_id=e.session_id,
                conversation_id=e.conversation_id,
                turn=e.turn,
                event_type=e.event_type,
                state=e.state,
                duration_ms=e.duration_ms,
                data=e.data,
                created_at=e.created_at,
            )
            for e in batch
        )
        session.commit()


def _read(session_id: uuid.UUID | None, conversation_id: uuid.UUID | None, limit: int) -> list[ConversationEvent]:
    stmt = select(ConversationEvent).order_by(ConversationEvent.position).limit(limit)
    if session_id is not None:
        stmt = stmt.where(ConversationEvent.session_id == session_id)
    if conversation_id is not None:
        stmt = stmt.where(ConversationEvent.conversation_id == conversation_id)
    with get_sessionmaker()() as session:
        return list(session.scalars(stmt).all())


async def read_events(
    *, session_id: uuid.UUID | None = None, conversation_id: uuid.UUID | None = None, limit: int = 500
) -> list[ConversationEvent]:
    return await anyio.to_thread.run_sync(_read, session_id, conversation_id, limit)
