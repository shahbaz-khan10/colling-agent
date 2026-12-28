"""Product catalogue and product knowledge (Phase 6).

`products` holds the authoritative business data: price, stock and offers are
read from these rows at answer time, never from embeddings. Descriptive
content (description, features, specifications, FAQs, limitations) and
imported documents are split into `knowledge_chunks`, each with an embedding
for semantic search.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, REAL
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


def _enum(cls: type[enum.Enum], name: str) -> Enum:
    return Enum(cls, name=name, values_callable=lambda e: [m.value for m in e])


class StockStatus(str, enum.Enum):
    IN_STOCK = "in_stock"
    LOW_STOCK = "low_stock"
    OUT_OF_STOCK = "out_of_stock"
    PREORDER = "preorder"
    DISCONTINUED = "discontinued"
    NOT_TRACKED = "not_tracked"


class DocumentType(str, enum.Enum):
    PDF = "pdf"
    DOCX = "docx"
    TEXT = "text"


class ChunkKind(str, enum.Enum):
    OVERVIEW = "overview"
    FEATURES = "features"
    SPECIFICATIONS = "specifications"
    FAQ = "faq"
    LIMITATIONS = "limitations"
    DOCUMENT = "document"


class Product(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "products"
    # Nullable until authentication exists (same as conversations).
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    sku: Mapped[str | None] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    # Lower-cased, space-normalized name: names are unique case-insensitively.
    name_key: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    category: Mapped[str | None] = mapped_column(String(100), index=True)
    description: Mapped[str | None] = mapped_column(Text)
    features: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    # [{"name": ..., "value": ...}] (a list keeps the order; JSONB objects do not).
    specifications: Mapped[list[dict[str, str]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    currency: Mapped[str | None] = mapped_column(String(3))
    # When the price was last confirmed; old prices are not quoted as current.
    price_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # [{"title", "description", "discount_percent", "discount_amount", "valid_from", "valid_until"}]
    offers: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    stock_status: Mapped[StockStatus] = mapped_column(
        _enum(StockStatus, "stock_status"),
        nullable=False,
        default=StockStatus.NOT_TRACKED,
        server_default=StockStatus.NOT_TRACKED.value,
    )
    stock_quantity: Mapped[int | None] = mapped_column(Integer)
    stock_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # [{"question": ..., "answer": ...}]
    faqs: Mapped[list[dict[str, str]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    limitations: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    # Names or SKUs of related products; unknown ones are ignored when answering.
    related: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    # What the product does for a customer, who it is meant for, and the conditions of sale.
    benefits: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    target_audience: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    terms: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    # What the seller says about the market (Phase 7 task 01), all optional: target_market,
    # problems_solved, competitors, unique_benefits (lists of text) and packages
    # ([{"name", "price", "description"}]). Not used in calls, so it never changes what the AI quotes.
    market: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    # Hash of the descriptive content; chunks are rebuilt only when it changes.
    content_hash: Mapped[str | None] = mapped_column(String(64))


class KnowledgeDocument(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """An imported PDF, DOCX or text file, optionally about one product."""

    __tablename__ = "knowledge_documents"

    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"), index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    doc_type: Mapped[DocumentType] = mapped_column(_enum(DocumentType, "document_type"), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    pages: Mapped[int | None] = mapped_column(Integer)


class KnowledgeChunk(UUIDPrimaryKeyMixin, Base):
    """A searchable piece of product or document text and its embedding.

    Product chunks have `product_id`; document chunks have `document_id` (their
    product, if any, comes from the document). Prices, stock and offers are
    never put into chunks.
    """

    __tablename__ = "knowledge_chunks"

    product_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[ChunkKind] = mapped_column(_enum(ChunkKind, "chunk_kind"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    page: Mapped[int | None] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    # Unit-length embedding (PostgreSQL real[]); NULL until it was generated.
    embedding: Mapped[list[float] | None] = mapped_column(ARRAY(REAL))
    embedding_model: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
