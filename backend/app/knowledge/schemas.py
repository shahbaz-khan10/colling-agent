"""Request/response models for products and product knowledge."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models import ChunkKind, DocumentType, StockStatus

_SHORT = 300
_LONG = 5000
_FUTURE_TOLERANCE = timedelta(minutes=5)


def _clean(value: str) -> str:
    return " ".join(value.split())


def _clean_list(values: list[str], *, max_len: int) -> list[str]:
    out: list[str] = []
    for v in values:
        v = _clean(v)
        if not v:
            continue
        if len(v) > max_len:
            raise ValueError(f"an item is longer than {max_len} characters")
        if v not in out:
            out.append(v)
    return out


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


class Specification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    value: str = Field(min_length=1, max_length=_SHORT)

    @field_validator("name", "value")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = _clean(v)
        if not v:
            raise ValueError("must not be empty")
        return v


class FAQ(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=3, max_length=500)
    answer: str = Field(min_length=1, max_length=2000)

    @field_validator("question", "answer")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = _clean(v)
        if not v:
            raise ValueError("must not be empty")
        return v


class Offer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    discount_percent: Decimal | None = Field(default=None, gt=0, le=100, max_digits=5, decimal_places=2)
    discount_amount: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    valid_from: datetime | None = None
    valid_until: datetime | None = None

    @field_validator("valid_from", "valid_until")
    @classmethod
    def _tz(cls, v: datetime | None) -> datetime | None:
        return _aware(v)

    @model_validator(mode="after")
    def _check(self) -> Offer:
        self.title = _clean(self.title)
        if self.discount_percent is not None and self.discount_amount is not None:
            raise ValueError("give discount_percent or discount_amount, not both")
        if self.valid_from and self.valid_until and self.valid_until < self.valid_from:
            raise ValueError("valid_until is before valid_from")
        return self

    def is_current(self, now: datetime) -> bool:
        if self.valid_from and now < self.valid_from:
            return False
        return not (self.valid_until and now > self.valid_until)


class _ProductFields(BaseModel):
    """Fields shared by create and update. Validation lives here."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=200)
    sku: str | None = Field(default=None, min_length=1, max_length=64)
    category: str | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=_LONG)
    features: list[str] = Field(default_factory=list, max_length=50)
    specifications: list[Specification] = Field(default_factory=list, max_length=100)
    price: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    price_updated_at: datetime | None = Field(
        default=None, description="When the price was confirmed. Defaults to now when the price changes."
    )
    offers: list[Offer] = Field(default_factory=list, max_length=20)
    stock_status: StockStatus = StockStatus.NOT_TRACKED
    stock_quantity: int | None = Field(default=None, ge=0)
    stock_updated_at: datetime | None = Field(
        default=None, description="When stock was confirmed. Defaults to now when stock changes."
    )
    faqs: list[FAQ] = Field(default_factory=list, max_length=100)
    limitations: list[str] = Field(default_factory=list, max_length=50)
    related: list[str] = Field(default_factory=list, max_length=20, description="Names or SKUs")
    benefits: list[str] = Field(default_factory=list, max_length=30, description="What it does for the customer")
    target_audience: list[str] = Field(default_factory=list, max_length=20, description="Who it is meant for")
    terms: list[str] = Field(default_factory=list, max_length=30, description="Terms and conditions of sale")
    is_active: bool = True

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = _clean(v)
        if not v:
            raise ValueError("must not be empty")
        return v

    @field_validator("sku", "category", "description")
    @classmethod
    def _optional_text(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip() if "\n" in v else _clean(v)
        return v or None

    @field_validator("currency")
    @classmethod
    def _currency(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip().upper()
        if not v.isalpha():
            raise ValueError("must be a three-letter currency code such as USD")
        return v

    @field_validator("features", "related")
    @classmethod
    def _short_list(cls, v: list[str]) -> list[str]:
        return _clean_list(v, max_len=_SHORT)

    @field_validator("limitations", "benefits", "target_audience", "terms")
    @classmethod
    def _limits(cls, v: list[str]) -> list[str]:
        return _clean_list(v, max_len=1000)

    @field_validator("specifications", mode="before")
    @classmethod
    def _spec_dict(cls, v: Any) -> Any:
        # Accept {"Battery": "8 hours"} as well as [{"name": ..., "value": ...}].
        if isinstance(v, dict):
            return [{"name": str(k), "value": "" if val is None else str(val)} for k, val in v.items()]
        return v

    @field_validator("price_updated_at", "stock_updated_at")
    @classmethod
    def _tz(cls, v: datetime | None) -> datetime | None:
        v = _aware(v)
        if v is not None and v > datetime.now(UTC).replace(microsecond=0) + _FUTURE_TOLERANCE:
            raise ValueError("must not be in the future")
        return v


class ProductCreate(_ProductFields):
    pass


class ProductUpdate(_ProductFields):
    """PUT body. Fields left out keep their current value."""

    name: str = Field(default="", max_length=200)  # type: ignore[assignment]

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = _clean(v)
        if not v:
            raise ValueError("must not be empty")
        return v


class IndexStatus(BaseModel):
    chunks: int
    embedded: int
    pending: int


class ProductRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    sku: str | None
    name: str
    category: str | None
    description: str | None
    features: list[str]
    specifications: list[Specification]
    price: Decimal | None
    currency: str | None
    price_updated_at: datetime | None
    offers: list[Offer]
    stock_status: StockStatus
    stock_quantity: int | None
    stock_updated_at: datetime | None
    faqs: list[FAQ]
    limitations: list[str]
    related: list[str]
    benefits: list[str] = []
    target_audience: list[str] = []
    terms: list[str] = []
    is_active: bool
    created_at: datetime
    updated_at: datetime
    index: IndexStatus | None = None


class ProductList(BaseModel):
    items: list[ProductRead]
    total: int
    limit: int
    offset: int


class DocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_id: uuid.UUID | None
    title: str
    filename: str
    doc_type: DocumentType
    size_bytes: int
    pages: int | None
    created_at: datetime
    updated_at: datetime
    index: IndexStatus | None = None


class DocumentList(BaseModel):
    items: list[DocumentRead]
    total: int


class ImportRowError(BaseModel):
    row: int = Field(description="1-based row (CSV: data row after the header; JSON: list position)")
    field: str | None
    message: str


class ImportResult(BaseModel):
    kind: Literal["products", "document"]
    dry_run: bool
    created: int
    updated: int
    unchanged: int
    products: list[uuid.UUID] = Field(default_factory=list)
    document: DocumentRead | None = None
    chunks: int = 0
    embedded: int = 0
    pending: int = 0
    warnings: list[str] = Field(default_factory=list)


class ReindexRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: uuid.UUID | None = None
    force: bool = Field(default=False, description="Rebuild and re-embed every chunk, not only missing ones")


class ReindexResult(BaseModel):
    products: int
    documents: int
    chunks: int
    embedded: int
    pending: int
    duration_ms: float


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=1000)
    limit: int = Field(default=5, ge=1, le=20)
    product_id: uuid.UUID | None = None


class SearchHit(BaseModel):
    chunk_id: uuid.UUID
    kind: ChunkKind
    text: str
    score: float
    vector_score: float | None
    keyword_score: float
    product_id: uuid.UUID | None
    product_name: str | None
    document_id: uuid.UUID | None
    document_title: str | None
    page: int | None
    source: str


class ProductFacts(BaseModel):
    """Authoritative catalogue data for a matched product, read at search time."""

    product_id: uuid.UUID
    name: str
    text: str = Field(description="The fact sheet given to the AI")
    price_quotable: bool
    stock_current: bool
    current_offers: int


class SearchResponse(BaseModel):
    query: str
    mode: Literal["vector", "keyword"]
    embedding_model: str | None
    hits: list[SearchHit]
    products: list[ProductFacts]
    timing_ms: dict[str, float]


class KnowledgeHealth(BaseModel):
    status: Literal["ok", "degraded", "disabled"]
    enabled: bool
    embedding_model: str
    embedding_reachable: bool
    embedding_dimensions: int | None
    embedding_error: str | None
    vector_store: str
    products: int
    active_products: int
    documents: int
    chunks: int
    embedded_chunks: int
    pending_chunks: int
    other_model_chunks: int
    min_score: float
    top_k: int
