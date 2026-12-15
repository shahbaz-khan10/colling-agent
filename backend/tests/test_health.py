from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.database.session import DatabaseStatus
from app.services import health_service

HEALTH_PATHS = ["/health", "/api/v1/health"]


@pytest.mark.db
@pytest.mark.parametrize("path", HEALTH_PATHS)
def test_health_reports_ok_when_database_is_reachable(client: TestClient, path: str) -> None:
    response = client.get(path)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["app"]["status"] == "ok"
    assert body["database"]["status"] == "ok"
    assert body["database"]["latency_ms"] >= 0
    assert body["environment"] == "test"
    assert response.headers["X-Request-ID"]


@pytest.mark.parametrize("path", HEALTH_PATHS)
def test_health_reports_degraded_when_database_is_down(
    client: TestClient, path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        health_service,
        "check_database_connection",
        lambda: DatabaseStatus(ok=False, latency_ms=None, error="Database is unreachable"),
    )

    response = client.get(path)

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["app"]["status"] == "ok"
    assert body["database"] == {
        "status": "error",
        "latency_ms": None,
        "message": "Database is unreachable",
    }


def test_incoming_request_id_is_echoed_when_safe(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        health_service, "check_database_connection", lambda: DatabaseStatus(ok=True, latency_ms=1.0)
    )
    response = client.get("/health", headers={"X-Request-ID": "abc-123"})
    assert response.headers["X-Request-ID"] == "abc-123"

    response = client.get("/health", headers={"X-Request-ID": "bad id\nwith newline"})
    assert response.headers["X-Request-ID"] != "bad id\nwith newline"
