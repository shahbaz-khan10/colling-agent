from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


def _enum(cls: type[enum.Enum], name: str) -> Enum:
    return Enum(cls, name=name, values_callable=lambda e: [m.value for m in e])


class ResponseMode(str, enum.Enum):
    PHONE = "phone"
    CHAT = "chat"


class ConversationChannel(str, enum.Enum):
    PLAYGROUND = "playground"
    API = "api"
    PHONE = "phone"
    VOICE = "voice"  # real-time voice conversation (Phase 5)


class MessageRole(str, enum.Enum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"


class Conversation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One isolated dialogue. Messages are only ever read by `conversation_id`,
    so two conversations (customers, calls, sessions) can never share context."""

    __tablename__ = "conversations"

    # Nullable until authentication exists; every conversation will belong to a tenant.
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str | None] = mapped_column(String(200))
    channel: Mapped[ConversationChannel] = mapped_column(
        _enum(ConversationChannel, "conversation_channel"),
        nullable=False,
        default=ConversationChannel.API,
        server_default=ConversationChannel.API.value,
    )
    response_mode: Mapped[ResponseMode] = mapped_column(
        _enum(ResponseMode, "response_mode"),
        nullable=False,
        default=ResponseMode.PHONE,
        server_default=ResponseMode.PHONE.value,
    )
    # Caller-supplied reference, e.g. a future call id or CRM session id.
    external_ref: Mapped[str | None] = mapped_column(String(200), index=True)
    model: Mapped[str | None] = mapped_column(String(200))
    message_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    messages: Mapped[list[ConversationMessage]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ConversationMessage.sequence",
    )


class ConversationMessage(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "conversation_messages"
    # Also serves as the index for "messages of conversation X in order".
    __table_args__ = (
        UniqueConstraint(
            "conversation_id", "sequence", name="uq_conversation_messages_conversation_sequence"
        ),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    # 1-based position inside the conversation; gives a stable order.
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[MessageRole] = mapped_column(_enum(MessageRole, "message_role"), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)

    # Generation metadata (assistant messages only; NULL when not reported).
    model: Mapped[str | None] = mapped_column(String(200))
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[float | None] = mapped_column(Float)
    finish_reason: Mapped[str | None] = mapped_column(String(50))
    meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )

    conversation: Mapped[Conversation] = relationship(back_populates="messages")
