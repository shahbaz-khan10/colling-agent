"""Fakes for the real-time conversation engine: synthetic audio, an energy-based
speech detector, and scripted STT / AI brain / TTS."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from app.ai.services.conversation_service import TurnSupersededError
from app.realtime.endpointing import EndpointConfig
from app.realtime.engine import EngineConfig, VoiceSession
from app.realtime.events import MemoryEventSink
from app.realtime.ports import BrainReply, SpokenAudio, Transcript
from app.tts.providers.base import CancellationToken, TTSCancelledError

RATE = 16_000


def speech(ms: int, *, amplitude: float = 0.3, seed: int = 0) -> bytes:
    """Speech-like audio for the energy detector (a noisy tone)."""
    n = RATE * ms // 1000
    rng = np.random.default_rng(seed)
    t = np.arange(n) / RATE
    x = amplitude * (0.6 * np.sin(2 * np.pi * 180 * t) + 0.4 * rng.uniform(-1, 1, n))
    return (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()


def silence(ms: int) -> bytes:
    return bytes(2 * (RATE * ms // 1000))


class EnergyDetector:
    """Stands in for Silero: loud frames are speech, quiet frames are not."""

    def __call__(self, frame: np.ndarray) -> float:
        return 0.95 if float(np.sqrt(np.mean(frame**2))) > 0.02 else 0.02

    def reset(self) -> None:
        return None


class FakeTranscriber:
    def __init__(self, results: list[str | Transcript | Exception] | None = None, *, delay_s: float = 0.0) -> None:
        self.results = list(results or ["Hello, do you sell wireless headphones?"])
        self.delay_s = delay_s
        self.calls: list[int] = []  # number of samples per call

    async def transcribe(self, samples: np.ndarray) -> Transcript:
        self.calls.append(len(samples))
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        result = self.results.pop(0) if len(self.results) > 1 else self.results[0]
        if isinstance(result, Exception):
            raise result
        return result if isinstance(result, Transcript) else Transcript(text=result)


@dataclass
class _Stored:
    user_id: uuid.UUID
    user: str
    assistant_id: uuid.UUID
    assistant: str
    meta: dict[str, Any] = field(default_factory=dict)


class FakeBrain:
    """Keeps memory per conversation like the real brain, and answers with a
    reply that can depend on what the customer said before."""

    def __init__(
        self,
        reply: Callable[[str, list[_Stored]], str] | None = None,
        *,
        delay_s: float = 0.0,
        error: Exception | None = None,
    ) -> None:
        self.reply_fn = reply or (lambda text, history: "Sure. We have two models. Which colour do you like?")
        self.delay_s = delay_s
        self.error = error
        self.memory: dict[uuid.UUID, list[_Stored]] = {}
        self.calls: list[tuple[str, uuid.UUID | None]] = []
        self.withdrawn = 0
        self.discarded: list[uuid.UUID] = []
        self.interruptions: list[str] = []

    async def reply(
        self, text: str, conversation_id: uuid.UUID | None, before_commit: Callable[[], bool]
    ) -> BrainReply:
        self.calls.append((text, conversation_id))
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        if self.error is not None:
            raise self.error
        cid = conversation_id or uuid.uuid4()
        history = self.memory.setdefault(cid, [])
        answer = self.reply_fn(text, history)
        if not before_commit():
            self.withdrawn += 1
            raise TurnSupersededError("withdrawn")
        stored = _Stored(uuid.uuid4(), text, uuid.uuid4(), answer)
        history.append(stored)
        return BrainReply(cid, stored.user_id, stored.assistant_id, answer, "fake-model", 1.0)

    async def record_interruption(self, conversation_id: uuid.UUID, assistant_message_id: uuid.UUID, spoken_text: str) -> None:
        self.interruptions.append(spoken_text)
        for item in self.memory.get(conversation_id, []):
            if item.assistant_id == assistant_message_id:
                item.meta = {"interrupted": True, "full_reply": item.assistant}
                item.assistant = spoken_text or item.assistant

    async def discard(self, conversation_id: uuid.UUID, user_message_id: uuid.UUID, assistant_message_id: uuid.UUID) -> None:
        self.discarded.append(user_message_id)
        self.memory[conversation_id] = [m for m in self.memory.get(conversation_id, []) if m.user_id != user_message_id]


class FakeSpeaker:
    def __init__(self, *, delay_s: float = 0.0, duration_s: float = 0.4, error: Exception | None = None, available: bool = True) -> None:
        self.delay_s = delay_s
        self.duration_s = duration_s
        self.error = error
        self.available = available
        self.spoken: list[str] = []
        self.cancelled: list[str] = []

    async def speak(self, text: str, cancel: CancellationToken) -> SpokenAudio:
        steps = max(1, int(self.delay_s / 0.01))
        for _ in range(steps if self.delay_s else 0):
            if cancel.cancelled:
                self.cancelled.append(text)
                raise TTSCancelledError("cancelled")
            await asyncio.sleep(0.01)
        if self.error is not None:
            raise self.error
        self.spoken.append(text)
        return SpokenAudio(b"RIFF-fake", "wav", 24_000, self.duration_s, self.delay_s * 1000)


def engine_config(**overrides: Any) -> EngineConfig:
    endpoint = EndpointConfig(
        min_speech_ms=96,
        end_silence_ms=320,
        pre_roll_ms=96,
        max_utterance_s=10,
        strict_threshold=0.6,
        strict_min_speech_ms=160,
    )
    values: dict[str, Any] = dict(
        endpoint=endpoint,
        incomplete_wait_ms=480,
        response_timeout_s=1.0,
        silence_timeout_s=1.0,
        max_reprompts=1,
        playback_grace_s=0.2,
    )
    values.update(overrides)
    return EngineConfig(**values)


class Harness:
    """Drives a VoiceSession like a client: feeds audio, reads events, confirms playback."""

    def __init__(
        self,
        *,
        transcriber: FakeTranscriber | None = None,
        brain: FakeBrain | None = None,
        speaker: FakeSpeaker | None = None,
        config: EngineConfig | None = None,
        auto_ack: bool = True,
    ) -> None:
        self.transcriber = transcriber or FakeTranscriber()
        self.brain = brain or FakeBrain()
        self.speaker = speaker or FakeSpeaker()
        self.events = MemoryEventSink()
        self.session = VoiceSession(
            config=config or engine_config(),
            detector=EnergyDetector(),
            transcriber=self.transcriber,
            brain=self.brain,
            speaker=self.speaker,
            events=self.events,
        )
        self.auto_ack = auto_ack
        self.received: list[dict[str, Any]] = []
        self.states: list[str] = []

    async def start(self) -> None:
        await self.session.start()
        self.drain()

    def drain(self) -> list[dict[str, Any]]:
        out = []
        while not self.session.outbox.empty():
            msg = self.session.outbox.get_nowait()
            out.append(msg)
            self.received.append(msg)
            if msg["type"] == "state":
                self.states.append(msg["state"])
            if msg["type"] == "audio" and self.auto_ack:
                self.session.handle_client_event({"type": "playback", "event": "started", "seq": msg["seq"]})
                self.session.handle_client_event({"type": "playback", "event": "ended", "seq": msg["seq"]})
        return out

    async def feed(self, pcm: bytes, *, chunk_ms: int = 64, pace_s: float = 0.0) -> None:
        step = 2 * RATE * chunk_ms // 1000
        for i in range(0, len(pcm), step):
            self.session.feed_audio(pcm[i : i + step])
            self.drain()
            await asyncio.sleep(pace_s)

    async def wait_for(self, kind: str, *, timeout: float = 3.0, **match: Any) -> dict[str, Any]:
        seen = len([m for m in self.received])
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        index = 0
        while True:
            self.drain()
            for msg in self.received[index:]:
                index += 1
                if msg["type"] == kind and all(msg.get(k) == v for k, v in match.items()):
                    return msg
            if loop.time() > deadline:
                raise AssertionError(f"no {kind} {match} event; got {[m['type'] for m in self.received[seen:]]}")
            await asyncio.sleep(0.01)

    async def settle(self, seconds: float = 0.05) -> None:
        await asyncio.sleep(seconds)
        self.drain()

    def types(self) -> list[str]:
        return [m["type"] for m in self.received]

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [m for m in self.received if m["type"] == kind]
