"""add campaigns and campaign leads

Revision ID: c8d2e4f6a1b3
Revises: b5a7c3d1e2f4
Create Date: 2026-12-28 10:00:00+00:00

Only adds tables and one nullable column.
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c8d2e4f6a1b3"
down_revision: str | None = "b5a7c3d1e2f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "campaigns",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=True),
        sa.Column("product_name", sa.String(length=200), nullable=True),
        sa.Column("strategy_id", sa.String(length=40), nullable=True),
        sa.Column("audience", sa.Text(), nullable=True),
        sa.Column("purpose", sa.String(length=500), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="draft", nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name=op.f("fk_campaigns_organization_id_organizations"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], name=op.f("fk_campaigns_product_id_products"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_campaigns_created_by_users"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_campaigns")),
    )
    op.create_index(op.f("ix_campaigns_organization_id"), "campaigns", ["organization_id"])
    op.create_table(
        "campaign_leads",
        sa.Column("campaign_id", sa.Uuid(), nullable=False),
        sa.Column("lead_id", sa.Uuid(), nullable=False),
        sa.Column("added_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["campaign_id"], ["campaigns.id"], name=op.f("fk_campaign_leads_campaign_id_campaigns"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["lead_id"], ["leads.id"], name=op.f("fk_campaign_leads_lead_id_leads"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("campaign_id", "lead_id", name=op.f("pk_campaign_leads")),
    )
    op.create_index(op.f("ix_campaign_leads_lead_id"), "campaign_leads", ["lead_id"])
    op.add_column("calls", sa.Column("campaign_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(op.f("fk_calls_campaign_id_campaigns"), "calls", "campaigns", ["campaign_id"], ["id"], ondelete="SET NULL")
    op.create_index(op.f("ix_calls_campaign_id"), "calls", ["campaign_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_calls_campaign_id"), table_name="calls")
    op.drop_constraint(op.f("fk_calls_campaign_id_campaigns"), "calls", type_="foreignkey")
    op.drop_column("calls", "campaign_id")
    op.drop_index(op.f("ix_campaign_leads_lead_id"), table_name="campaign_leads")
    op.drop_table("campaign_leads")
    op.drop_index(op.f("ix_campaigns_organization_id"), table_name="campaigns")
    op.drop_table("campaigns")
