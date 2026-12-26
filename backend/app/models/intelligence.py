"""Product intelligence and customer targeting (Phase 7, task 01).

A report is what the system worked out about one product for one target country: the
ideal customer profile, the research strategy and the scoring criteria. Prospects are
companies a person found in public sources and entered with their evidence; the system
scores them and never contacts them."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, false
from sqlalchemy import text as sql
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class ProductResearchReport(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "product_research_reports"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    country: Mapped[str] = mapped_column(String(80), nullable=False)
    # Industries the user asked to focus on (empty = let the system suggest).
    industries: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list, server_default=sql("'[]'::jsonb"))
    generator: Mapped[str] = mapped_column(String(20), nullable=False)  # "ai" | "rules"
    model: Mapped[str | None] = mapped_column(String(200))
    # The whole report: summary, profile, strategy, criteria. Every finding says where it came from.
    content: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    warnings: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list, server_default=sql("'[]'::jsonb"))


class Prospect(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A company (never a private person) that might need the product."""

    __tablename__ = "prospects"

    report_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("product_research_reports.id", ondelete="CASCADE"), nullable=False, index=True
    )
    company_name: Mapped[str] = mapped_column(String(200), nullable=False)
    industry: Mapped[str | None] = mapped_column(String(120))
    country: Mapped[str | None] = mapped_column(String(80))
    city: Mapped[str | None] = mapped_column(String(120))
    company_size: Mapped[str | None] = mapped_column(String(20))
    website: Mapped[str | None] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(Text)
    # [{"finding", "source_url", "observed_on"}]: no source = unverified, worth no points.
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list, server_default=sql("'[]'::jsonb"))
    # A company's published business contact only, with where it was published.
    contact_channel: Mapped[str | None] = mapped_column(String(30))
    contact_value: Mapped[str | None] = mapped_column(String(320))
    contact_source_url: Mapped[str | None] = mapped_column(String(500))
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    # {"factor": {"points", "max", "reason"}}
    breakdown: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    do_not_call: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    # "manual" (a person entered it) or "openstreetmap" (found automatically, public data).
    source: Mapped[str] = mapped_column(String(30), nullable=False, default="manual", server_default="manual")
    # Website check: {"checked_at", "reachable", "status", "final_url", "title", "allowed_by_robots", "error"}
    verification: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict, server_default=sql("'{}'::jsonb"))
    # Nobody is contacted in this phase; later outreach must record consent and opt-outs here.
    outreach_status: Mapped[str] = mapped_column(String(20), nullable=False, default="not_contacted", server_default="not_contacted")
