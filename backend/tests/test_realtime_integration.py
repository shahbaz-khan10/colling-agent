"""The voice engine with every real part: Silero VAD, faster-whisper, Ollama,
Qwen3-TTS and PostgreSQL. The customer's voice is made with the Windows speech
synthesizer. Slow (about a minute on CPU); skipped when a part is missing.

Run with `pytest -m "stt and tts and ollama" -s` to see the measured timings.
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from app.ai.runtime import build_runtime
from app.core.config import get_settings
from app.database.session import get_sessionmaker
from app.models import Conversation
from app.realtime.adapters import ConversationBrain, STTTranscriber, TTSSpeaker
from app.realtime.engine import EngineConfig, VoiceSession
from app.realtime.events import MemoryEventSink
from app.realtime.vad import SileroModel
from app.stt.audio import decode_pcm16k
from app.stt.runtime import build_stt_runtime
from app.tts.runtime import build_tts_runtime

pytestmark = [pytest.mark.stt, pytest.mark.tts, pytest.mark.ollama, pytest.mark.db, pytest.mark.anyio]


def _say(path: Path, *parts: str | int) -> np.ndarray:
    """Text parts with pauses (ints, in ms) between them, as 16 kHz float32."""
    if sys.platform != "win32" or shutil.which("powershell") is None:
        pytest.skip("no speech synthesizer available to create customer audio")
    steps = []
    for p in parts:
        if isinstance(p, int):
            steps.append(f"$p.AppendBreak([TimeSpan]::FromMilliseconds({p}));")
        else:
            steps.append(f"$p.AppendText('{p}');")
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        f"$s.SetOutputToWaveFile('{path}');"
        "$p=New-Object System.Speech.Synthesis.PromptBuilder;" + "".join(steps) + "$s.Speak($p);$s.Dispose()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True, timeout=60)
    return decode_pcm16k(path, max_duration_s=60)


def _pcm(x: np.ndarray) -> bytes:
    return (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()


def _quiet(ms: int) -> bytes:
    return bytes(32 * ms)


@pytest.fixture(scope="module")
def models() -> dict[str, Any]:
    """Loaded once for the module (the TTS model takes ~10 s to load)."""
    settings = get_settings()
    stt = build_stt_runtime(settings)
    if stt.provider.resolve_model_path() is None:  # type: ignore[attr-defined]
        pytest.skip("speech model is not downloaded")
    return {"stt": stt, "tts": build_tts_runtime(settings), "vad": SileroModel()}


@pytest.fixture
async def parts(models: dict[str, Any]) -> Any:
    status = await models["tts"].service.status()
    if not status.ready:
        pytest.skip(f"TTS not ready: {status.message}")
    # Load the voice model first, so the timings below are per-turn, not model loading.
    await models["tts"].service.provider.ensure_ready()
    await models["stt"].service.provider.ensure_ready()
    ai = build_runtime(get_settings())
    try:
        await ai.llm.ensure_ready()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Ollama not ready: {exc}")
    yield {**models, "ai": ai}
    await ai.aclose()


async def _drive(session: VoiceSession, pcm: bytes, sink: list[dict[str, Any]], *, realtime: bool = False) -> None:
    step = 32 * 64  # 64 ms per message, like the browser
    for i in range(0, len(pcm), step):
        session.feed_audio(pcm[i : i + step])
        _collect(session, sink)
        await asyncio.sleep(0.064 if realtime else 0)


def _collect(session: VoiceSession, sink: list[dict[str, Any]]) -> None:
    while not session.outbox.empty():
        msg = session.outbox.get_nowait()
        sink.append(msg)
        if msg["type"] == "audio":  # "play" instantly
            session.handle_client_event({"type": "playback", "event": "started", "seq": msg["seq"]})
            session.handle_client_event({"type": "playback", "event": "ended", "seq": msg["seq"]})


async def _wait(session: VoiceSession, sink: list[dict[str, Any]], kind: str, timeout: float = 180, **match: Any) -> dict[str, Any]:
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        _collect(session, sink)
        for msg in sink:
            if msg["type"] == kind and all(msg.get(k) == v for k, v in match.items()):
                return msg
        await asyncio.sleep(0.02)
    raise AssertionError(f"no {kind} {match}; got {[m['type'] for m in sink]}")


async def _wait_new(session: VoiceSession, sink: list[dict[str, Any]], start: int, kind: str, timeout: float = 240, **match: Any) -> dict[str, Any]:
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        _collect(session, sink)
        for msg in sink[start:]:
            if msg["type"] == kind and all(msg.get(k) == v for k, v in match.items()):
                return msg
        await asyncio.sleep(0.02)
    raise AssertionError(f"no new {kind} {match}; got {[m['type'] for m in sink[start:]]}")


async def test_real_voice_conversation(parts: dict[str, Any], tmp_path: Path) -> None:
    first = _say(tmp_path / "a.wav", "Hi, I am looking for wireless headphones", 600, "for running.")
    second = _say(tmp_path / "b.wav", "My budget is about fifty dollars. What would you recommend?")
    sink: list[dict[str, Any]] = []
    events = MemoryEventSink()
    session = VoiceSession(
        config=EngineConfig.from_settings(get_settings()),
        detector=parts["vad"].stream(),
        transcriber=STTTranscriber(parts["stt"].service),
        brain=ConversationBrain(parts["ai"].conversations),
        speaker=TTSSpeaker(parts["tts"].service, voice="aiden", speed=None, available=True),
        events=events,
    )
    await session.start()
    try:
        await _drive(session, _quiet(500) + _pcm(first) + _quiet(1500), sink)
        t1 = await _wait(session, sink, "transcript", final=True)
        # The 600 ms pause did not split the sentence.
        assert "running" in t1["text"].lower() and "headphones" in t1["text"].lower()
        assert len([m for m in sink if m["type"] == "speech_started"]) == 1
        await _wait(session, sink, "ai_reply", turn=1)
        m1 = await _wait(session, sink, "turn_metrics", turn=1)
        await _wait(session, sink, "state", state="listening", previous="ai_speaking")

        before = len(sink)
        await _drive(session, _pcm(second) + _quiet(1500), sink)
        # The synthesizer pauses long after "dollars." (> end-of-speech silence), so
        # the engine may start answering, then withdraw that turn when the customer
        # goes on, and answer both sentences together: wait for the spoken answer.
        m2 = await _wait_new(session, sink, before, "turn_metrics")
        await _wait_new(session, sink, before, "state", state="listening", previous="ai_speaking")
        t2 = [m for m in sink[before:] if m["type"] == "transcript" and m["final"]][-1]
        assert "fifty" in t2["text"].lower() or "50" in t2["text"]
        assert "recommend" in t2["text"].lower()
        print("turn 2 heard as one message:", t2["text"], "| withdrawn turns:", sum(e.event_type == "turn_withdrawn" for e in events.events))

        print("\nturn 1:", t1["text"], "->", next(m["text"] for m in sink if m["type"] == "ai_reply"))
        for m in (m1, m2):
            print(
                f"turn {m['turn']}: stt {m['stt_ms']} ms, llm {m['llm_ms']} ms, first tts {m['tts_first_ms']} ms, "
                f"end-of-speech detected -> first audio {m['response_ms']} ms, from last word {m['from_last_word_ms']} ms"
            )
        for m in sink:
            if m["type"] == "audio":
                print(f"  audio turn {m['turn']}: {m['duration_s']:.2f} s of speech generated in {m['tts_ms']:.0f} ms: {m['text']}")
        cid = session.conversation_id
        assert cid is not None
        history = await parts["ai"].conversations.store.messages(cid)
        assert len(history) == 4  # both turns are in memory
    finally:
        await session.close("test_done")
        if session.conversation_id:
            with get_sessionmaker()() as db:
                conv = db.get(Conversation, session.conversation_id)
                if conv:
                    db.delete(conv)
                    db.commit()


async def test_real_barge_in_stops_speech_quickly(parts: dict[str, Any], tmp_path: Path) -> None:
    question = _say(tmp_path / "q.wav", "Can you tell me about all of your headphone models in detail please?")
    interrupt = _say(tmp_path / "i.wav", "Sorry, just the cheapest one.")
    sink: list[dict[str, Any]] = []
    session = VoiceSession(
        config=EngineConfig.from_settings(get_settings()),
        detector=parts["vad"].stream(),
        transcriber=STTTranscriber(parts["stt"].service),
        brain=ConversationBrain(parts["ai"].conversations),
        speaker=TTSSpeaker(parts["tts"].service, voice="aiden", speed=None, available=True),
        events=MemoryEventSink(),
    )
    # Do not confirm playback, so the AI is still "speaking" when the customer cuts in.
    await session.start()
    try:
        step = 32 * 64
        pcm = _quiet(300) + _pcm(question) + _quiet(1500)
        for i in range(0, len(pcm), step):
            session.feed_audio(pcm[i : i + step])
        while not any(m["type"] == "audio" for m in sink):
            while not session.outbox.empty():
                sink.append(session.outbox.get_nowait())
            await asyncio.sleep(0.05)
        t0 = time.perf_counter()
        cut = _pcm(interrupt)
        stop_at = None
        for i in range(0, len(cut), step):  # real-time pace, like a live microphone
            session.feed_audio(cut[i : i + step])
            while not session.outbox.empty():
                msg = session.outbox.get_nowait()
                sink.append(msg)
                if msg["type"] == "stop_playback" and stop_at is None:
                    stop_at = (time.perf_counter() - t0) * 1000
            if stop_at is not None:
                break
            await asyncio.sleep(0.064)
        assert stop_at is not None, "the AI did not stop"
        print(f"\nbarge-in: playback stop sent {stop_at:.0f} ms after the customer started talking")
        assert stop_at < 1500
        audio_after = len([m for m in sink if m["type"] == "audio"])
        await asyncio.sleep(1.0)
        while not session.outbox.empty():
            sink.append(session.outbox.get_nowait())
        assert len([m for m in sink if m["type"] == "audio" and m["turn"] == 1]) <= audio_after
    finally:
        await session.close("test_done")
        if session.conversation_id:
            with get_sessionmaker()() as db:
                conv = db.get(Conversation, session.conversation_id)
                if conv:
                    db.delete(conv)
                    db.commit()
