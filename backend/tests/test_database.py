"""Database connectivity tests. Require a running PostgreSQL with migrations
applied (`alembic upgrade head`)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.database.session import check_database_connection, get_engine
from app.models import Organization, User, UserRole

pytestmark = pytest.mark.db

BACKEND_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture
def db_session() -> Iterator[Session]:
    """A session inside a transaction that is always rolled back."""
    connection = get_engine().connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


def test_database_connection_check_succeeds() -> None:
    status = check_database_connection()
    assert status.ok, status.error
    assert status.latency_ms is not None


def test_database_is_postgresql() -> None:
    with get_engine().connect() as conn:
        version = conn.execute(text("SELECT version()")).scalar_one()
    assert version.startswith("PostgreSQL")


def test_migrations_are_at_head() -> None:
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))
    with get_engine().connect() as conn:
        current = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert current == script.get_current_head()


def test_organization_and_user_round_trip(db_session: Session) -> None:
    org = Organization(name="Acme Inc", slug="acme-test")
    org.users.append(User(email="owner@acme.test", full_name="Ada Owner", role=UserRole.OWNER))
    db_session.add(org)
    db_session.flush()

    user = db_session.scalars(select(User).where(User.email == "owner@acme.test")).one()
    assert user.organization_id == org.id
    assert user.role is UserRole.OWNER
    assert user.is_active is True
    assert user.created_at is not None
