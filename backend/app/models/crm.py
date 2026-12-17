"""Customers, follow-ups and the activity timeline (Phase 9). Leads are in `sales.py`."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, Text, false, func
from sqlalchemy import text as sql
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.conversation import _enum


class PipelineStatus(str, enum.Enum):
    """Where the team stands with a lead. `LeadStatus` is what the conversation showed."""

    NEW = "new"
    CONTACTED = "contacted"
    INTERESTED = "interested"
    QUALIFIED = "qualified"
    FOLLOW_UP = "follow_up"
    CONVERTED = "converted"
    LOST = "lost"


class FollowUpStatus(str, enum.Enum):
    PENDING = "pending"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class FollowUpKind(str, enum.Enum):
    CALL = "call"  # a person calls; nothing is ever dialled automatically
    EMAIL = "email"
    MEETING = "meeting"
    OTHER = "other"


class ActivityKind(str, enum.Enum):
    CUSTOMER_CREATED = "customer_created"
    CUSTOMER_UPDATED = "customer_updated"
    NOTE = "note"
    INTERACTION = "interaction"  # a person talked, wrote or met
    CALL = "call"
    LEAD_CREATED = "lead_created"
    LEAD_UPDATED = "lead_updated"
    LEAD_STATUS = "lead_status"
    PRODUCT_INTEREST = "product_interest"
    FOLLOW_UP = "follow_up"


class Customer(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "customers"
    __table_args__ = (
        # One record per person and company: the phone number or the e-mail address decides.
        Index("uq_customers_organization_phone", "organization_id", "phone_number", unique=True),
        Index("uq_customers_organization_email", "organization_id", "email", unique=True),
        Index("ix_customers_organization_last_interaction", "organization_id", "last_interaction_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    full_name: Mapped[str | None] = mapped_column(String(200))  # unknown for a first-time caller
    phone_number: Mapped[str | None] = mapped_column(String(40), index=True)  # as in `calls`
    email: Mapped[str | None] = mapped_column(String(320))  # lower case
    company: Mapped[str | None] = mapped_column(String(200))
    notes: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(String(100))
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    last_interaction_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FollowUp(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "follow_ups"
    __table_args__ = (Index("ix_follow_ups_organization_status_due", "organization_id", "status", "due_at"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, index=True)
    lead_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("leads.id", ondelete="SET NULL"), index=True)
    kind: Mapped[FollowUpKind] = mapped_column(_enum(FollowUpKind, "follow_up_kind"), nullable=False)
    status: Mapped[FollowUpStatus] = mapped_column(
        _enum(FollowUpStatus, "follow_up_status"), nullable=False,
        default=FollowUpStatus.PENDING, server_default=FollowUpStatus.PENDING.value,
    )
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # Created after a call because the customer asked for a person.
    automatic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Activity(UUIDPrimaryKeyMixin, Base):
    """One entry of a customer's timeline. Entries are added, not edited; only a call's
    entry is completed when its summary is ready."""

    __tablename__ = "crm_activities"
    __table_args__ = (
        Index("ix_crm_activities_customer_occurred", "customer_id", "occurred_at"),
        Index("ix_crm_activities_organization_kind_occurred", "organization_id", "kind", "occurred_at"),
        Index("uq_crm_activities_call", "call_id", unique=True, postgresql_where=sql("kind = 'call'")),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), nullable=False)
    lead_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("leads.id", ondelete="SET NULL"), index=True)
    call_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("calls.id", ondelete="CASCADE"), index=True)
    follow_up_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("follow_ups.id", ondelete="SET NULL"))
    kind: Mapped[ActivityKind] = mapped_column(_enum(ActivityKind, "crm_activity_kind"), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict, server_default=sql("'{}'::jsonb"))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))  # None: the system
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
