from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models import CallDirection, CallStatus, HandoffStatus


class Consent(BaseModel):
    """How and when the customer agreed to be called. Stored with the call as evidence."""

    model_config = ConfigDict(extra="forbid")

    confirmed: Literal[True] = Field(description="Must be true: this customer agreed to receive this call.")
    source: str = Field(min_length=3, max_length=300, description='Where it was given, e.g. "website form, order 1042"')
    obtained_at: datetime | None = None
    recording: bool = Field(default=False, description="The customer also agreed to be recorded.")


class OutboundCallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone_number: str = Field(min_length=2, max_length=30, examples=["+923001234567"])
    authorized_by: str = Field(min_length=2, max_length=200, description="The person at the business who authorised this call.")
    consent: Consent
    purpose: str | None = Field(default=None, max_length=500, description="Why we call; the AI may tell the customer.")
    lead_id: uuid.UUID | None = None
    campaign_id: uuid.UUID | None = Field(default=None, description="An active campaign: its purpose, audience and sales strategy are used.")
    voice: str | None = Field(default=None, max_length=40)


class TransferRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: str | None = Field(default=None, max_length=30, description="One of TELEPHONY_HANDOFF_TARGETS (default: the first).")


class CallRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    provider: str
    direction: CallDirection
    phone_number: str
    our_number: str | None
    status: CallStatus
    result: str | None
    failure_reason: str | None
    lead_id: uuid.UUID | None
    conversation_id: uuid.UUID | None
    purpose: str | None
    campaign_id: uuid.UUID | None = None
    started_at: datetime
    answered_at: datetime | None
    ended_at: datetime | None
    duration_s: float | None
    handoff_status: HandoffStatus
    handoff_target: str | None
    handoff_reason: str | None
    authorized_by: str | None
    recorded: bool
    recording_available: bool = False


class CallList(BaseModel):
    items: list[CallRead]
    total: int


class TranscriptLine(BaseModel):
    role: Literal["customer", "agent"]
    text: str
    at: datetime


class CallDetail(CallRead):
    consent: dict[str, object]
    transcript: list[TranscriptLine] = Field(description="The conversation so far: the context for a colleague who takes over.")


class DoNotCallCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone_number: str = Field(min_length=2, max_length=30)
    reason: str | None = Field(default=None, max_length=300)


class DoNotCallRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    phone_number: str
    source: str
    reason: str | None
    call_id: uuid.UUID | None
    created_at: datetime


class DoNotCallList(BaseModel):
    items: list[DoNotCallRead]
    total: int


class TelephonyHealth(BaseModel):
    status: Literal["ok", "degraded", "unavailable", "disabled"]
    provider: str
    connected: bool
    can_dial_numbers: bool = Field(description="Real phone numbers can be called (a SIP trunk or account is working).")
    can_hold: bool
    can_transfer: bool
    recording_enabled: bool
    handoff_configured: bool
    voice_engine_ready: bool
    active_calls: int
    max_calls: int
    open_now: bool = Field(description="Within TELEPHONY_BUSINESS_HOURS (incoming calls).")
    outbound_allowed_now: bool
    messages: list[str]
