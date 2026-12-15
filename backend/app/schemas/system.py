from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class SystemInfoResponse(BaseModel):
    """Public, non-sensitive facts about the running service.

    Never add secrets, connection strings, host names, file paths or
    dependency versions here: this endpoint is unauthenticated.
    """

    name: str
    version: str
    environment: str
    api_version: str
    phase: int
    docs_url: str | None
    started_at: datetime
    uptime_seconds: float
