from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models import LeadStatus, OutcomeType
from app.sales.scoring import DISCLAIMER


class _Row(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class LeadRead(_Row):
    id: uuid.UUID
    phone_number: str | None
    name: str | None
    notes: str | None
    status: LeadStatus
    score: int = Field(description=DISCLAIMER)
    declined_at: datetime | None
    follow_up_required: bool
    follow_up_reason: str | None
    created_at: datetime
    updated_at: datetime


class LeadList(BaseModel):
    items: list[LeadRead]
    total: int


class AssessmentRead(_Row):
    conversation_id: uuid.UUID
    lead_id: uuid.UUID
    score: int
    score_note: str = DISCLAIMER
    band: str
    stage: str
    factors: list[dict[str, Any]] = Field(description="Every part of the score: points, reason and the customer's words.")
    profile: dict[str, Any]
    objections: list[dict[str, Any]]
    purchase_intent: bool
    declined: bool
    handoff_requested_at: datetime | None
    handoff_reason: str | None
    message_count: int
    last_message_at: datetime | None
    insights: dict[str, Any] | None = Field(
        description="Written by the language model. The quotes are checked; the wording is the model's own."
    )
    insights_at: datetime | None


class OutcomeRead(_Row):
    id: uuid.UUID
    type: OutcomeType
    reference: str | None
    product_id: uuid.UUID | None
    amount: Decimal | None
    currency: str | None
    reported_by: str
    occurred_at: datetime


class LeadDetail(LeadRead):
    assessments: list[AssessmentRead]
    outcomes: list[OutcomeRead]


class LeadUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=5000)
    follow_up_done: Literal[True] | None = Field(default=None, description="A person has taken care of the follow-up.")


class OutcomeCreate(BaseModel):
    """Something that really happened. `purchase` needs the order or invoice number."""

    model_config = ConfigDict(extra="forbid")

    type: OutcomeType
    reference: str | None = Field(default=None, min_length=1, max_length=100)
    product_id: uuid.UUID | None = None
    amount: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    reported_by: str = Field(min_length=2, max_length=200, description="The person or system that confirms it.")
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("occurred_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        return value if value.tzinfo else value.replace(tzinfo=UTC)

    @model_validator(mode="after")
    def _complete(self) -> OutcomeCreate:
        if self.type is OutcomeType.PURCHASE and not self.reference:
            raise ValueError("a purchase needs its order or invoice number as `reference`")
        if (self.amount is None) != (self.currency is None):
            raise ValueError("give `amount` and `currency` together")
        return self


class AnalyticsRead(_Row):
    total_calls: int
    answered_calls: int
    conversations: int = Field(description="Conversations with sales content, calls included.")
    leads: int
    interested_leads: int = Field(description="Includes the qualified ones.")
    qualified_leads: int
    declined_leads: int
    purchase_intents: int = Field(description="Conversations in which the customer said they want to buy. Not sales.")
    objections: dict[str, int]
    handoffs_requested: int
    handoffs_successful: int = Field(
        description="Calls in which a colleague answered, confirmed by the telephone provider."
    )
    handoffs_failed: int
    purchases: int = Field(description="Only purchases reported with an order number.")
    revenue: dict[str, float]
    other_outcomes: dict[str, int]
