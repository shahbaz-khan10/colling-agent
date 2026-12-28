"""universal product fields (benefits, audience, terms) and appointment label

Revision ID: b5a7c3d1e2f4
Revises: 9d4e6f1a2b3c
Create Date: 2026-12-26 13:00:00+00:00

Only adds columns with defaults.
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b5a7c3d1e2f4"
down_revision: str | None = "9d4e6f1a2b3c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_LISTS = ("benefits", "target_audience", "terms")


def upgrade() -> None:
    for name in _LISTS:
        op.add_column("products", sa.Column(name, postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False))
    op.add_column("appointments", sa.Column("label", sa.String(length=40), nullable=True))


def downgrade() -> None:
    op.drop_column("appointments", "label")
    for name in _LISTS:
        op.drop_column("products", name)
