"""/api/v1/tts endpoints with a fake TTS model.

These prove request handling, validation and wiring — not voice quality.
"""

from __future__ import annotations

import base64
import io
import tempfile
import wave
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.ai.runtime import build_runtime
from app.core.config import get_settings
from app.main import app
from app.tts.providers.base import CancellationToken, TTSCancelledError, VoiceControls
from app.tts.runtime import build_tts_runtime
from app.tts.service import SynthesisRequest
from tests.fakes import FAKE_MODEL, FakeProvider
from tests.tts_fakes import FAKE_TTS_MODEL, BrokenAudioProvider, FakeTTSProvider

Install = Callable[..., FakeTTSProvider]
URL = "/api/v1/tts/synthesize"


def _temp_snapshot() -> set[Path]:
    return set(Path(tempfile.gettempdir()).iterdir())


@pytest.fixture
def tts_client() -> Iterator[tuple[TestClient, Install]]:
    with TestClient(app) as client:
        real_tts, real_ai = app.state.tts, app.state.ai
        before = _temp_snapshot()

        def install(provider: FakeTTSProvider | None = None, **overrides: object) -> FakeTTSProvider:
            provider = provider or FakeTTSProvider()
            app.state.tts = build_tts_runtime(get_settings().model_copy(update=overrides), provider=provider)
            return provider

        install()
        try:
            yield client, install
        finally:
            app.state.tts, app.state.ai = real_tts, real_ai
        assert _temp_snapshot() <= before, "TTS left temporary files behind"


def _wav(body: dict) -> wave.Wave_read:
    return wave.open(io.BytesIO(base64.b64decode(body["audio"]["audio_base64"])))


# --- synthesis ----------------------------------------------------------------------


def test_synthesize_returns_wav_and_metadata(tts_client: tuple[TestClient, Install]) -> None:
    client, install = tts_client
    fake = install()

    r = client.post(URL, json={"text": "Hello there. How can I help you today?"})

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["audio"]["format"] == "wav" and body["audio"]["mime_type"] == "audio/wav"
    w = _wav(body)
    assert w.getframerate() == 24_000 and w.getnchannels() == 1
    assert body["audio"]["duration_s"] == pytest.approx(w.getnframes() / 24_000, abs=0.01)
    assert body["audio"]["size_bytes"] == len(base64.b64decode(body["audio"]["audio_base64"]))
    assert body["voice"]["id"] == get_settings().tts_default_voice
    assert body["provider"] == "fake_tts" and body["model"] == FAKE_TTS_MODEL and body["device"] == "cpu"
    assert body["timing"]["processing_ms"] >= 0 and body["timing"]["real_time_factor"] is not None
    assert body["chunks"] == 1 and fake.calls[0][0] == "Hello there. How can I help you today?"


def test_markdown_is_cleaned_before_speaking(tts_client: tuple[TestClient, Install]) -> None:
    client, install = tts_client
    fake = install()
    body = client.post(URL, json={"text": "**Great** choice! See https://example.com for details."}).json()
    assert "*" not in fake.calls[0][0] and "https://" not in fake.calls[0][0]
    assert body["text"] == fake.calls[0][0]


def test_raw_audio_response(tts_client: tuple[TestClient, Install]) -> None:
    client, _ = tts_client
    r = client.post(URL, json={"text": "Hi.", "format": "mp3", "response": "audio"})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg"
    assert float(r.headers["x-audio-duration"]) > 0 and r.headers["x-tts-voice"] == get_settings().tts_default_voice
    assert len(r.content) > 500


def test_pcm_at_telephony_rate(tts_client: tuple[TestClient, Install]) -> None:
    client, _ = tts_client
    body = client.post(URL, json={"text": "Hi.", "format": "pcm", "sample_rate": 8000}).json()
    audio = body["audio"]
    assert audio["mime_type"] == "audio/L16" and audio["sample_rate"] == 8000
    assert audio["size_bytes"] == pytest.approx(audio["duration_s"] * 8000 * 2, abs=4)


def test_speed_shortens_audio(tts_client: tuple[TestClient, Install]) -> None:
    client, _ = tts_client
    normal = client.post(URL, json={"text": "Hello.", "speed": 1.0}).json()["audio"]["duration_s"]
    fast = client.post(URL, json={"text": "Hello.", "speed": 1.25}).json()["audio"]["duration_s"]
    assert fast == pytest.approx(normal / 1.25, rel=0.08)


