from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

ComponentState = Literal["ok", "error"]


class ComponentHealth(BaseModel):
    status: ComponentState
    latency_ms: float | None = Field(default=None, description="Round-trip time of the check")
    message: str | None = None


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    app: ComponentHealth
    database: ComponentHealth
    version: str
    environment: str
    timestamp: datetime
