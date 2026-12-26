"""The voice WebSocket and /api/v1/realtime endpoints, with fake STT, LLM, TTS
and an energy-based speech detector. Tests marked `db` use the real
conversation memory in PostgreSQL."""

from __future__ import annotations

import base64
import io
import uuid
import wave
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from starlette.testclient import WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from app.ai.runtime import build_runtime
from app.core.config import get_settings
from app.database.session import get_sessionmaker
from app.main import app
from app.models import Conversation, ConversationChannel, ConversationEvent, ConversationMessage
from app.realtime.events import DatabaseEventSink, EventRecord, MemoryEventSink
from app.realtime.runtime import build_realtime_runtime
from app.stt.runtime import build_stt_runtime
from app.tts.runtime import build_tts_runtime
from tests.fakes import FAKE_MODEL, FakeProvider
from tests.realtime_fakes import EnergyDetector, silence, speech
from tests.stt_fakes import FakeSTTProvider
from tests.tts_fakes import FakeTTSProvider

WS = "/api/v1/realtime/ws"
FAST = {
    "conv_min_speech_ms": 96,
    "conv_end_silence_ms": 320,
    "conv_pre_roll_ms": 96,
    "conv_incomplete_wait_ms": 480,
    "conv_silence_timeout_s": 30,
    "conv_playback_grace_s": 1.0,
    "conv_barge_in_min_ms": 160,
}


@dataclass
class Fakes:
    stt: FakeSTTProvider
    llm: FakeProvider
    tts: FakeTTSProvider
    events: MemoryEventSink


@pytest.fixture
def voice() -> Iterator[tuple[TestClient, Any]]:
    started = datetime.now(UTC)
    with TestClient(app) as client:
        saved = (app.state.ai, app.state.stt, app.state.tts, app.state.realtime)

        def install(
            *,
            stt: FakeSTTProvider | None = None,
            llm: FakeProvider | None = None,
            tts: FakeTTSProvider | None = None,
            vad: bool = True,
            knowledge: Any = None,
            **overrides: Any,
        ) -> Fakes:
            settings = get_settings().model_copy(update={"ollama_model": FAKE_MODEL, **FAST, **overrides})
            fakes = Fakes(
                stt or FakeSTTProvider("Do you sell wireless headphones?"),
                llm or FakeProvider(["Yes, we do. Which colour would you like?"]),
                tts or FakeTTSProvider(seconds_per_chunk=0.3),
                MemoryEventSink(),
            )
            app.state.ai = build_runtime(settings, provider=fakes.llm, knowledge=knowledge)
            app.state.stt = build_stt_runtime(settings, provider=fakes.stt)
            app.state.tts = build_tts_runtime(settings, provider=fakes.tts)
            app.state.realtime = build_realtime_runtime(
                settings, detector_factory=EnergyDetector if vad else None, events=fakes.events
            )
            if not vad:
                app.state.realtime.detector_factory = None
                app.state.realtime.vad_error = "Silero VAD model not found."
            return fakes

        try:
            yield client, install
        finally:
            app.state.ai, app.state.stt, app.state.tts, app.state.realtime = saved
    with get_sessionmaker()() as session:
        try:
            session.execute(delete(Conversation).where(Conversation.created_at >= started))
            session.commit()
        except Exception:  # noqa: BLE001 - tests without a database
            session.rollback()


class Client:
    """A scripted browser: sends microphone audio, confirms playback."""

    def __init__(self, ws: WebSocketTestSession) -> None:
        self.ws = ws
        self.seen: list[dict[str, Any]] = []

    def send_audio(self, pcm: bytes, chunk_ms: int = 64) -> None:
        step = 2 * 16 * chunk_ms
        for i in range(0, len(pcm), step):
            self.ws.send_bytes(pcm[i : i + step])

    def until(self, kind: str, *, ack: bool = True, **match: Any) -> dict[str, Any]:
        for _ in range(500):
            msg = self.ws.receive_json()
            self.seen.append(msg)
            if msg["type"] == "audio" and ack:
                self.ws.send_json({"type": "playback", "event": "started", "seq": msg["seq"]})
                self.ws.send_json({"type": "playback", "event": "ended", "seq": msg["seq"]})
            if msg["type"] == kind and all(msg.get(k) == v for k, v in match.items()):
                return msg
        raise AssertionError(f"no {kind} event")

    def types(self) -> list[str]:
        return [m["type"] for m in self.seen]


def _open(client: TestClient, start: dict[str, Any] | None = None, **kw: Any) -> Any:
    ws = client.websocket_connect(WS, **kw)
    return ws, start or {"type": "start"}


# --- session start and validation (no database) -------------------------------------------


