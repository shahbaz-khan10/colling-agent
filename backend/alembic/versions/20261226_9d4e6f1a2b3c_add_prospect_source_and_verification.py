"""add prospect source and website verification

Revision ID: 9d4e6f1a2b3c
Revises: 7c3b2e91a4f0
Create Date: 2026-12-26 11:00:00+00:00

Only adds two columns with defaults.
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "9d4e6f1a2b3c"
down_revision: str | None = "7c3b2e91a4f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("prospects", sa.Column("source", sa.String(length=30), server_default="manual", nullable=False))
    op.add_column("prospects", sa.Column("verification", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False))


def downgrade() -> None:
    op.drop_column("prospects", "verification")
    op.drop_column("prospects", "source")
