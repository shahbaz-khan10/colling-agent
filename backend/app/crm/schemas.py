from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from app.auth.schemas import Email, Name
from app.sales.review import CallReview
from app.models import (
    ActivityKind,
    CallDirection,
    CallStatus,
    FollowUpKind,
    FollowUpStatus,
    HandoffStatus,
    LeadStatus,
    PipelineStatus,
)


def _text(value: str) -> str | None:
    return value.strip() or None


Line = Annotated[str, Field(max_length=200), AfterValidator(_text)]
Notes = Annotated[str, Field(max_length=5000), AfterValidator(_text)]
Phone = Annotated[str, Field(max_length=30), AfterValidator(_text)]
Requirement = Annotated[str, Field(min_length=1, max_length=300)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Row(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- customers ------------------------------------------------------------------------------


class CustomerUpdate(_Body):
    """Only the fields that are sent are changed; null empties a field."""

    full_name: Name | None = None
    phone_number: Phone | None = Field(default=None, examples=["+923001234567"])
    email: Email | None = None
    company: Line | None = None
    notes: Notes | None = None
    source: Annotated[str, Field(max_length=100), AfterValidator(_text)] | None = None
    assigned_to: uuid.UUID | None = None


class CustomerCreate(CustomerUpdate):
    @model_validator(mode="after")
    def _identified(self) -> CustomerCreate:
        if not (self.full_name or self.phone_number or self.email):
            raise ValueError("give at least a name, a phone number or an e-mail address")
        return self


class CustomerRead(_Row):
    id: uuid.UUID
    full_name: str | None
    phone_number: str | None
    email: str | None
    company: str | None
    notes: str | None
    source: str | None
    assigned_to: uuid.UUID | None
    last_interaction_at: datetime | None
    created_at: datetime
    updated_at: datetime
    do_not_call: bool = Field(default=False, description="On the do-not-call list: do not phone this customer.")


class CustomerList(BaseModel):
    items: list[CustomerRead]
    total: int


class CustomerRef(_Row):
    id: uuid.UUID
    full_name: str | None
    phone_number: str | None
    company: str | None


# --- leads ---------------------------------------------------------------------------------------


class LeadUpdate(_Body):
    """Only the fields that are sent are changed. Calls do not overwrite them; a status set here
    can still move forward when a later call gives a reason."""

    status: PipelineStatus | None = None
    source: Annotated[str, Field(max_length=100), AfterValidator(_text)] | None = None
    product_id: uuid.UUID | None = None
    requirements: list[Requirement] | None = Field(
        default=None, max_length=30, description="Replaces the requirements entered by people; those heard on calls stay."
    )
    budget_amount: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    budget_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    timeline: Line | None = None
    assigned_to: uuid.UUID | None = None
    order_reference: Annotated[str, Field(min_length=1, max_length=100)] | None = Field(
        default=None, description="With status `converted`: the order or invoice number. Only then it counts as a purchase."
    )

    @model_validator(mode="after")
    def _order(self) -> LeadUpdate:
        if self.order_reference and self.status is not PipelineStatus.CONVERTED:
            raise ValueError("`order_reference` belongs to the status `converted`")
        return self


class LeadCreate(LeadUpdate):
    customer_id: uuid.UUID


class LeadRead(BaseModel):
    id: uuid.UUID
    customer: CustomerRef
    status: PipelineStatus
    assessment: LeadStatus = Field(description="What the conversations showed (Phase 7).")
    score: int = Field(description="0-100 from the conversations. Not a prediction of a purchase.")
    source: str | None
    product_id: uuid.UUID | None
    product_name: str | None
    requirements: list[dict[str, Any]]
    objections: list[dict[str, Any]]
    budget_amount: Decimal | None
    budget_currency: str | None
    timeline: str | None
    buying_intent: str | None
    assigned_to: uuid.UUID | None
    wants_person: bool
    last_activity_at: datetime | None
    created_at: datetime


class LeadList(BaseModel):
    items: list[LeadRead]
    total: int


class LeadDetail(LeadRead):
    score_factors: list[dict[str, Any]] = Field(description="Every part of the score, with the customer's words.")
    summary: str | None
    orders: list[str] = Field(description="References of confirmed purchases.")


# --- calls ------------------------------------------------------------------------------------------


class CallRead(BaseModel):
    id: uuid.UUID
    customer: CustomerRef | None
    lead_id: uuid.UUID | None
    phone_number: str
    direction: CallDirection
    status: CallStatus
    outcome: str | None
    started_at: datetime
    ended_at: datetime | None
    duration_s: float | None
    summary: str | None
    handoff_status: HandoffStatus
    handoff_reason: str | None


class CallList(BaseModel):
    items: list[CallRead]
    total: int


class TranscriptLine(BaseModel):
    role: Literal["customer", "agent"]
    text: str
    at: datetime


class CallDetail(CallRead):
    transcript: list[TranscriptLine]
    review: CallReview | None = None  # how the AI did, and what was learned


# --- follow-ups --------------------------------------------------------------------------------------


class FollowUpCreate(_Body):
    customer_id: uuid.UUID
    lead_id: uuid.UUID | None = None
    kind: FollowUpKind = FollowUpKind.CALL
    due_at: AwareDatetime = Field(description="With time zone, for example 2027-01-15T10:00:00+05:00")
    notes: Notes | None = None
    assigned_to: uuid.UUID | None = Field(default=None, description="Default: yourself.")


class FollowUpUpdate(_Body):
    kind: FollowUpKind | None = None
    due_at: AwareDatetime | None = None
    notes: Notes | None = None
    status: FollowUpStatus | None = None
    assigned_to: uuid.UUID | None = None


class FollowUpRead(BaseModel):
    id: uuid.UUID
    customer: CustomerRef
    lead_id: uuid.UUID | None
    kind: FollowUpKind
    status: FollowUpStatus
    due_at: datetime
    overdue: bool
    notes: str | None
    assigned_to: uuid.UUID | None
    automatic: bool
    closed_at: datetime | None
    created_at: datetime


class FollowUpList(BaseModel):
    items: list[FollowUpRead]
    total: int


class Reminders(BaseModel):
    overdue: int
    due_soon: int = Field(description="Due within the next 24 hours.")
    items: list[FollowUpRead]


# --- timeline -------------------------------------------------------------------------------------------


class NoteCreate(_Body):
    kind: Literal["note", "interaction"] = Field(
        default="note", description="`interaction`: you talked to, wrote to or met the customer."
    )
    text: str = Field(min_length=1, max_length=5000)
    occurred_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def _past(self) -> NoteCreate:
        self.text = self.text.strip()
        if not self.text:
            raise ValueError("the text must not be empty")
        if self.occurred_at and self.occurred_at > datetime.now(UTC):
            raise ValueError("`occurred_at` is in the future; create a follow-up instead")
        return self


class ActivityRead(_Row):
    id: uuid.UUID
    kind: ActivityKind
    text: str
    data: dict[str, Any]
    lead_id: uuid.UUID | None
    call_id: uuid.UUID | None
    follow_up_id: uuid.UUID | None
    actor_id: uuid.UUID | None = Field(description="null: entered by the system")
    occurred_at: datetime


class Timeline(BaseModel):
    items: list[ActivityRead]
    total: int
