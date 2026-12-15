"""Engine and session management.

The engine is created lazily on first use so that importing the app (for
example in tests or tooling) never opens a database connection by itself.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    return create_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        connect_args={"connect_timeout": settings.db_connect_timeout_seconds},
    )


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request, always closed."""
    session = get_sessionmaker()()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@dataclass(frozen=True)
class DatabaseStatus:
    ok: bool
    latency_ms: float | None
    error: str | None = None


def check_database_connection() -> DatabaseStatus:
    """Run `SELECT 1` and report whether the database answered.

    The error text returned is deliberately generic: driver messages can
    contain host names or user names, so they are only written to the log.
    """
    start = time.perf_counter()
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001 - any failure means "unhealthy"
        logger.warning("Database health check failed", extra={"error_type": type(exc).__name__})
        return DatabaseStatus(ok=False, latency_ms=None, error="Database is unreachable")
    return DatabaseStatus(ok=True, latency_ms=round((time.perf_counter() - start) * 1000, 2))


def dispose_engine() -> None:
    if get_engine.cache_info().currsize:
        get_engine().dispose()
