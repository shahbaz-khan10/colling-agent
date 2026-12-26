"""add product intelligence (market info, research reports, prospects)

Revision ID: 5e1a7c0d9b21
Revises: 8d12806b8f0a
Create Date: 2026-12-26 08:30:00+00:00

Only adds: a column with a default and two new tables.
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "5e1a7c0d9b21"
down_revision: str | None = "8d12806b8f0a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("products", sa.Column("market", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False))
    op.create_table(
        "product_research_reports",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("country", sa.String(length=80), nullable=False),
        sa.Column("industries", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("generator", sa.String(length=20), nullable=False),
        sa.Column("model", sa.String(length=200), nullable=True),
        sa.Column("content", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("warnings", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_product_research_reports_created_by_users"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name=op.f("fk_product_research_reports_organization_id_organizations"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], name=op.f("fk_product_research_reports_product_id_products"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_research_reports")),
    )
    op.create_index(op.f("ix_product_research_reports_organization_id"), "product_research_reports", ["organization_id"])
    op.create_index(op.f("ix_product_research_reports_product_id"), "product_research_reports", ["product_id"])
    op.create_table(
        "prospects",
        sa.Column("report_id", sa.Uuid(), nullable=False),
        sa.Column("company_name", sa.String(length=200), nullable=False),
        sa.Column("industry", sa.String(length=120), nullable=True),
        sa.Column("country", sa.String(length=80), nullable=True),
        sa.Column("city", sa.String(length=120), nullable=True),
        sa.Column("company_size", sa.String(length=20), nullable=True),
        sa.Column("website", sa.String(length=300), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("contact_channel", sa.String(length=30), nullable=True),
        sa.Column("contact_value", sa.String(length=320), nullable=True),
        sa.Column("contact_source_url", sa.String(length=500), nullable=True),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("breakdown", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("do_not_call", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("outreach_status", sa.String(length=20), server_default="not_contacted", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["report_id"], ["product_research_reports.id"], name=op.f("fk_prospects_report_id_product_research_reports"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_prospects")),
    )
    op.create_index(op.f("ix_prospects_report_id"), "prospects", ["report_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_prospects_report_id"), table_name="prospects")
    op.drop_table("prospects")
    op.drop_index(op.f("ix_product_research_reports_product_id"), table_name="product_research_reports")
    op.drop_index(op.f("ix_product_research_reports_organization_id"), table_name="product_research_reports")
    op.drop_table("product_research_reports")
    op.drop_column("products", "market")