def test_long_text_is_chunked_with_pauses(tts_client: tuple[TestClient, Install]) -> None:
    client, install = tts_client
    fake = install(tts_chunk_max_chars=50, tts_sentence_pause_ms=200)
    text = "This is the first sentence of the reply. This is the second sentence of the reply."
    body = client.post(URL, json={"text": text}).json()
    assert body["chunks"] == 2 and [c[0] for c in fake.calls] == [
        "This is the first sentence of the reply.",
        "This is the second sentence of the reply.",
    ]
    assert body["timing"]["first_chunk_ms"] is not None


# --- validation ---------------------------------------------------------------------


@pytest.mark.parametrize("text", ["", "   ", "***", "```code```"])
def test_empty_text(tts_client: tuple[TestClient, Install], text: str) -> None:
    client, install = tts_client
    fake = install()
    r = client.post(URL, json={"text": text})
    assert r.status_code == 422
    assert fake.calls == []


def test_text_over_limit(tts_client: tuple[TestClient, Install]) -> None:
    client, install = tts_client
    install(tts_max_text_chars=20)
    r = client.post(URL, json={"text": "This sentence is clearly longer than twenty characters."})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_text"


@pytest.mark.parametrize("voice", ["vivian", "british-female", "nobody"])
def test_unsupported_voice(tts_client: tuple[TestClient, Install], voice: str) -> None:
    client, install = tts_client
    fake = install()
    r = client.post(URL, json={"text": "Hello.", "voice": voice})
    assert r.status_code == 422 and r.json()["error"]["code"] == "unsupported_voice"
    assert r.json()["error"]["details"]["available"] == ["aiden", "ryan"]
    assert fake.calls == []


