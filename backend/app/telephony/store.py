"""Call history and the do-not-call list (PostgreSQL).

Synchronous queries in worker threads, like the conversation store."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any, TypeVar

import anyio
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, NotFoundError
from app.models import Call, CallDirection, CallStatus, DoNotCall

T = TypeVar("T")


class CallNotFoundError(NotFoundError):
    code = "call_not_found"


class DuplicateCallError(ConflictError):
    code = "duplicate_call"


class CallStore:
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._sessions = session_factory

    async def _run(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        return await anyio.to_thread.run_sync(partial(fn, *args, **kwargs))

    # --- calls --------------------------------------------------------------------------

    async def create(self, **values: Any) -> Call:
        return await self._run(self._create, values)

    def _create(self, values: dict[str, Any]) -> Call:
        with self._sessions() as session:
            call = Call(started_at=datetime.now(UTC), **values)
            session.add(call)
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                text = str(exc.orig)
                if "uq_calls_active_outbound_number" in text or "uq_calls_idempotency_key" in text:
                    raise DuplicateCallError("There is already a call to this number in progress.") from None
                raise
            session.refresh(call)
            return call

    async def update(self, call_id: uuid.UUID, **values: Any) -> Call:
        return await self._run(self._update, call_id, values)

    def _update(self, call_id: uuid.UUID, values: dict[str, Any]) -> Call:
        with self._sessions() as session:
            call = session.get(Call, call_id)
            if call is None:
                raise CallNotFoundError(f"Call {call_id} was not found.")
            for key, value in values.items():
                setattr(call, key, value)
            session.commit()
            session.refresh(call)
            return call

    async def get(self, call_id: uuid.UUID) -> Call:
        return await self._run(self._get, call_id)

    def _get(self, call_id: uuid.UUID) -> Call:
        with self._sessions() as session:
            call = session.get(Call, call_id)
            if call is None:
                raise CallNotFoundError(f"Call {call_id} was not found.")
            return call

    async def by_idempotency_key(self, key: str) -> Call | None:
        def query() -> Call | None:
            with self._sessions() as session:
                return session.scalars(select(Call).where(Call.idempotency_key == key)).one_or_none()

        return await self._run(query)

    async def list(
        self,
        *,
        direction: CallDirection | None = None,
        status: CallStatus | None = None,
        phone_number: str | None = None,
        lead_id: uuid.UUID | None = None,
        active: bool | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Call], int]:
        stmt = select(Call)
        if direction is not None:
            stmt = stmt.where(Call.direction == direction)
        if status is not None:
            stmt = stmt.where(Call.status == status)
        if phone_number is not None:
            stmt = stmt.where(Call.phone_number == phone_number)
        if lead_id is not None:
            stmt = stmt.where(Call.lead_id == lead_id)
        if active is not None:
            stmt = stmt.where(Call.ended_at.is_(None) if active else Call.ended_at.is_not(None))

        def query() -> tuple[list[Call], int]:
            with self._sessions() as session:
                total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
                rows = session.scalars(stmt.order_by(Call.created_at.desc()).limit(limit).offset(offset)).all()
                return [*rows], total

        return await self._run(query)

    async def outbound_since(self, since: timedelta, phone_number: str | None = None) -> int:
        stmt = select(func.count()).select_from(Call).where(
            Call.direction == CallDirection.OUTBOUND, Call.created_at >= datetime.now(UTC) - since
        )
        if phone_number is not None:
            stmt = stmt.where(Call.phone_number == phone_number)

        def query() -> int:
            with self._sessions() as session:
                return session.scalar(stmt) or 0

        return await self._run(query)

    async def close_abandoned(self, provider: str) -> int:
        """Calls that were active when the backend stopped: they can no longer be running."""

        def run() -> int:
            with self._sessions() as session:
                result = session.execute(
                    update(Call)
                    .where(Call.ended_at.is_(None), Call.provider == provider)
                    .values(
                        status=CallStatus.FAILED, result="interrupted", ended_at=datetime.now(UTC),
                        failure_reason="The backend was restarted during the call",
                    )
                )
                session.commit()
                return int(result.rowcount)  # type: ignore[attr-defined]

        return await self._run(run)

    async def expired_recordings(self) -> list[Call]:  # type: ignore[valid-type]
        def query() -> Any:
            with self._sessions() as session:
                return session.scalars(
                    select(Call).where(Call.recording_name.is_not(None), Call.recording_expires_at <= datetime.now(UTC))
                ).all()

        return await self._run(query)

    # --- do not call ----------------------------------------------------------------------

    async def is_blocked(self, phone_number: str) -> bool:
        def query() -> bool:
            with self._sessions() as session:
                return session.scalar(select(DoNotCall.id).where(DoNotCall.phone_number == phone_number)) is not None

        return await self._run(query)

    async def block(
        self, phone_number: str, *, source: str, reason: str | None = None, call_id: uuid.UUID | None = None
    ) -> DoNotCall:
        def run() -> DoNotCall:
            with self._sessions() as session:
                session.add(DoNotCall(phone_number=phone_number, source=source, reason=reason, call_id=call_id))
                try:
                    session.commit()
                except IntegrityError:  # already listed
                    session.rollback()
                return session.scalars(select(DoNotCall).where(DoNotCall.phone_number == phone_number)).one()

        return await self._run(run)

    async def unblock(self, phone_number: str) -> None:
        def run() -> None:
            with self._sessions() as session:
                entry = session.scalars(select(DoNotCall).where(DoNotCall.phone_number == phone_number)).one_or_none()
                if entry is None:
                    raise NotFoundError("This number is not on the do-not-call list.")
                session.delete(entry)
                session.commit()

        await self._run(run)

    async def blocked(self, *, limit: int, offset: int) -> tuple[Any, int]:
        def query() -> tuple[Any, int]:
            with self._sessions() as session:
                total = session.scalar(select(func.count()).select_from(DoNotCall)) or 0
                rows = session.scalars(
                    select(DoNotCall).order_by(DoNotCall.created_at.desc()).limit(limit).offset(offset)
                ).all()
                return [*rows], total

        return await self._run(query)
