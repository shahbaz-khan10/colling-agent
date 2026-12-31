"""What the conversation engine needs from STT, the AI brain and TTS.

The engine only talks to these small interfaces; `adapters.py` implements
them with the Phase 2-4 services, and tests use fakes."""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from app.tts.providers.base import CancellationToken


@dataclass(frozen=True)
class Transcript:
    text: str
    language: str | None = None
    low_confidence: bool = False
    # Too unsure to act on: the engine asks the customer to repeat instead of answering.
    unclear: bool = False
    # Not the call's customer (another voice in the room); see app.stt.speaker.
    other_speaker: bool = False
    speaker_similarity: float | None = None


@dataclass(frozen=True)
class BrainReply:
    conversation_id: uuid.UUID
    user_message_id: uuid.UUID
    assistant_message_id: uuid.UUID
    text: str
    model: str | None = None
    latency_ms: float | None = None
    end_call: bool = False  # the reply says goodbye: end the call once it was heard
    language: str | None = None  # the language of the reply ("en", "roman_ur"); None: not known


@dataclass(frozen=True)
class SpokenAudio:
    data: bytes
    format: str
    sample_rate: int
    duration_s: float
    processing_ms: float


class Transcriber(Protocol):
    async def transcribe(self, samples: np.ndarray) -> Transcript: ...


class Brain(Protocol):
    async def reply(
        self, text: str, conversation_id: uuid.UUID | None, before_commit: Callable[[], bool]
    ) -> BrainReply:
        """Answer `text` using the conversation's memory and save the exchange.
        Must save nothing (and raise TurnSupersededError) if `before_commit()` is False."""
        ...

    async def record_interruption(
        self, conversation_id: uuid.UUID, assistant_message_id: uuid.UUID, spoken_text: str
    ) -> None: ...

    async def discard(
        self, conversation_id: uuid.UUID, user_message_id: uuid.UUID, assistant_message_id: uuid.UUID
    ) -> None: ...


class Speaker(Protocol):
    available: bool

    async def speak(self, text: str, cancel: CancellationToken) -> SpokenAudio: ...

    def stream(self, text: str, cancel: CancellationToken) -> AsyncGenerator[SpokenAudio]:
        """The same speech in pieces that follow each other without a pause.
        Only used when the engine is configured with `stream_speech`."""
        ...