def test_unsupported_language(tts_client: tuple[TestClient, Install]) -> None:
    client, _ = tts_client
    r = client.post(URL, json={"text": "Hola.", "voice": "aiden", "language": "es"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "unsupported_voice"


@pytest.mark.parametrize(
    "payload",
    [
        {"speed": 2.0},
        {"speed": 0.5},
        {"format": "ogg"},
        {"sample_rate": 12345},
        {"pitch": 3},  # not a supported control
    ],
)
def test_invalid_audio_settings(tts_client: tuple[TestClient, Install], payload: dict) -> None:
    client, install = tts_client
    fake = install()
    r = client.post(URL, json={"text": "Hello.", **payload})
    assert r.status_code == 422, r.text
    assert fake.calls == []


def test_speed_rejected_when_provider_cannot_change_it(tts_client: tuple[TestClient, Install]) -> None:
    client, install = tts_client
    install(FakeTTSProvider(controls=VoiceControls(speed=False)))
    r = client.post(URL, json={"text": "Hello.", "speed": 1.1})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_audio_settings"


# --- provider failures ------------------------------------------------------------------


def test_model_not_available(tts_client: tuple[TestClient, Install]) -> None:
    client, install = tts_client
    install(FakeTTSProvider(available=False))
    r = client.post(URL, json={"text": "Hello."})
    assert r.status_code == 503 and r.json()["error"]["code"] == "tts_model_not_available"


def test_provider_exception_is_wrapped(tts_client: tuple[TestClient, Install]) -> None:
    client, install = tts_client
    install(FakeTTSProvider(error=RuntimeError("CUDA out of memory at 0x7f")))
    r = client.post(URL, json={"text": "Hello."})
    assert r.status_code == 500 and r.json()["error"]["code"] == "tts_synthesis_failed"
    assert "0x7f" not in r.json()["error"]["message"]


def test_invalid_model_output_is_an_error(tts_client: tuple[TestClient, Install]) -> None:
    client, install = tts_client
    install(BrokenAudioProvider())
    r = client.post(URL, json={"text": "Hello."})
    assert r.status_code == 500 and r.json()["error"]["code"] == "tts_synthesis_failed"


def test_timeout(tts_client: tuple[TestClient, Install]) -> None:
    client, install = tts_client
    install(FakeTTSProvider(delay_s=0.6), tts_timeout_seconds=0.2)
    r = client.post(URL, json={"text": "Hello."})
    assert r.status_code == 504 and r.json()["error"]["code"] == "tts_timeout"


@pytest.mark.anyio
async def test_cancellation_stops_between_chunks() -> None:
    fake = FakeTTSProvider()
    rt = build_tts_runtime(get_settings().model_copy(update={"tts_chunk_max_chars": 30}), provider=fake)
    token = CancellationToken()
    token.cancel("caller interrupted")
    with pytest.raises(TTSCancelledError, match="caller interrupted"):
        await rt.service.synthesize(SynthesisRequest(text="One sentence here. Another one here."), cancel=token)
    assert fake.calls == []


def test_stream_is_refused_honestly(tts_client: tuple[TestClient, Install]) -> None:
    client, _ = tts_client
    r = client.post("/api/v1/tts/stream", json={"text": "Hello."})
    assert r.status_code == 501 and r.json()["error"]["code"] == "tts_streaming_not_supported"


# --- health & voices -------------------------------------------------------------------


def test_health(tts_client: tuple[TestClient, Install]) -> None:
    client, install = tts_client
    install()
    body = client.get("/api/v1/tts/health").json()
    assert body["ready"] is True and body["status"] == "ok" and body["voices"] == 2 and body["streaming"] is False
    install(FakeTTSProvider(available=False))
    r = client.get("/api/v1/tts/health")
    assert r.status_code == 503 and r.json()["ready"] is False and "not downloaded" in r.json()["message"]


def test_voices_lists_real_profiles_and_gaps(tts_client: tuple[TestClient, Install]) -> None:
    client, _ = tts_client
    body = client.get("/api/v1/tts/voices").json()
    assert [v["id"] for v in body["voices"]] == ["aiden", "ryan"]
    assert body["controls"] == {
        "speed": True, "speed_range": [0.8, 1.25], "pitch": False, "expressiveness": False, "streaming": False,
    }
    assert body["unavailable_profiles"] == ["american female", "british male", "british female"]
    assert body["formats"] == ["wav", "mp3", "pcm"]


# --- AI brain → TTS ---------------------------------------------------------------------


@pytest.fixture
def with_ai(tts_client: tuple[TestClient, Install]) -> Iterator[FakeProvider]:
    from app.database.session import get_sessionmaker
    from app.models import Conversation

    started = datetime.now(UTC)
    llm = FakeProvider(["Sure. Which colour would you like?"])
    app.state.ai = build_runtime(get_settings().model_copy(update={"ollama_model": FAKE_MODEL}), provider=llm)
    yield llm
    with get_sessionmaker()() as session:
        session.execute(delete(Conversation).where(Conversation.created_at >= started))
        session.commit()


@pytest.mark.db
def test_chat_reply_is_spoken_and_stored(tts_client: tuple[TestClient, Install], with_ai: FakeProvider) -> None:
    client, install = tts_client
    fake = install()

    r = client.post("/api/v1/tts/chat", json={"message": "I want headphones", "voice": "ryan"})

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["chat"]["reply"]["content"] == "Sure. Which colour would you like?"
    assert body["speech"]["voice"]["id"] == "ryan" and body["speech"]["text"] == "Sure. Which colour would you like?"
    assert fake.calls[0][0] == body["chat"]["reply"]["content"]
    cid = body["chat"]["conversation_id"]
    r2 = client.post("/api/v1/tts/chat", json={"message": "Black please", "conversation_id": cid})
    assert r2.json()["chat"]["conversation_id"] == cid and r2.json()["chat"]["reply"]["sequence"] == 4
    assert len(with_ai.requests[-1]) > 2  # memory was used


@pytest.mark.db
def test_chat_returns_text_when_tts_fails(tts_client: tuple[TestClient, Install], with_ai: FakeProvider) -> None:
    client, install = tts_client
    install(FakeTTSProvider(error=RuntimeError("boom")))
    body = client.post("/api/v1/tts/chat", json={"message": "Hello"}).json()
    assert body["chat"]["reply"]["content"] and body["speech"] is None
    assert body["tts_error"]["code"] == "tts_synthesis_failed"


def test_chat_rejects_unknown_voice_before_calling_ai(tts_client: tuple[TestClient, Install]) -> None:
    client, _ = tts_client
    llm = FakeProvider()
    app.state.ai = build_runtime(get_settings().model_copy(update={"ollama_model": FAKE_MODEL}), provider=llm)
    r = client.post("/api/v1/tts/chat", json={"message": "Hello", "voice": "vivian"})
    assert r.status_code == 422 and llm.requests == []


def test_existing_endpoints_unaffected(tts_client: tuple[TestClient, Install]) -> None:
    client, _ = tts_client
    assert client.post("/api/v1/ai/chat", json={}).status_code == 422
    assert client.post("/api/v1/stt/transcribe", data={}).status_code == 422
    assert client.get("/api/v1/stt/models").status_code == 200
