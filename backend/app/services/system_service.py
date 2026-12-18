from __future__ import annotations

import time
from datetime import UTC, datetime

from app.core.config import Settings
from app.schemas.system import SystemInfoResponse

CURRENT_PHASE = 11

_STARTED_AT = datetime.now(UTC)
_STARTED_MONOTONIC = time.monotonic()


def build_system_info(settings: Settings) -> SystemInfoResponse:
    return SystemInfoResponse(
        name=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        api_version="v1",
        phase=CURRENT_PHASE,
        docs_url=None if settings.is_production else "/docs",
        started_at=_STARTED_AT,
        uptime_seconds=round(time.monotonic() - _STARTED_MONOTONIC, 1),
    )
