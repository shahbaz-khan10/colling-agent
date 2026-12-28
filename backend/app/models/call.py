from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, String, Text, Uuid, false, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.conversation import _enum


class CallDirection(str, enum.Enum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"


class CallStatus(str, enum.Enum):
    QUEUED = "queued"
    DIALING = "dialing"
    RINGING = "ringing"
    IN_PROGRESS = "in_progress"  # talking to the AI
    ON_HOLD = "on_hold"
    TRANSFERRING = "transferring"
    TRANSFERRED = "transferred"  # a human has taken over; the call is still up
    COMPLETED = "completed"
    BUSY = "busy"
    REJECTED = "rejected"
    NO_ANSWER = "no_answer"
    CANCELED = "canceled"
    FAILED = "failed"


class HandoffStatus(str, enum.Enum):
    NONE = "none"
    REQUESTED = "requested"
    COMPLETED = "completed"  # only after the provider confirmed the human answered
    FAILED = "failed"


class Call(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One phone call. The words are in `conversations`; this is what happened."""

    __tablename__ = "calls"
    __table_args__ = (
        # The database itself refuses a second simultaneous call to a number.
        Index(
            "uq_calls_active_outbound_number",
            "phone_number",
            unique=True,
            postgresql_where=text("direction = 'outbound' AND ended_at IS NULL"),
        ),
        Index("ix_calls_phone_number_created_at", "phone_number", "created_at"),
        Index("ix_calls_created_at", "created_at"),
        Index("ix_calls_organization_started_at", "organization_id", "started_at"),
    )

    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(30), nullable=False)
    provider_call_id: Mapped[str | None] = mapped_column(String(100), index=True)
    direction: Mapped[CallDirection] = mapped_column(_enum(CallDirection, "call_direction"), nullable=False)
    # The customer's number: E.164, a configured test extension, or "anonymous".
    phone_number: Mapped[str] = mapped_column(String(40), nullable=False)
    our_number: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[CallStatus] = mapped_column(_enum(CallStatus, "call_status"), nullable=False)
    result: Mapped[str | None] = mapped_column(String(40))
    failure_reason: Mapped[str | None] = mapped_column(String(300))

    # `leads.id` (Phase 7). No foreign key: a caller may also pass the id of its own CRM.
    lead_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL"), index=True
    )
    customer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("customers.id", ondelete="SET NULL"), index=True)
    summary: Mapped[str | None] = mapped_column(Text)
    # When the finished call was entered in the CRM; NULL = still to do.
    crm_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    purpose: Mapped[str | None] = mapped_column(Text)
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("campaigns.id", ondelete="SET NULL"), index=True)

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Answer to hang-up; 0 when nobody answered.
    duration_s: Mapped[float | None] = mapped_column(Float)

    handoff_status: Mapped[HandoffStatus] = mapped_column(
        _enum(HandoffStatus, "handoff_status"),
        nullable=False,
        default=HandoffStatus.NONE,
        server_default=HandoffStatus.NONE.value,
    )
    handoff_target: Mapped[str | None] = mapped_column(String(40))
    handoff_reason: Mapped[str | None] = mapped_column(String(300))

    # Who authorised the call and how the customer agreed to it (outbound).
    authorized_by: Mapped[str | None] = mapped_column(String(200))
    consent: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(100), unique=True)

    recorded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    recording_name: Mapped[str | None] = mapped_column(String(100))
    recording_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DoNotCall(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Numbers that must never be called."""

    __tablename__ = "do_not_call"

    phone_number: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    source: Mapped[str] = mapped_column(String(30), nullable=False)  # customer_request | api
    reason: Mapped[str | None] = mapped_column(String(300))
    call_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("calls.id", ondelete="SET NULL"))
