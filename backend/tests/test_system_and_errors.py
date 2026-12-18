from __future__ import annotations

from fastapi.testclient import TestClient

from app.core.config import get_settings


def test_system_info_returns_public_fields_only(client: TestClient) -> None:
    response = client.get("/api/v1/system/info")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "name",
        "version",
        "environment",
        "api_version",
        "phase",
        "docs_url",
        "started_at",
        "uptime_seconds",
    }
    assert body["api_version"] == "v1"
    assert body["phase"] == 11

    settings = get_settings()
    text = response.text
    assert settings.secret_key.get_secret_value() not in text
    assert settings.database_url.get_secret_value() not in text
    assert "postgresql" not in text.lower()


def test_unknown_route_uses_standard_error_shape(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "not_found"
    assert error["request_id"] == response.headers["X-Request-ID"]


def test_cors_allows_configured_origin(client: TestClient) -> None:
    origin = get_settings().cors_origin_list[0]
    response = client.options(
        "/api/v1/health",
        headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
    )
    assert response.headers.get("access-control-allow-origin") == origin


def test_cors_rejects_unknown_origin(client: TestClient) -> None:
    response = client.options(
        "/api/v1/health",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in response.headers