def test_health_ok_with_all_parts(voice: tuple[TestClient, Any]) -> None:
    client, install = voice
    install()
    body = client.get("/api/v1/realtime/health").json()
    assert body["status"] == "ok"
    assert {k: body[k]["ready"] for k in ("vad", "stt", "ai", "tts")} == dict.fromkeys(("vad", "stt", "ai", "tts"), True)
    assert body["websocket_path"] == WS and body["settings"]["end_silence_ms"] == 320
    assert body["audio_format"].startswith("pcm_s16le")


def test_health_degraded_without_tts(voice: tuple[TestClient, Any]) -> None:
    client, install = voice
    install(tts=FakeTTSProvider(available=False))
    body = client.get("/api/v1/realtime/health").json()
    assert body["status"] == "degraded" and "text only" in body["message"]


def test_health_unavailable_without_stt(voice: tuple[TestClient, Any]) -> None:
    client, install = voice
    install(stt=FakeSTTProvider(available=False))
    response = client.get("/api/v1/realtime/health")
    assert response.status_code == 503
    assert response.json()["status"] == "unavailable" and "stt" in response.json()["message"]


def test_invalid_start_message_is_rejected(voice: tuple[TestClient, Any]) -> None:
    client, install = voice
    install()
    with client.websocket_connect(WS) as ws:
        ws.send_json({"type": "start", "speed": 3})
        err = ws.receive_json()
        assert err["type"] == "error" and err["code"] == "invalid_start" and not err["recoverable"]


def test_foreign_origin_is_refused(voice: tuple[TestClient, Any]) -> None:
    client, install = voice
    install()
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(WS, headers={"origin": "https://evil.example"}) as ws:
        ws.receive_json()


def test_unsupported_voice_is_rejected(voice: tuple[TestClient, Any]) -> None:
    client, install = voice
    install()
    with client.websocket_connect(WS) as ws:
        ws.send_json({"type": "start", "voice": "vivian"})
        err = ws.receive_json()
        assert err["code"] == "unsupported_voice" and "aiden" in err["message"]


def test_missing_engine_part_is_rejected(voice: tuple[TestClient, Any]) -> None:
    client, install = voice
    install(vad=False)
    with client.websocket_connect(WS) as ws:
        ws.send_json({"type": "start"})
        err = ws.receive_json()
        assert err["code"] == "engine_unavailable" and "vad" in err["message"]


def test_session_limit(voice: tuple[TestClient, Any]) -> None:
    client, install = voice
    install(conv_max_sessions=1)
    with client.websocket_connect(WS) as first:
        first.send_json({"type": "start"})
        assert first.receive_json()["type"] == "ready"
        with client.websocket_connect(WS) as second:
            err = second.receive_json()
            assert err["code"] == "too_many_sessions"
        first.send_json({"type": "stop"})
        Client(first).until("ended")


def test_stop_and_bad_messages_do_not_crash(voice: tuple[TestClient, Any]) -> None:
    client, install = voice
    install()
    with client.websocket_connect(WS) as ws:
        ws.send_json({"type": "start"})
        c = Client(ws)
        c.until("state", state="listening")
        ws.send_text("not json")
        assert c.until("error")["code"] == "invalid_json"
        ws.send_bytes(b"\x00" * 70_000)
        assert c.until("error")["code"] == "audio_too_large"
        ws.send_json({"type": "ping"})
        c.until("pong")
        ws.send_json({"type": "stop"})
        assert c.until("ended")["reason"] == "client_stopped"


def test_events_endpoint_needs_a_filter(voice: tuple[TestClient, Any]) -> None:
    client, install = voice
    install()
    assert client.get("/api/v1/realtime/events").status_code == 422


# --- full conversations (database) ------------------------------------------------------------


@pytest.mark.db
def test_full_turn_over_websocket(voice: tuple[TestClient, Any]) -> None:
    client, install = voice
    fakes = install()
    with client.websocket_connect(WS) as ws:
        ws.send_json({"type": "start", "voice": "ryan", "speed": 1.0})
        c = Client(ws)
        ready = c.until("ready")
        assert ready["tts_available"] and ready["sample_rate"] == 16000
        c.send_audio(silence(200) + speech(700) + silence(500))
        transcript = c.until("transcript")
        assert transcript["text"] == "Do you sell wireless headphones?" and transcript["final"]
        reply = c.until("ai_reply")
        assert reply["text"] == "Yes, we do. Which colour would you like?"
        audio = c.until("audio")
        clip = wave.open(io.BytesIO(base64.b64decode(audio["data"])))
        assert clip.getframerate() == 24000 and audio["format"] == "wav" and audio["text"] == "Yes, we do."
        c.until("state", state="listening", previous="ai_speaking")
        metrics = next(m for m in c.seen if m["type"] == "turn_metrics")
        assert metrics["stt_ms"] is not None and metrics["llm_ms"] is not None
        ws.send_json({"type": "stop"})
        c.until("ended")

    cid = uuid.UUID(reply["conversation_id"])
    with get_sessionmaker()() as session:
        conversation = session.get(Conversation, cid)
        assert conversation is not None and conversation.channel is ConversationChannel.VOICE
        roles = [m.role.value for m in session.scalars(select(ConversationMessage).where(ConversationMessage.conversation_id == cid))]
        assert roles == ["user", "assistant"]
    assert fakes.tts.calls[0][1].voice.id == "ryan"
    assert {"session_started", "customer_speech_ended", "stt_completed", "tts_completed", "session_ended"} <= set(
        e.event_type for e in fakes.events.events
    )


