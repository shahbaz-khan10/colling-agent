from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Status = Literal["draft", "active", "paused", "completed"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]


class CampaignWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    product_id: uuid.UUID | None = None
    strategy_id: str | None = Field(default=None, max_length=40, description="Empty: from the product's category")
    audience: str | None = Field(default=None, max_length=2000)
    purpose: str | None = Field(default=None, max_length=500, description="Told to the customer if they ask why we call")
    status: Status = "draft"


class CampaignUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    product_id: uuid.UUID | None = None
    strategy_id: str | None = Field(default=None, max_length=40)
    audience: str | None = Field(default=None, max_length=2000)
    purpose: str | None = Field(default=None, max_length=500)
    status: Status | None = None


class LeadIds(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lead_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class StrategyRead(BaseModel):
    id: str
    name: str
    learn: list[str]
    pitch: list[str]
    objections: dict[str, str]
    visit: str | None
    team: str
    buyers: list[str]


class CampaignLeadRead(BaseModel):
    id: uuid.UUID
    name: str | None
    phone_number: str | None
    status: str
    score: int
    do_not_call: bool  # on the do-not-call list or opted out: never called
    last_call_status: str | None
    last_call_at: datetime | None
    added_at: datetime


class CampaignSummary(BaseModel):
    id: uuid.UUID
    name: str
    product_id: uuid.UUID | None
    product_name: str | None
    strategy: StrategyRead
    strategy_auto: bool
    audience: str | None
    purpose: str | None
    status: Status
    leads: int
    callable: int
    calls: int
    created_at: datetime
    updated_at: datetime


class CampaignRead(CampaignSummary):
    lead_list: list[CampaignLeadRead]
