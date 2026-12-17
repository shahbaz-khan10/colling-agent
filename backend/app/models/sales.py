"""Leads and what the sales conversations with them showed (Phase 7)."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, false, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.conversation import _enum
from app.models.crm import PipelineStatus


class LeadStatus(str, enum.Enum):
    NEW = "new"
    INTERESTED = "interested"
    QUALIFIED = "qualified"
    DECLINED = "declined"
    DO_NOT_CONTACT = "do_not_contact"
    CONVERTED = "converted"  # only after a confirmed purchase was reported


class OutcomeType(str, enum.Enum):
    PURCHASE = "purchase"
    APPOINTMENT = "appointment"
    LOST = "lost"


def _json_list() -> Any:
    return mapped_column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))


class Lead(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A possible customer: one per phone number, or one per conversation without a number."""

    __tablename__ = "leads"
    __table_args__ = (Index("ix_leads_created_at", "created_at"),)

    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    phone_number: Mapped[str | None] = mapped_column(String(40), unique=True)
    # Only for leads without a number: they exist as long as their conversation.
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), unique=True
    )
    name: Mapped[str | None] = mapped_column(String(200))
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[LeadStatus] = mapped_column(
        _enum(LeadStatus, "lead_status"), nullable=False, default=LeadStatus.NEW, server_default=LeadStatus.NEW.value
    )
    # From the latest conversation; the reasons are in its assessment.
    score: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0", index=True)
    declined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    follow_up_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false(), index=True)
    follow_up_reason: Mapped[str | None] = mapped_column(String(300))
    follow_up_resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # --- CRM (Phase 9). Empty for conversations without a known customer. ---
    customer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True)
    pipeline_status: Mapped[PipelineStatus] = mapped_column(
        _enum(PipelineStatus, "pipeline_status"), nullable=False,
        default=PipelineStatus.NEW, server_default=PipelineStatus.NEW.value, index=True,
    )
    source: Mapped[str | None] = mapped_column(String(100))
    product_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"))
    product_name: Mapped[str | None] = mapped_column(String(200))
    # [{"text", "kind", "source": "call" | "user", "replaced"}]
    requirements: Mapped[list[dict[str, Any]]] = _json_list()
    # [{"type", "quote", "last_at"}]
    objections: Mapped[list[dict[str, Any]]] = _json_list()
    budget_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    budget_currency: Mapped[str | None] = mapped_column(String(3))
    timeline: Mapped[str | None] = mapped_column(String(200))
    buying_intent: Mapped[str | None] = mapped_column(String(20))  # wants_to_buy | interested | declined
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    last_activity_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Fields a person filled in; calls never overwrite them.
    manual_fields: Mapped[list[str]] = _json_list()


class LeadAssessment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """What one conversation says about the lead. Recomputed from its messages after every turn."""

    __tablename__ = "lead_assessments"
    __table_args__ = (
        CheckConstraint("score BETWEEN 0 AND 100", name="score_range"),
        Index("ix_lead_assessments_last_message_at", "last_message_at"),
    )

    lead_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    band: Mapped[str] = mapped_column(String(20), nullable=False)
    stage: Mapped[str] = mapped_column(String(30), nullable=False)
    # [{key, points, max, reason, evidence: [{sequence, quote}]}]
    factors: Mapped[list[dict[str, Any]]] = _json_list()
    # {needs, budget, timeline, products, selected_product}
    profile: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    objections: Mapped[list[dict[str, Any]]] = _json_list()
    purchase_intent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    declined: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    handoff_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    handoff_reason: Mapped[str | None] = mapped_column(String(300))
    message_count: Mapped[int] = mapped_column(Integer, nullable=False)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Written by the language model after the conversation; every point has a checked quote.
    insights: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    insights_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SalesOutcome(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """What really happened, reported by a person or the order system. Never by the AI."""

    __tablename__ = "sales_outcomes"
    __table_args__ = (
        Index("uq_sales_outcomes_type_reference", "type", "reference", unique=True, postgresql_where=text("reference IS NOT NULL")),
        Index("ix_sales_outcomes_occurred_at", "occurred_at"),
        CheckConstraint("type <> 'purchase' OR reference IS NOT NULL", name="purchase_has_reference"),
    )

    lead_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("leads.id", ondelete="SET NULL"), index=True)
    # Written when the customer is erased: from then on no lead says whose sale it was.
    organization_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    type: Mapped[OutcomeType] = mapped_column(_enum(OutcomeType, "sales_outcome_type"), nullable=False)
    reference: Mapped[str | None] = mapped_column(String(100))  # order or invoice number
    product_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    currency: Mapped[str | None] = mapped_column(String(3))
    reported_by: Mapped[str] = mapped_column(String(200), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
