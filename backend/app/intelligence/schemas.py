"""Request and response models for product intelligence."""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from app.intelligence.profile import SIZES

Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
# Personal mailboxes are private data; only a company's own published address is kept.
_PERSONAL = {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "live.com", "icloud.com", "aol.com", "proton.me", "protonmail.com", "ymail.com", "msn.com"}


class Package(BaseModel):
    name: Short
    price: str = Field(default="", max_length=100)
    description: str = Field(default="", max_length=300)


class MarketInfo(BaseModel):
    """What the seller says about the market. Every list is optional."""

    target_market: list[Short] = Field(default_factory=list, max_length=12)
    problems_solved: list[Short] = Field(default_factory=list, max_length=12)
    competitors: list[Short] = Field(default_factory=list, max_length=12)
    unique_benefits: list[Short] = Field(default_factory=list, max_length=12)
    packages: list[Package] = Field(default_factory=list, max_length=10)


class ProductOverview(BaseModel):
    id: uuid.UUID
    name: str
    category: str | None
    completeness: int
    missing: list[dict[str, str]]
    market: MarketInfo
    reports: int


class ReportCreate(BaseModel):
    product_id: uuid.UUID
    country: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]
    industries: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]] = Field(default_factory=list, max_length=8)
    use_ai: bool = True


class ReportBatchCreate(BaseModel):
    product_ids: list[uuid.UUID] = Field(min_length=1, max_length=10)
    country: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]
    industries: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]] = Field(default_factory=list, max_length=8)
    use_ai: bool = True


class Evidence(BaseModel):
    finding: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
    source_url: str | None = Field(default=None, max_length=500)
    observed_on: date | None = None

    @field_validator("source_url")
    @classmethod
    def _link(cls, v: str | None) -> str | None:
        v = (v or "").strip() or None
        if v and not re.match(r"^https?://[^\s/]+\.[^\s]+$", v):
            raise ValueError("must be a web link starting with http:// or https://")
        return v


class ProspectCreate(BaseModel):
    company_name: Short
    industry: str | None = Field(default=None, max_length=120)
    country: str | None = Field(default=None, max_length=80)
    city: str | None = Field(default=None, max_length=120)
    company_size: Literal[SIZES] | None = None  # type: ignore[valid-type]
    website: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=2000)
    evidence: list[Evidence] = Field(default_factory=list, max_length=20)
    contact_channel: Literal["business_phone", "business_email", "contact_form"] | None = None
    contact_value: str | None = Field(default=None, max_length=320)
    contact_source_url: str | None = Field(default=None, max_length=500)

    @field_validator("website", "contact_source_url")
    @classmethod
    def _url(cls, v: str | None) -> str | None:
        v = (v or "").strip() or None
        if v and not re.match(r"^https?://[^\s/]+\.[^\s]+$", v):
            raise ValueError("must be a web link starting with http:// or https://")
        return v

    @model_validator(mode="after")
    def _contact(self) -> ProspectCreate:
        value = (self.contact_value or "").strip() or None
        self.contact_value = value
        if bool(value) != bool(self.contact_channel):
            raise ValueError("give both the contact channel and the contact, or neither")
        if self.contact_channel == "business_email":
            if not value or not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", value):
                raise ValueError("contact value: not an e-mail address")
            if value.rsplit("@", 1)[1].lower() in _PERSONAL:
                raise ValueError("contact value: personal mailboxes are not stored; use the company's published address")
        if self.contact_channel == "business_phone" and value and len(re.sub(r"\D", "", value)) < 6:
            raise ValueError("contact value: not a phone number")
        if self.contact_channel == "contact_form" and value and not re.match(r"^https?://", value):
            raise ValueError("contact value: a contact form must be a web link")
        return self


class ProspectRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    company_name: str
    industry: str | None
    country: str | None
    city: str | None
    company_size: str | None
    website: str | None
    description: str | None
    evidence: list[dict[str, Any]]
    contact_channel: str | None
    contact_value: str | None
    contact_source_url: str | None
    score: int
    grade: str = ""
    breakdown: dict[str, Any]
    do_not_call: bool
    outreach_status: str
    source: str = "manual"
    verification: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class DiscoverRequest(BaseModel):
    city: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]
    industry: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]


class Suggestion(BaseModel):
    """Which kinds of businesses may buy a product, from its sales strategy."""

    query: str
    strategy: str
    strategy_name: str
    industries: list[str]
    note: str


class DiscoverResult(BaseModel):
    found: int
    added: int
    skipped_duplicates: int
    source: str
    prospects: list[ProspectRead]


class ReportSummary(BaseModel):
    id: uuid.UUID
    product_id: uuid.UUID
    product_name: str
    country: str
    industries: list[str]
    generator: str
    model: str | None
    warnings: list[str]
    prospects: int
    created_at: datetime


class ReportRead(BaseModel):
    id: uuid.UUID
    product_id: uuid.UUID
    product_name: str
    country: str
    industries: list[str]
    generator: str
    model: str | None
    content: dict[str, Any]
    warnings: list[str]
    created_at: datetime
    prospects: list[ProspectRead]


class ReportList(BaseModel):
    items: list[ReportSummary]
    total: int
