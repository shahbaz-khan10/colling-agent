from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, Float, ForeignKey, Identity, Integer, String, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, UUIDPrimaryKeyMixin


class ConversationEvent(UUIDPrimaryKeyMixin, Base):
    """One event of a real-time voice session: speech start/end, STT, AI reply,
    TTS, interruption, error. Holds timings and sizes, never the spoken text
    (the text of each turn is already stored as conversation messages)."""

    __tablename__ = "conversation_events"

    # Insertion order; timestamps alone can tie for events a millisecond apart.
    position: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False, unique=True)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    # NULL until the session's first turn has created the conversation.
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    turn: Mapped[int | None] = mapped_column(Integer)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    state: Mapped[str | None] = mapped_column(String(30))
    duration_ms: Mapped[float | None] = mapped_column(Float)
    data: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
