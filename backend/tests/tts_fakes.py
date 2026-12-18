"""Test double for the TTS engine: a sine tone per chunk, no model."""

from __future__ import annotations

import threading
import time
from typing import Any

from app.tts.providers.base import (
    RawAudio,
    SynthesisOptions,
    TTSError,
    TTSModelNotAvailableError,
    TTSModelStatus,
    TTSProvider,
    VoiceControls,
    VoiceProfile,
)

FAKE_TTS_MODEL = "fake-tts"

FAKE_VOICES = (
    VoiceProfile("aiden", "Aiden · American English · male", "aiden", "en", "american", "male", "test voice", "test"),
    VoiceProfile("ryan", "Ryan · English · male", "ryan", "en", "unspecified", "male", "test voice", None),
)


class FakeTTSProvider(TTSProvider):
    name = "fake_tts"
    model_name = FAKE_TTS_MODEL

    def __init__(
        self,
        *,
        available: bool = True,
        error: Exception | None = None,
        delay_s: float = 0.0,
        sample_rate: int = 24_000,
        seconds_per_chunk: float = 0.5,
        voices: tuple[VoiceProfile, ...] = FAKE_VOICES,
        controls: VoiceControls | None = None,
    ) -> None:
        self.available = available
        self.error = error
        self.delay_s = delay_s
        self.sample_rate = sample_rate
        self.seconds_per_chunk = seconds_per_chunk
        self._voices = voices
        self.controls = controls or VoiceControls(speed=True)
        self.calls: list[tuple[str, SynthesisOptions]] = []
        self.loaded = False
        self.device = "cpu"
        self._lock = threading.Lock()

    async def status(self) -> TTSModelStatus:
        return TTSModelStatus(
            provider=self.name,
            model=FAKE_TTS_MODEL,
            model_available=self.available,
            model_loaded=self.loaded,
            device_requested="auto",
            device="cpu" if self.loaded else None,
            dtype="float32" if self.loaded else None,
            native_sample_rate=self.sample_rate if self.loaded else None,
            message=None if self.available else "Speech model 'fake-tts' is not downloaded.",
        )

    def voices(self) -> list[VoiceProfile]:
        return list(self._voices)

    async def ensure_ready(self) -> None:
        if not self.available:
            raise TTSModelNotAvailableError("Speech model 'fake-tts' is not downloaded.")
        self.loaded = True

    def synthesize_sync(self, text: str, options: SynthesisOptions) -> RawAudio:
        import numpy as np

        with self._lock:
            self.calls.append((text, options))
        if self.delay_s:
            time.sleep(self.delay_s)
        if self.error is not None:
            raise self.error
        n = int(self.seconds_per_chunk * self.sample_rate)
        t = np.arange(n, dtype=np.float32) / self.sample_rate
        tone = 0.3 * np.sin(2 * np.pi * 220 * t).astype(np.float32)
        silence = np.zeros(int(0.3 * self.sample_rate), dtype=np.float32)
        return RawAudio(samples=np.concatenate([silence, tone, silence]), sample_rate=self.sample_rate)


class StreamingTTSProvider(FakeTTSProvider):
    """Hands over its audio in pieces of 0.4 s, like a model on a GPU."""

    def __init__(self, **kw: Any) -> None:
        super().__init__(controls=VoiceControls(speed=True, streaming=True), **kw)
        self.pieces = 0

    def synthesize_sync(self, text: str, options: SynthesisOptions) -> RawAudio:
        raw = super().synthesize_sync(text, options)
        if options.on_audio is not None:
            step = int(0.4 * raw.sample_rate)
            starts = range(0, raw.samples.size, step)
            for i in starts:
                self.pieces += 1
                options.on_audio(raw.samples[i : i + step], raw.sample_rate, i == starts[-1])
                time.sleep(0.02)
        return raw


class BrokenAudioProvider(FakeTTSProvider):
    def synthesize_sync(self, text: str, options: SynthesisOptions) -> RawAudio:
        import numpy as np

        return RawAudio(samples=np.array([np.nan, 0.1], dtype=np.float32), sample_rate=self.sample_rate)


__all__ = ["FAKE_TTS_MODEL", "FAKE_VOICES", "BrokenAudioProvider", "FakeTTSProvider", "StreamingTTSProvider", "TTSError"]
