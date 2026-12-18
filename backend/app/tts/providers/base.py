"""Provider-neutral text-to-speech interface.

Phase 4 implements whole-utterance synthesis. The cancellation and streaming
types below are the contract for real-time calls in a later phase
(barge-in: stop speaking and drop audio that is no longer wanted).
"""

from __future__ import annotations

import abc
import asyncio
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

Accent = Literal["american", "british", "unspecified"]
Gender = Literal["male", "female"]


@dataclass(frozen=True)
class VoiceProfile:
    """A voice the provider can really produce.

    `accent` is only "american"/"british" when the model's publisher states it
    (see `accent_source`); otherwise it is "unspecified".
    """

    id: str
    label: str
    provider_voice: str  # the provider's own speaker id
    language: str  # ISO code of the language the profile is meant for, e.g. "en"
    accent: Accent
    gender: Gender | None
    description: str
    accent_source: str | None = None


@dataclass(frozen=True)
class VoiceControls:
    """Controls the provider supports (others are rejected, not ignored)."""

    speed: bool = True  # applied after synthesis (tempo change, pitch kept)
    pitch: bool = False
    expressiveness: bool = False  # natural-language style instructions
    streaming: bool = False


@dataclass(frozen=True)
class SynthesisOptions:
    voice: VoiceProfile
    language: str  # ISO code, e.g. "en"
    # Set when the listener interrupts; providers that can stop mid-generation check it.
    cancel_event: threading.Event | None = None
    # Providers with `controls.streaming` call this from the worker thread with each piece of
    # audio as soon as it exists, and with final=True for the last one.
    on_audio: Callable[[Any, int, bool], None] | None = None


@dataclass(frozen=True)
class RawAudio:
    samples: Any  # numpy float32, mono, -1..1
    sample_rate: int


@dataclass(frozen=True)
class TTSModelStatus:
    provider: str
    model: str
    model_available: bool | None  # verified on disk (never assumed)
    model_loaded: bool
    device_requested: str
    device: str | None
    dtype: str | None
    native_sample_rate: int | None
    message: str | None = None
    load_error: str | None = None

    @property
    def ready(self) -> bool:
        return bool(self.model_available) and self.load_error is None


# --- cancellation / streaming contract (prepared for real-time calls) -------------


class CancellationToken:
    """Set when the listener interrupts. The service checks it between chunks;
    providers that can stop mid-generation watch `thread_event` (it is also
    set, and can be read from the worker thread)."""

    def __init__(self) -> None:
        self._event = asyncio.Event()
        self.thread_event = threading.Event()
        self.reason: str | None = None

    def cancel(self, reason: str = "cancelled") -> None:
        self.reason = reason
        self._event.set()
        self.thread_event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()


@dataclass(frozen=True)
class AudioFrame:
    """A piece of synthesized audio for live playback (PCM s16le)."""

    data: bytes
    sample_rate: int
    sequence: int
    text: str = ""  # the sentence this audio speaks, for transcripts/barge-in
    final: bool = False


class SpeechStream(Protocol):
    """Live synthesis session (no provider implements this yet)."""

    def __aiter__(self) -> SpeechStream: ...

    async def __anext__(self) -> AudioFrame: ...

    async def cancel(self, reason: str = "interrupted") -> None: ...


# --- errors -------------------------------------------------------------------


class TTSError(Exception):
    """Base class for TTS errors. `message` is safe to show to API clients."""

    code = "tts_error"
    status_code = 500

    def __init__(self, message: str, *, details: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


class TTSModelNotAvailableError(TTSError):
    code = "tts_model_not_available"
    status_code = 503


class TTSModelLoadError(TTSError):
    code = "tts_model_load_failed"
    status_code = 503


class TTSSynthesisError(TTSError):
    code = "tts_synthesis_failed"
    status_code = 500


class TTSBusyError(TTSError):
    code = "tts_busy"
    status_code = 503


class TTSTimeoutError(TTSError):
    code = "tts_timeout"
    status_code = 504


class TTSCancelledError(TTSError):
    code = "tts_cancelled"
    status_code = 499


class TTSStreamingNotSupportedError(TTSError):
    code = "tts_streaming_not_supported"
    status_code = 501


# --- interface ----------------------------------------------------------------


class TTSProvider(abc.ABC):
    name: str
    controls: VoiceControls = VoiceControls()

    @abc.abstractmethod
    async def status(self) -> TTSModelStatus: ...

    @abc.abstractmethod
    def voices(self) -> list[VoiceProfile]:
        """Profiles this provider and model can produce (empty if none)."""

    @abc.abstractmethod
    async def ensure_ready(self) -> None:
        """Load the configured model from disk or raise; must never download."""

    @abc.abstractmethod
    def synthesize_sync(self, text: str, options: SynthesisOptions) -> RawAudio:
        """Blocking synthesis of one chunk of text (called in a worker thread)."""

    async def open_stream(self, options: SynthesisOptions) -> SpeechStream:
        raise TTSStreamingNotSupportedError(
            f"The {self.name} provider does not support streaming synthesis.",
        )

    async def aclose(self) -> None:  # noqa: B027
        """Release the model."""
