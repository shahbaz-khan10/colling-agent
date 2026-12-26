"""Provider-neutral speech-to-text interface.

Batch transcription (a complete audio file) is implemented in Phase 3.
The streaming types (`AudioChunk`, `PartialTranscript`, `StreamingSession`)
define the contract for real-time transcription of call audio in a later
phase; no provider implements streaming yet.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

# --- results ------------------------------------------------------------------


@dataclass(frozen=True)
class Segment:
    start: float  # seconds from the start of the audio
    end: float
    text: str
    # Average log-probability of the tokens (higher is better; None if unknown).
    avg_logprob: float | None = None
    # Probability that the segment contains no speech (None if unknown).
    no_speech_prob: float | None = None
    # True when the model itself was unsure; the text is kept, not "fixed".
    low_confidence: bool = False


@dataclass(frozen=True)
class TranscriptionResult:
    text: str
    segments: tuple[Segment, ...]
    language: str | None
    language_probability: float | None
    audio_duration_s: float | None
    # Speech left after voice-activity filtering (None if VAD was off/unknown).
    speech_duration_s: float | None
    model: str
    device: str
    compute_type: str

    @property
    def no_speech(self) -> bool:
        return not self.text.strip()

    @property
    def has_low_confidence(self) -> bool:
        return any(s.low_confidence for s in self.segments)


@dataclass(frozen=True)
class TranscriptionOptions:
    language: str | None  # None = detect automatically
    beam_size: int
    vad_filter: bool
    max_duration_s: float = 600.0
    # Words the speaker is likely to say (product names, sales terms), so they are recognised.
    prompt: str | None = None
    # Retry unsure audio at higher temperatures. Better for files; too slow for a live call,
    # where one unsure utterance could otherwise take several seconds.
    fallback: bool = True


@dataclass(frozen=True)
class STTModelStatus:
    provider: str
    model: str
    # Verified on disk (never assumed). None = could not be determined.
    model_available: bool | None
    model_loaded: bool
    model_path: str | None
    device_requested: str
    device: str | None  # resolved device once loaded, e.g. "cuda" or "cpu"
    compute_type: str
    message: str | None = None
    load_error: str | None = None

    @property
    def ready(self) -> bool:
        return bool(self.model_available) and self.load_error is None


# --- streaming contract (prepared, not implemented) -------------------------------


@dataclass(frozen=True)
class AudioChunk:
    """A piece of live audio, e.g. 20 ms of a phone call."""

    data: bytes
    sample_rate: int = 16_000
    channels: int = 1
    sample_format: str = "s16le"  # 16-bit little-endian PCM
    timestamp_s: float | None = None  # position of the chunk in the stream


@dataclass(frozen=True)
class PartialTranscript:
    """Unstable text for the audio heard so far; may change in later partials."""

    text: str
    start: float
    end: float


@dataclass(frozen=True)
class FinalTranscript:
    """Stable text for a finished utterance (e.g. the caller stopped speaking)."""

    text: str
    segments: tuple[Segment, ...] = field(default_factory=tuple)
    language: str | None = None


class StreamingSession(Protocol):
    async def feed(self, chunk: AudioChunk) -> list[PartialTranscript | FinalTranscript]: ...

    async def finish(self) -> FinalTranscript | None: ...

    async def aclose(self) -> None: ...


# --- errors -------------------------------------------------------------------


class STTError(Exception):
    """Base class for STT errors. `message` is safe to show to API clients."""

    code = "stt_error"
    status_code = 500

    def __init__(self, message: str, *, details: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


class STTModelNotAvailableError(STTError):
    code = "stt_model_not_available"
    status_code = 503


class STTModelLoadError(STTError):
    code = "stt_model_load_failed"
    status_code = 503


class STTTranscriptionError(STTError):
    code = "stt_transcription_failed"
    status_code = 500


class STTBusyError(STTError):
    code = "stt_busy"
    status_code = 503


# --- interface ----------------------------------------------------------------


class STTProvider(abc.ABC):
    name: str
    supports_streaming: bool = False

    @abc.abstractmethod
    async def status(self) -> STTModelStatus: ...

    @abc.abstractmethod
    def supported_models(self) -> list[str]: ...

    @abc.abstractmethod
    async def ensure_ready(self) -> None:
        """Load the configured model (from disk only) or raise STTModelNotAvailableError /
        STTModelLoadError. Must never download a model."""

    @abc.abstractmethod
    async def transcribe(self, audio_path: Path, options: TranscriptionOptions) -> TranscriptionResult: ...

    async def transcribe_samples(self, samples: Any, options: TranscriptionOptions) -> TranscriptionResult:
        """Transcribe 16 kHz mono float32 samples (e.g. one live utterance).

        Default: write a temporary WAV and use `transcribe()`. Providers that
        accept arrays directly override this and skip the file."""
        import tempfile
        import wave

        import numpy as np

        pcm = (np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0) * 32767).astype("<i2")
        with tempfile.TemporaryDirectory(prefix="sales-agent-utt-") as tmp:
            path = Path(tmp) / "utterance.wav"
            with wave.open(str(path), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16_000)
                w.writeframes(pcm.tobytes())
            return await self.transcribe(path, options)

    async def open_stream(self, options: TranscriptionOptions) -> StreamingSession:
        raise NotImplementedError("Real-time transcription is planned for a later phase.")

    async def aclose(self) -> None:  # noqa: B027
        """Release the model."""
