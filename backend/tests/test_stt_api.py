"""/api/v1/stt endpoints with a fake STT model.

These prove request handling, validation and wiring, not transcription
accuracy (see test_stt_integration.py for the real model).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.ai.runtime import build_runtime
from app.core.config import get_settings
from app.main import app
from app.stt.audio import temp_root
from app.stt.providers.base import Segment, STTTranscriptionError
from app.stt.runtime import build_stt_runtime
from tests.fakes import FAKE_MODEL, FakeProvider
from tests.stt_fakes import FAKE_STT_MODEL, FakeSTTProvider, make_wav

InstallSTT = Callable[..., FakeSTTProvider]
URL = "/api/v1/stt/transcribe"


@pytest.fixture
def stt_client() -> Iterator[tuple[TestClient, InstallSTT]]:
    with TestClient(app) as client:
        real_stt, real_ai = app.state.stt, app.state.ai
        before = set(temp_root().iterdir())

        def install(provider: FakeSTTProvider | None = None, **overrides: object) -> FakeSTTProvider:
            provider = provider or FakeSTTProvider()
            settings = get_settings().model_copy(update=overrides)
            app.state.stt = build_stt_runtime(settings, provider=provider)
            return provider

        install()
        try:
            yield client, install
        finally:
            app.state.stt, app.state.ai = real_stt, real_ai
        assert set(temp_root().iterdir()) == before, "temporary upload files were left behind"


def _wav(name: str = "clip.wav", seconds: float = 1.0) -> dict[str, tuple[str, bytes, str]]:
    return {"file": (name, make_wav(seconds), "audio/wav")}


# --- transcription only -----------------------------------------------------------


def test_transcribe_returns_text_timing_and_model(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, install = stt_client
    fake = install()

    r = client.post(URL, files=_wav())

    assert r.status_code == 200, r.text
    body = r.json()
    t = body["transcription"]
    assert t["text"] == "Hello, I would like to know about your headphones."
    assert t["language"] == "en" and t["model"] == FAKE_STT_MODEL and t["device"] == "cpu"
    assert t["audio_duration_s"] == 1.0 and t["processing_ms"] >= 0 and t["total_ms"] >= t["processing_ms"]
    assert t["detected_format"] == "wav" and t["no_speech"] is False
    assert t["segments"][0] == {
        "start": 0.0, "end": 1.0, "text": "Hello, I would like to know about your headphones.",
        "avg_logprob": -0.2, "no_speech_prob": 0.01, "low_confidence": False,
    }
    assert body["ai_requested"] is False and body["ai_response"] is None
    path, options, existed = fake.calls[0]
    assert existed and not path.exists()  # available during transcription, deleted after
    assert options.language == "en" and options.beam_size == 5 and options.vad_filter is True


def test_language_auto_and_explicit(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, install = stt_client
    fake = install()
    client.post(URL, files=_wav(), data={"language": "auto"})
    client.post(URL, files=_wav(), data={"language": "EN"})
    assert [c[1].language for c in fake.calls] == [None, "en"]


def test_invalid_language_rejected(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, _ = stt_client
    r = client.post(URL, files=_wav(), data={"language": "en; rm -rf"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_language"


def test_low_confidence_segments_are_flagged_not_rewritten(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, install = stt_client
    install(FakeSTTProvider(segments=(
        Segment(0, 1, "I want the", -0.3, 0.02, False),
        Segment(1, 2, "blue one", -1.4, 0.3, True),
    )))
    t = client.post(URL, files=_wav()).json()["transcription"]
    assert t["text"] == "I want the blue one"
    assert t["has_low_confidence"] is True and [s["low_confidence"] for s in t["segments"]] == [False, True]


# --- validation -------------------------------------------------------------------


def test_missing_file(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, _ = stt_client
    r = client.post(URL, data={"language": "en"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"


def test_json_body_rejected(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, _ = stt_client
    r = client.post(URL, json={"file": "abc"})
    assert r.status_code == 422


def test_unsupported_extension(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, install = stt_client
    fake = install()
    r = client.post(URL, files={"file": ("setup.exe", b"MZ\x90\x00" * 100, "application/octet-stream")})
    assert r.status_code == 415 and r.json()["error"]["code"] == "unsupported_audio_format"
    assert fake.calls == []


def test_non_audio_content_with_audio_extension(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, install = stt_client
    fake = install()
    r = client.post(URL, files={"file": ("song.mp3", b"<html>not audio</html>" * 10, "audio/mpeg")})
    assert r.status_code == 415
    assert fake.calls == []


def test_empty_file(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, _ = stt_client
    r = client.post(URL, files={"file": ("empty.wav", b"", "audio/wav")})
    assert r.status_code == 422 and r.json()["error"]["code"] == "empty_audio"


def test_corrupted_audio(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, install = stt_client
    fake = install()
    r = client.post(URL, files={"file": ("bad.wav", b"RIFF\x00\x00\x00\x00WAVE" + b"\xde\xad" * 200, "audio/wav")})
    assert r.status_code == 422 and r.json()["error"]["code"] in ("invalid_audio", "empty_audio")
    assert fake.calls == []


def test_file_over_size_limit(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, install = stt_client
    fake = install(stt_max_file_mb=0.01)  # ~10 KB
    r = client.post(URL, files=_wav(seconds=1.0))  # ~32 KB
    assert r.status_code == 413 and r.json()["error"]["code"] == "audio_too_large"
    assert fake.calls == []


def test_declared_body_over_limit_is_refused_before_reading(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, _ = stt_client
    huge = str(500 * 1024 * 1024)
    r = client.post(URL, content=b"x", headers={"content-type": "multipart/form-data; boundary=x", "content-length": huge})
    assert r.status_code == 413 and r.json()["error"]["code"] == "audio_too_large"


def test_audio_over_duration_limit(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, install = stt_client
    fake = install(stt_max_duration_seconds=1.0)
    r = client.post(URL, files=_wav(seconds=2.0))
    assert r.status_code == 422 and r.json()["error"]["code"] == "audio_too_long"
    assert fake.calls == []


# --- provider errors ----------------------------------------------------------------


def test_model_not_available(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, install = stt_client
    install(FakeSTTProvider(available=False))
    r = client.post(URL, files=_wav())
    assert r.status_code == 503 and r.json()["error"]["code"] == "stt_model_not_available"
    assert "request_id" in r.json()["error"]


def test_provider_failure(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, install = stt_client
    install(FakeSTTProvider(error=STTTranscriptionError("Transcription failed (RuntimeError).")))
    r = client.post(URL, files=_wav())
    assert r.status_code == 500 and r.json()["error"]["code"] == "stt_transcription_failed"


# --- health & models ---------------------------------------------------------------


def test_health_ready(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, install = stt_client
    install()
    r = client.get("/api/v1/stt/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and body["ready"] is True and body["model_available"] is True
    assert body["provider"] == "fake_stt" and body["model"] == FAKE_STT_MODEL
    assert body["language"] == get_settings().stt_language and body["max_file_mb"] > 0


def test_health_model_missing(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, install = stt_client
    install(FakeSTTProvider(available=False))
    r = client.get("/api/v1/stt/health")
    assert r.status_code == 503
    body = r.json()
    assert body["ready"] is False and body["model_available"] is False and body["model_loaded"] is False
    assert "not downloaded" in body["message"]


def test_models_lists_choices_and_formats(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, _ = stt_client
    body = client.get("/api/v1/stt/models").json()
    assert body["configured_model"] == FAKE_STT_MODEL and body["configured_model_available"] is True
    assert "small" in body["supported_models"]
    assert {f["id"] for f in body["supported_formats"]} == {"wav", "mp3", "m4a", "flac", "ogg", "webm"}
    assert body["download_command"].startswith("python -m app.stt.download")


# --- STT -> AI brain ----------------------------------------------------------------


@pytest.fixture
def with_ai(stt_client: tuple[TestClient, InstallSTT]) -> Iterator[FakeProvider]:
    from app.database.session import get_sessionmaker
    from app.models import Conversation

    started = datetime.now(UTC)
    llm = FakeProvider(["Great choice. Which colour would you like?"])
    app.state.ai = build_runtime(get_settings().model_copy(update={"ollama_model": FAKE_MODEL}), provider=llm)
    yield llm
    with get_sessionmaker()() as session:
        session.execute(delete(Conversation).where(Conversation.created_at >= started))
        session.commit()


@pytest.mark.db
def test_ai_reply_uses_phase2_conversation(stt_client: tuple[TestClient, InstallSTT], with_ai: FakeProvider) -> None:
    client, install = stt_client
    install()

    r = client.post(URL, files=_wav(), data={"ai_reply": "true", "channel": "playground"})

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ai_requested"] is True and body["ai_error"] is None
    ai = body["ai_response"]
    assert ai["reply"]["content"] == "Great choice. Which colour would you like?"
    assert ai["user_message"]["content"] == body["transcription"]["text"]
    # The transcript went through the normal Phase 2 prompt path.
    assert with_ai.requests[0][-1].content == body["transcription"]["text"]

    cid = ai["conversation_id"]
    conv = client.get(f"/api/v1/ai/conversations/{cid}").json()
    assert conv["channel"] == "playground" and conv["message_count"] == 2


@pytest.mark.db
def test_ai_reply_continues_existing_conversation(
    stt_client: tuple[TestClient, InstallSTT], with_ai: FakeProvider
) -> None:
    client, install = stt_client
    install()
    cid = client.post("/api/v1/ai/chat", json={"message": "Hi, I need headphones"}).json()["conversation_id"]

    r = client.post(URL, files=_wav(), data={"ai_reply": "true", "conversation_id": cid})

    assert r.status_code == 200, r.text
    assert r.json()["ai_response"]["conversation_id"] == cid
    msgs = client.get(f"/api/v1/ai/conversations/{cid}/messages").json()["items"]
    assert [m["sequence"] for m in msgs] == [1, 2, 3, 4]
    assert len(with_ai.requests[-1]) > 2  # earlier turns were included as memory


@pytest.mark.db
def test_unknown_conversation_fails_before_transcribing(
    stt_client: tuple[TestClient, InstallSTT], with_ai: FakeProvider
) -> None:
    client, install = stt_client
    fake = install()
    r = client.post(
        URL, files=_wav(), data={"ai_reply": "true", "conversation_id": "00000000-0000-0000-0000-000000000000"}
    )
    assert r.status_code == 404 and r.json()["error"]["code"] == "conversation_not_found"
    assert fake.calls == []


def test_invalid_conversation_id(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, _ = stt_client
    r = client.post(URL, files=_wav(), data={"ai_reply": "true", "conversation_id": "abc"})
    assert r.status_code == 422


def test_invalid_flags(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, _ = stt_client
    assert client.post(URL, files=_wav(), data={"ai_reply": "maybe"}).status_code == 422
    assert client.post(URL, files=_wav(), data={"mode": "shout"}).status_code == 422


def test_no_speech_skips_ai(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, install = stt_client
    install(FakeSTTProvider(text=""))
    llm = FakeProvider()
    app.state.ai = build_runtime(get_settings().model_copy(update={"ollama_model": FAKE_MODEL}), provider=llm)

    body = client.post(URL, files=_wav(), data={"ai_reply": "true"}).json()

    assert body["transcription"]["no_speech"] is True and body["transcription"]["text"] == ""
    assert body["ai_response"] is None and body["ai_skipped_reason"] == "no_speech"
    assert llm.requests == []


def test_ai_failure_still_returns_transcription(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, install = stt_client
    install()
    app.state.ai = build_runtime(
        get_settings().model_copy(update={"ollama_model": FAKE_MODEL}), provider=FakeProvider(reachable=False)
    )

    r = client.post(URL, files=_wav(), data={"ai_reply": "true"})

    assert r.status_code == 200
    body = r.json()
    assert body["transcription"]["text"]
    assert body["ai_response"] is None and body["ai_error"]["code"] == "llm_unavailable"


def test_existing_chat_endpoint_unaffected(stt_client: tuple[TestClient, InstallSTT]) -> None:
    client, _ = stt_client
    r = client.post("/api/v1/ai/chat", json={})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    assert client.get("/api/v1/health").status_code in (200, 503)