@pytest.mark.db
def test_memory_carries_across_voice_turns(voice: tuple[TestClient, Any]) -> None:
    client, install = voice
    fakes = install(llm=FakeProvider(["Nice to meet you, Sara. What is your budget?", "Great, I will look under fifty dollars."]))
    with client.websocket_connect(WS) as ws:
        ws.send_json({"type": "start"})
        c = Client(ws)
        fakes.stt.text = "Hi, my name is Sara."
        c.send_audio(speech(600) + silence(500))
        c.until("state", state="listening", previous="ai_speaking")
        fakes.stt.text = "About fifty dollars."
        c.send_audio(speech(600, seed=3) + silence(500))
        c.until("ai_reply", turn=2)
        c.until("state", state="listening", previous="ai_speaking")
    second_request = [m.content for m in fakes.llm.requests[1]]
    assert "Hi, my name is Sara." in second_request
    assert "Nice to meet you, Sara. What is your budget?" in second_request
    assert second_request[-1] == "About fifty dollars."


@pytest.mark.db
def test_resume_existing_conversation_and_unknown_one(voice: tuple[TestClient, Any]) -> None:
    client, install = voice
    fakes = install()
    with client.websocket_connect(WS) as ws:
        ws.send_json({"type": "start", "conversation_id": str(uuid.uuid4())})
        assert ws.receive_json()["code"] == "conversation_not_found"
    created = client.post("/api/v1/ai/chat", json={"message": "I run a small gym."}).json()
    cid = created["conversation_id"]
    with client.websocket_connect(WS) as ws:
        ws.send_json({"type": "start", "conversation_id": cid})
        c = Client(ws)
        assert c.until("ready")["conversation_id"] == cid
        c.send_audio(speech(600) + silence(500))
        assert c.until("ai_reply")["conversation_id"] == cid
    assert "I run a small gym." in [m.content for m in fakes.llm.requests[-1]]


@pytest.mark.db
def test_barge_in_keeps_only_what_was_heard(voice: tuple[TestClient, Any]) -> None:
    client, install = voice
    fakes = install(
        llm=FakeProvider(["We have two models. Both have noise cancelling. The pro lasts longer.", "The pro is ninety nine dollars."]),
        tts=FakeTTSProvider(seconds_per_chunk=2.0, delay_s=0.2),
    )
    with client.websocket_connect(WS) as ws:
        ws.send_json({"type": "start"})
        c = Client(ws)
        c.send_audio(speech(600) + silence(500))
        first = c.until("audio", ack=False)
        ws.send_json({"type": "playback", "event": "started", "seq": first["seq"]})
        fakes.stt.text = "How much is the pro?"
        c.send_audio(speech(500, seed=9))
        stop = c.until("stop_playback", ack=False)
        assert stop["reason"] == "barge_in"
        c.send_audio(silence(500))
        reply = c.until("ai_reply", turn=2)
        assert reply["text"] == "The pro is ninety nine dollars."
        c.until("state", state="listening", previous="ai_speaking")
        cid = uuid.UUID(reply["conversation_id"])
    with get_sessionmaker()() as session:
        msgs = list(
            session.scalars(
                select(ConversationMessage).where(ConversationMessage.conversation_id == cid).order_by(ConversationMessage.sequence)
            )
        )
    assert [m.content for m in msgs] == [
        "Do you sell wireless headphones?",
        "We have two models.",
        "How much is the pro?",
        "The pro is ninety nine dollars.",
    ]
    assert msgs[1].meta["interrupted"] is True
    assert msgs[1].meta["full_reply"].startswith("We have two models. Both have noise cancelling.")
    # The model saw the shortened reply as context for the next turn.
    assert "We have two models." in [m.content for m in fakes.llm.requests[1]]
    assert "ai_interrupted" in [e.event_type for e in fakes.events.events]


