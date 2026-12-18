"""Prometheus metrics (Phase 12): request counts and timings, and the health of every part.

Labels hold route templates, methods, statuses and component names only: never a phone
number, a name, a message or anything else about a customer."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from sqlalchemy import func, select

from app.core.logging import get_logger
from app.database.session import check_database_connection, get_sessionmaker

logger = get_logger(__name__)

METRICS_PATH = "/metrics"
# Calls that ended in the last RECENT_CALLS_MINUTES, by status: failed calls are alerted on.
RECENT_CALLS_MINUTES = 15

HTTP_REQUESTS = Counter(
    "sales_agent_http_requests_total", "HTTP requests answered", ["method", "route", "status"]
)
HTTP_LATENCY = Histogram(
    "sales_agent_http_request_duration_seconds",
    "Time to answer an HTTP request",
    ["method", "route"],
    buckets=(0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60),
)
COMPONENT_UP = Gauge(
    "sales_agent_component_up", "1 when the part works, 0 when it does not", ["component"]
)
COMPONENT_CHECK_SECONDS = Gauge(
    "sales_agent_component_check_seconds", "How long the last health check took", ["component"]
)
TELEPHONY_ENABLED = Gauge("sales_agent_telephony_enabled", "1 when a telephony provider is configured")
ACTIVE_CALLS = Gauge("sales_agent_active_calls", "Phone calls in progress")
VOICE_SESSIONS = Gauge("sales_agent_voice_sessions", "Browser voice conversations open")
RECENT_CALLS = Gauge(
    "sales_agent_calls_ended_recent",
    f"Calls that ended in the last {RECENT_CALLS_MINUTES} minutes, by final status",
    ["status"],
)

# The model checks ask Ollama; a stuck server must not hold the scrape.
_CHECK_TIMEOUT_S = 8.0


def route_label(request: Request) -> str:
    """The address with every value from it replaced by its name: /customers/{customer_id}."""
    if request.scope.get("route") is None:
        return "unmatched"  # 404s: unknown addresses must not each become a new series
    path = request.url.path
    for name, value in request.path_params.items():
        path = path.replace(f"/{value}", f"/{{{name}}}", 1)
    return path


def observe_request(request: Request, status_code: int, seconds: float) -> None:
    if request.url.path == METRICS_PATH:
        return
    route = route_label(request)
    HTTP_REQUESTS.labels(request.method, route, str(status_code)).inc()
    HTTP_LATENCY.labels(request.method, route).observe(seconds)


async def _timed(name: str, check: Any) -> None:
    start = time.perf_counter()
    try:
        ok = bool(await asyncio.wait_for(check(), _CHECK_TIMEOUT_S))
    except Exception as exc:  # noqa: BLE001 - any failure means "down"
        logger.warning("Health check failed", extra={"component": name, "error_type": type(exc).__name__})
        ok = False
    COMPONENT_UP.labels(name).set(1 if ok else 0)
    COMPONENT_CHECK_SECONDS.labels(name).set(round(time.perf_counter() - start, 4))


def _recent_calls() -> dict[str, int]:
    from app.models.call import Call, CallStatus

    since = datetime.now(UTC) - timedelta(minutes=RECENT_CALLS_MINUTES)
    with get_sessionmaker()() as db:
        rows = db.execute(
            select(Call.status, func.count()).where(Call.ended_at >= since).group_by(Call.status)
        ).all()
    counts = {s.value: 0 for s in CallStatus}
    counts.update({(s.value if hasattr(s, "value") else str(s)): n for s, n in rows})
    return counts


async def _collect(app: FastAPI) -> None:
    state = app.state

    async def database() -> bool:
        return (await asyncio.to_thread(check_database_connection)).ok

    async def ai() -> bool:
        return (await state.ai.llm.status()).status == "ok"

    async def stt() -> bool:
        return (await state.stt.service.status()).ready

    async def tts() -> bool:
        return (await state.tts.service.status()).ready

    async def vad() -> bool:
        return bool(state.realtime.vad_ready)

    checks = {"database": database, "ai": ai, "stt": stt, "tts": tts, "vad": vad}
    telephony = getattr(state, "telephony", None)
    service = getattr(telephony, "service", None)
    TELEPHONY_ENABLED.set(1 if service is not None else 0)
    if service is not None:

        async def phone() -> bool:
            return (await service.provider.status()).connected

        checks["telephony"] = phone
        ACTIVE_CALLS.set(len(service.calls))
    else:
        ACTIVE_CALLS.set(0)
    VOICE_SESSIONS.set(len(state.realtime.sessions))
    await asyncio.gather(*(_timed(name, check) for name, check in checks.items()))
    try:
        for status, count in (await asyncio.to_thread(_recent_calls)).items():
            RECENT_CALLS.labels(status).set(count)
    except Exception as exc:  # noqa: BLE001 - the database alert covers this
        logger.warning("Call counts unavailable", extra={"error_type": type(exc).__name__})


def add_metrics_route(app: FastAPI) -> None:
    async def metrics(request: Request) -> Response:
        await _collect(request.app)
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    app.add_api_route(METRICS_PATH, metrics, methods=["GET"], include_in_schema=False)


__all__ = ["METRICS_PATH", "add_metrics_route", "observe_request"]
