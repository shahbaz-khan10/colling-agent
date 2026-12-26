"""/api/v1/ai endpoints with a fake model provider and the real database."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from app.ai.prompts import VERIFICATION_RESPONSE
from app.ai.runtime import build_runtime
from app.core.config import get_settings
from app.database.session import get_sessionmaker
from app.main import app
from app.models import Conversation
from tests.fakes import FAKE_MODEL, FakeProvider

pytestmark = pytest.mark.db

Install = Callable[..., FakeProvider]


@pytest.fixture
def ai_client() -> Iterator[tuple[TestClient, Install]]:
    started = datetime.now(UTC)
    with TestClient(app) as client:
        real = app.state.ai

        def install(provider: FakeProvider | None = None, **overrides: object) -> FakeProvider:
            provider = provider or FakeProvider()
            settings = get_settings().model_copy(update={"ollama_model": FAKE_MODEL, **overrides})
            app.state.ai = build_runtime(settings, provider=provider)
            return provider

        install()
        try:
            yield client, install
        finally:
            app.state.ai = real
    # Remove conversations created by this test.
    with get_sessionmaker()() as session:
        session.execute(delete(Conversation).where(Conversation.created_at >= started))
        session.commit()


def _count_conversations() -> int:
    with get_sessionmaker()() as session:
        return session.scalar(select(func.count()).select_from(Conversation)) or 0


def _sse_events(text: str) -> list[tuple[str, dict]]:
    events = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


def test_chat_creates_conversation_and_persists_both_messages(ai_client: tuple[TestClient, Install]) -> None:
    client, install = ai_client
    install(FakeProvider(["Hello! How can I help you today?"]))

    r = client.post("/api/v1/ai/chat", json={"message": "Hi there"})

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["reply"]["content"] == "Hello! How can I help you today?"
    assert body["reply"]["role"] == "assistant" and body["reply"]["sequence"] == 2
    assert body["user_message"]["content"] == "Hi there" and body["user_message"]["sequence"] == 1
    assert body["model"] == FAKE_MODEL
    assert body["usage"]["prompt_tokens"] == 42
    assert body["latency"]["total_ms"] >= 0 and body["latency"]["first_token_ms"] is None
    assert body["guardrails"] == {"triggered": False, "rules": [], "truncated": False}

    cid = body["conversation_id"]
    conv = client.get(f"/api/v1/ai/conversations/{cid}").json()
    assert conv["message_count"] == 2 and conv["title"] == "Hi there" and conv["response_mode"] == "phone"
    msgs = client.get(f"/api/v1/ai/conversations/{cid}/messages").json()["items"]
    assert [(m["role"], m["content"]) for m in msgs] == [
        ("user", "Hi there"),
        ("assistant", "Hello! How can I help you today?"),
    ]


def test_usage_is_null_when_provider_reports_none(ai_client: tuple[TestClient, Install]) -> None:
    client, install = ai_client
    install(FakeProvider(["Hi."], report_usage=False))
    body = client.post("/api/v1/ai/chat", json={"message": "Hi"}).json()
    assert body["usage"] is None
    assert body["reply"]["prompt_tokens"] is None and body["reply"]["completion_tokens"] is None


def test_follow_up_sends_history_and_system_prompt(ai_client: tuple[TestClient, Install]) -> None:
    client, install = ai_client
    fake = install(FakeProvider(["First answer.", "Second answer."]))

    cid = client.post("/api/v1/ai/chat", json={"message": "Question one"}).json()["conversation_id"]
    client.post("/api/v1/ai/chat", json={"message": "And a follow-up?", "conversation_id": cid})

    sent = fake.requests[-1]
    assert sent[0].role == "system" and "AI sales assistant" in sent[0].content
    assert [(m.role, m.content) for m in sent[1:-2]] == [("user", "Question one"), ("assistant", "First answer.")]
    # This turn's knowledge comes after the history, so the start of the prompt never changes.
    assert sent[-2].role == "system" and "VERIFIED INFORMATION" in sent[-2].content
    assert (sent[-1].role, sent[-1].content) == ("user", "And a follow-up?")
    assert "VERIFIED INFORMATION:\n" not in sent[0].content


def test_context_window_limits_history(ai_client: tuple[TestClient, Install]) -> None:
    client, install = ai_client
    fake = install(FakeProvider(["Reply."]), ai_context_messages=2)

    cid = client.post("/api/v1/ai/chat", json={"message": "m1"}).json()["conversation_id"]
    for text in ("m2", "m3"):
        client.post("/api/v1/ai/chat", json={"message": text, "conversation_id": cid})

    sent = fake.requests[-1]
    # system + last 2 stored messages (m2, its reply) + the new message.
    assert [m.content for m in sent[1:] if m.role != "system"] == ["m2", "Reply.", "m3"]


def test_conversations_are_isolated(ai_client: tuple[TestClient, Install]) -> None:
    client, install = ai_client
    fake = install(FakeProvider(["ok."]))

    a = client.post("/api/v1/ai/chat", json={"message": "Customer A secret"}).json()["conversation_id"]
    b = client.post("/api/v1/ai/chat", json={"message": "Customer B hello"}).json()["conversation_id"]
    client.post("/api/v1/ai/chat", json={"message": "B again", "conversation_id": b})

    sent_text = " ".join(m.content for m in fake.requests[-1])
    assert "Customer A secret" not in sent_text and "Customer B hello" in sent_text
    a_msgs = client.get(f"/api/v1/ai/conversations/{a}/messages").json()["items"]
    assert all(m["conversation_id"] == a for m in a_msgs) and len(a_msgs) == 2


def test_guardrail_replaces_invented_price(ai_client: tuple[TestClient, Install]) -> None:
    client, install = ai_client
    install(FakeProvider(["Great choice. The premium plan costs $49 a month. Shall I sign you up?"]))

    body = client.post("/api/v1/ai/chat", json={"message": "How much is premium?"}).json()

    assert body["reply"]["content"] == f"Great choice. {VERIFICATION_RESPONSE}"
    assert body["reply"]["finish_reason"] == "guardrail"
    assert body["guardrails"]["triggered"] is True and body["guardrails"]["rules"] == ["price"]


def test_phone_mode_strips_markdown_and_limits_length(ai_client: tuple[TestClient, Install]) -> None:
    client, install = ai_client
    install(FakeProvider(["**Sure!**\n- Point one.\n- Point two.\n- Point three.\n- Point four."]))
    body = client.post("/api/v1/ai/chat", json={"message": "Tell me"}).json()
    assert body["reply"]["content"] == "Sure! Point one. Point two."
    assert body["guardrails"]["truncated"] is True


def test_streaming_sends_sentences_then_done_and_persists(ai_client: tuple[TestClient, Install]) -> None:
    client, install = ai_client
    install(FakeProvider(["Happy to help. What would you like to know?"]))

    r = client.post("/api/v1/ai/chat", json={"message": "Hello", "stream": True})

    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    events = _sse_events(r.text)
    assert [e for e, _ in events] == ["start", "delta", "delta", "done"]
    assert [d["text"] for e, d in events if e == "delta"] == ["Happy to help.", "What would you like to know?"]
    done = events[-1][1]
    assert done["reply"]["content"] == "Happy to help. What would you like to know?"
    assert done["latency"]["first_token_ms"] is not None
    msgs = client.get(f"/api/v1/ai/conversations/{done['conversation_id']}/messages").json()["items"]
    assert len(msgs) == 2


def test_streaming_stops_at_guardrail(ai_client: tuple[TestClient, Install]) -> None:
    client, install = ai_client
    install(FakeProvider(["Sure. It is $99 today. Buy now."]))
    events = _sse_events(client.post("/api/v1/ai/chat", json={"message": "Price?", "stream": True}).text)
    deltas = [d["text"] for e, d in events if e == "delta"]
    assert deltas == ["Sure.", VERIFICATION_RESPONSE]
    assert events[-1][1]["guardrails"]["rules"] == ["price"]


def test_streaming_disabled_returns_400(ai_client: tuple[TestClient, Install]) -> None:
    client, install = ai_client
    install(ai_streaming_enabled=False)
    r = client.post("/api/v1/ai/chat", json={"message": "Hi", "stream": True})
    assert r.status_code == 400 and r.json()["error"]["code"] == "streaming_disabled"


def test_create_list_reset_and_delete(ai_client: tuple[TestClient, Install]) -> None:
    client, _ = ai_client
    r = client.post("/api/v1/ai/conversations", json={"mode": "chat", "channel": "playground", "external_ref": "call-1"})
    assert r.status_code == 201
    conv = r.json()
    assert conv["response_mode"] == "chat" and conv["message_count"] == 0

    cid = conv["id"]
    client.post("/api/v1/ai/chat", json={"message": "Hi", "conversation_id": cid})
    assert any(c["id"] == cid for c in client.get("/api/v1/ai/conversations?limit=100").json()["items"])

    reset = client.post(f"/api/v1/ai/conversations/{cid}/reset").json()
    assert reset["message_count"] == 0
    assert client.get(f"/api/v1/ai/conversations/{cid}/messages").json()["items"] == []

    assert client.delete(f"/api/v1/ai/conversations/{cid}").status_code == 204
    missing = client.get(f"/api/v1/ai/conversations/{cid}")
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "conversation_not_found"


@pytest.mark.parametrize(
    ("payload", "status", "code"),
    [
        ({"message": "   "}, 422, "validation_error"),
        ({"message": ""}, 422, "validation_error"),
        ({"message": "hi", "unexpected": 1}, 422, "validation_error"),
        ({"message": "hi", "conversation_id": "not-a-uuid"}, 422, "validation_error"),
        ({"message": "x" * 2001}, 422, "message_too_long"),
        ({"message": "hi", "conversation_id": "00000000-0000-0000-0000-000000000000"}, 404, "conversation_not_found"),
    ],
)
def test_chat_validation_errors(
    ai_client: tuple[TestClient, Install], payload: dict, status: int, code: str
) -> None:
    client, install = ai_client
    install(ai_max_input_chars=2000)
    r = client.post("/api/v1/ai/chat", json=payload)
    assert r.status_code == status, r.text
    assert r.json()["error"]["code"] == code


def test_missing_model_is_503_and_creates_nothing(ai_client: tuple[TestClient, Install]) -> None:
    client, install = ai_client
    install(FakeProvider(installed=("other:1b",)))
    before = _count_conversations()

    for stream in (False, True):
        r = client.post("/api/v1/ai/chat", json={"message": "Hi", "stream": stream})
        assert r.status_code == 503
        error = r.json()["error"]
        assert error["code"] == "model_not_available"
        assert error["details"] == {"installed_models": ["other:1b"]}
    assert _count_conversations() == before


def test_ai_health_and_models(ai_client: tuple[TestClient, Install]) -> None:
    client, install = ai_client
    install()
    health = client.get("/api/v1/ai/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok" and health.json()["model"] == FAKE_MODEL
    assert "localhost" not in health.text and "11434" not in health.text

    models = client.get("/api/v1/ai/models").json()
    assert models["configured_model_installed"] is True
    assert models["models"][0]["is_configured"] is True

    install(FakeProvider(installed=("other:1b",)))
    degraded = client.get("/api/v1/ai/health")
    assert degraded.status_code == 503 and degraded.json()["status"] == "degraded"
    assert "not installed" in degraded.json()["message"]

    install(FakeProvider(reachable=False))
    down = client.get("/api/v1/ai/health")
    assert down.status_code == 503 and down.json()["status"] == "unavailable"
    r = client.get("/api/v1/ai/models")
    assert r.status_code == 503 and r.json()["error"]["code"] == "llm_unavailable"
