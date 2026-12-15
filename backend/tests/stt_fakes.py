"""Test doubles and audio fixtures for the STT engine."""

from __future__ import annotations

import io
import math
import struct
import wave
from pathlib import Path

from app.stt.providers.base import (
    Segment,
    STTError,
    STTModelNotAvailableError,
    STTModelStatus,
    STTProvider,
    TranscriptionOptions,
    TranscriptionResult,
)

FAKE_STT_MODEL = "fake-whisper"


def make_wav(seconds: float = 1.0, *, rate: int = 16_000, tone_hz: float = 440.0) -> bytes:
    """A valid mono 16-bit WAV with a sine tone."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        n = int(seconds * rate)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * tone_hz * i / rate))) for i in range(n)))
    return buf.getvalue()


class FakeSTTProvider(STTProvider):
    """Returns a scripted transcript; records the files and options it receives."""

    name = "fake_stt"

    def __init__(
        self,
        text: str = "Hello, I would like to know about your headphones.",
        *,
        available: bool = True,
        error: STTError | None = None,
        segments: tuple[Segment, ...] | None = None,
    ) -> None:
        self.text = text
        self.available = available
        self.error = error
        self.segments = segments
        self.calls: list[tuple[Path, TranscriptionOptions, bool]] = []
        self.loaded = False

    async def status(self) -> STTModelStatus:
        return STTModelStatus(
            provider=self.name,
            model=FAKE_STT_MODEL,
            model_available=self.available,
            model_loaded=self.loaded,
            model_path=None,
            device_requested="auto",
            device="cpu" if self.loaded else None,
            compute_type="int8",
            message=None if self.available else "Speech model 'fake-whisper' is not downloaded.",
        )

    def supported_models(self) -> list[str]:
        return ["tiny", "small", FAKE_STT_MODEL]

    async def ensure_ready(self) -> None:
        if not self.available:
            raise STTModelNotAvailableError("Speech model 'fake-whisper' is not downloaded.")
        self.loaded = True

    async def transcribe(self, audio_path: Path, options: TranscriptionOptions) -> TranscriptionResult:
        await self.ensure_ready()
        # The file must still exist while the provider works on it.
        self.calls.append((audio_path, options, audio_path.is_file()))
        if self.error is not None:
            raise self.error
        segments = self.segments
        if segments is None:
            segments = (Segment(0.0, 1.0, self.text, -0.2, 0.01, False),) if self.text else ()
        return TranscriptionResult(
            text=" ".join(s.text for s in segments),
            segments=segments,
            language=options.language or "en",
            language_probability=0.99,
            audio_duration_s=1.0,
            speech_duration_s=0.9,
            model=FAKE_STT_MODEL,
            device="cpu",
            compute_type="int8",
        )
