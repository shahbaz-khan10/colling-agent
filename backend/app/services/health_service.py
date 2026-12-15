from __future__ import annotations

from datetime import UTC, datetime

from app.core.config import Settings
from app.database.session import check_database_connection
from app.schemas.health import ComponentHealth, HealthResponse


def build_health_report(settings: Settings) -> HealthResponse:
    db = check_database_connection()
    database = ComponentHealth(
        status="ok" if db.ok else "error", latency_ms=db.latency_ms, message=db.error
    )
    return HealthResponse(
        status="ok" if db.ok else "degraded",
        app=ComponentHealth(status="ok"),
        database=database,
        version=settings.app_version,
        environment=settings.app_env,
        timestamp=datetime.now(UTC),
    )
