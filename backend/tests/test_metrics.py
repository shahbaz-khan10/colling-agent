"""Phase 12: Prometheus metrics, the Ollama gateway key and production configuration checks."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from app.ai.providers.ollama_provider import OllamaProvider
from app.core import metrics
from app.core.config import ConfigurationError, load_settings
from app.database.session import DatabaseStatus
from app.knowledge.embeddings import OllamaEmbedder
from app.services import health_service

VALID_URL = "postgresql+psycopg://user:pass@localhost:5432/db"
VALID_KEY = "x" * 32


@pytest.fixture
def healthy_db(monkeypatch: pytest.MonkeyPatch) -> None:
    up = lambda: DatabaseStatus(ok=True, latency_ms=1.0)  # noqa: E731
    monkeypatch.setattr(metrics, "check_database_connection", up)
    monkeypatch.setattr(health_service, "check_database_connection", up)
    monkeypatch.setattr(metrics, "_recent_calls", lambda: {"completed": 4, "failed": 2})


def _value(text: str, prefix: str) -> float:
    for line in text.splitlines():
        if line.startswith(prefix):
            return float(line.rsplit(" ", 1)[1])
    raise AssertionError(f"{prefix} not in /metrics")


def test_metrics_count_requests_by_route_template(client: TestClient, healthy_db: None) -> None:
    client.get("/health")
    client.get("/api/v1/crm/customers/7f1c3a52-0000-4000-8000-000000000000")  # 401: not signed in
    body = client.get("/metrics")
    assert body.status_code == 200
    assert body.headers["content-type"].startswith("text/plain")
    text = body.text
    assert _value(text, 'sales_agent_http_requests_total{method="GET",route="/health",status="200"}') >= 1
    # The template, never the id in the address.
    assert 'route="/api/v1/crm/customers/{customer_id}"' in text
    assert "7f1c3a52" not in text
    assert 'route="/metrics"' not in text
    client.get("/no/such/page/12345")
    assert 'route="unmatched"' in client.get("/metrics").text


def test_metrics_report_every_part_and_recent_calls(client: TestClient, healthy_db: None) -> None:
    text = client.get("/metrics").text
    assert _value(text, 'sales_agent_component_up{component="database"}') == 1
    for part in ("ai", "stt", "tts", "vad"):
        assert f'sales_agent_component_up{{component="{part}"}}' in text
    assert _value(text, "sales_agent_telephony_enabled ") == 0
    assert _value(text, 'sales_agent_calls_ended_recent{status="failed"}') == 2


def test_database_down_is_reported(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(metrics, "check_database_connection", lambda: DatabaseStatus(False, None, "down"))
    monkeypatch.setattr(metrics, "_recent_calls", lambda: {})
    assert _value(client.get("/metrics").text, 'sales_agent_component_up{component="database"}') == 0


def test_metrics_can_be_turned_off() -> None:
    from app.main import create_app

    settings = load_settings(_env_file=None, secret_key=VALID_KEY, database_url=VALID_URL, metrics_enabled=False)
    paths = {getattr(r, "path", "") for r in create_app(settings).routes}
    assert "/metrics" not in paths and "/health" in paths


@pytest.mark.anyio
async def test_ollama_gateway_key_is_sent_by_chat_and_embeddings() -> None:
    seen: list[str | None] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization"))
        if request.url.path == "/api/embed":
            return httpx.Response(200, json={"embeddings": [[0.6, 0.8]]})
        return httpx.Response(200, json={"version": "1"})

    provider = OllamaProvider(
        "https://ai.example.test", timeout=5, connect_timeout=1, api_key="k" * 40,
        transport=httpx.MockTransport(record),
    )
    await provider._client.get("/api/version")
    embedder = OllamaEmbedder(base_url="https://ai.example.test", model="m", timeout=5, batch_size=4, api_key="k" * 40)
    embedder._client = httpx.AsyncClient(
        base_url="https://ai.example.test", headers=embedder._client.headers, transport=httpx.MockTransport(record)
    )
    await embedder.embed(["hello"])
    assert seen == [f"Bearer {'k' * 40}"] * 2

    plain = OllamaProvider("http://ollama.test", timeout=5, connect_timeout=1, transport=httpx.MockTransport(record))
    await plain._client.get("/api/version")
    assert seen[-1] is None


@pytest.mark.parametrize(
    "field", ["telephony_api_key", "asterisk_ari_password", "ollama_api_key"]
)
def test_placeholder_secrets_are_refused_in_production(field: str) -> None:
    values = {"secret_key": VALID_KEY, "database_url": VALID_URL, field: "change-me-" + "y" * 40}
    assert load_settings(_env_file=None, **values).app_env != "production"
    with pytest.raises(ConfigurationError, match="placeholder value"):
        load_settings(_env_file=None, app_env="production", **values)


def test_production_refuses_a_placeholder_database_password_and_any_origin() -> None:
    with pytest.raises(ConfigurationError, match="DATABASE_URL"):
        load_settings(
            _env_file=None, app_env="production", secret_key=VALID_KEY,
            database_url="postgresql+psycopg://sales_agent:change-me@db:5432/sales_agent",
        )
    with pytest.raises(ConfigurationError, match="CORS_ORIGINS"):
        load_settings(_env_file=None, app_env="production", secret_key=VALID_KEY, database_url=VALID_URL, cors_origins="*")