@pytest.mark.db
def test_withdrawn_exchange_is_removed_from_memory(voice: tuple[TestClient, Any]) -> None:
    client, install = voice
    install()
    store = app.state.ai.conversations.store
    created = client.post("/api/v1/ai/chat", json={"message": "First question."}).json()
    cid = uuid.UUID(created["conversation_id"])
    second = client.post("/api/v1/ai/chat", json={"message": "Second question.", "conversation_id": str(cid)}).json()
    import anyio

    anyio.run(store.discard_exchange, cid, uuid.UUID(second["user_message"]["id"]), uuid.UUID(second["reply"]["id"]))
    # Not the latest exchange: refused, so no gap appears in the sequence.
    anyio.run(store.discard_exchange, cid, uuid.UUID(created["user_message"]["id"]), uuid.UUID(second["reply"]["id"]))
    msgs = client.get(f"/api/v1/ai/conversations/{cid}/messages").json()["items"]
    assert [m["content"] for m in msgs][0] == "First question." and len(msgs) == 2


@pytest.mark.db
def test_database_event_log_round_trip(voice: tuple[TestClient, Any]) -> None:
    client, install = voice
    install()
    created = client.post("/api/v1/ai/chat", json={"message": "Hello."}).json()
    cid = uuid.UUID(created["conversation_id"])
    session_id = uuid.uuid4()
    sink = DatabaseEventSink(flush_interval_s=0.01)

    async def write() -> None:
        sink.record(EventRecord(session_id, "customer_speech_ended", cid, 1, "customer_speaking", 812.5, {"speech_ms": 700}))
        sink.record(EventRecord(session_id, "stt_completed", cid, 1, "processing", 240.0, {"chars": 20}))
        await sink.aclose()

    import anyio

    anyio.run(write)
    body = client.get("/api/v1/realtime/events", params={"session_id": str(session_id)}).json()
    assert [e["event_type"] for e in body["items"]] == ["customer_speech_ended", "stt_completed"]
    assert body["items"][0]["duration_ms"] == 812.5 and body["items"][0]["data"] == {"speech_ms": 700}
    by_conversation = client.get("/api/v1/realtime/events", params={"conversation_id": str(cid)}).json()
    assert len(by_conversation["items"]) == 2
    # Deleting the conversation deletes its events.
    client.delete(f"/api/v1/ai/conversations/{cid}")
    with get_sessionmaker()() as session:
        assert session.scalars(select(ConversationEvent).where(ConversationEvent.session_id == session_id)).all() == []


@pytest.mark.db
def test_voice_turn_answers_from_the_product_catalogue(voice: tuple[TestClient, Any]) -> None:
    """Phase 6 through the Phase 5 engine: speech → STT → catalogue facts → AI → guardrails → TTS."""
    from app.knowledge.runtime import build_knowledge_runtime
    from tests.knowledge_fakes import HashEmbedder
    from tests.test_knowledge_api import PREFIX, cleanup

    client, install = voice
    started = datetime.now(UTC)
    settings = get_settings().model_copy(update={"knowledge_min_score": 0.2})
    knowledge = build_knowledge_runtime(settings, embedder=HashEmbedder())
    saved = app.state.knowledge
    app.state.knowledge = knowledge
    try:
        r = client.post("/api/v1/products", json={"name": f"{PREFIX} AeroRun Earbuds", "price": "79.99", "stock_status": "in_stock"})
        assert r.status_code == 201
        fakes = install(
            stt=FakeSTTProvider(f"How much are the {PREFIX} AeroRun earbuds?"),
            llm=FakeProvider(["They're $79.99.", "They're just $40 for you."]),
            knowledge=knowledge.retriever,
        )
        with client.websocket_connect(WS) as ws:
            ws.send_json({"type": "start"})
            c = Client(ws)
            c.send_audio(speech(700) + silence(500))
            assert c.until("ai_reply")["text"] == "They're $79.99."
            c.until("state", state="listening", previous="ai_speaking")
            fakes.stt.text = "Can you do it cheaper?"
            c.send_audio(speech(700, seed=5) + silence(500))
            second = c.until("ai_reply", turn=2)
            assert "$40" not in second["text"]  # invented price blocked before it is spoken
            c.until("state", state="listening", previous="ai_speaking")
        system = "\n\n".join(m.content for m in fakes.llm.requests[0] if m.role == "system")
        assert f"PRODUCT: {PREFIX} AeroRun Earbuds" in system and "Price: $79.99" in system
        assert "Price: $79.99" in "\n\n".join(m.content for m in fakes.llm.requests[1] if m.role == "system")  # follow-up keeps the product
        spoken = " ".join(call[0] for call in fakes.tts.calls)
        assert "$40" not in spoken
    finally:
        app.state.knowledge = saved
        cleanup(started)
