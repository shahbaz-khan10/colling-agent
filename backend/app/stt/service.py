"""STT use-cases, independent of HTTP: validate → store → probe → transcribe."""

from __future__ import annotations

import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any

import anyio

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.stt.audio import AudioInfo, probe_audio, store_upload
from app.stt.providers.base import (
    STTModelStatus,
    STTProvider,
    TranscriptionOptions,
    TranscriptionResult,
)

logger = get_logger("app.stt")


class InvalidLanguageError(AppError):
    status_code = 422
    code = "invalid_language"


@dataclass(frozen=True)
class TranscriptionOutcome:
    result: TranscriptionResult
    audio: AudioInfo
    detected_format: str
    size_bytes: int
    processing_ms: float  # model time
    total_ms: float  # validation + model



def compact_names(names: list[str]) -> list[str]:
    """Product names for the speech prompt, without the words they all share and without years.

    "Demo Motors Breeze 1.0 Hatchback 2026", "Demo Motors Metro 1.3 Sedan 2026" become
    "Demo Motors" once, then "Breeze 1.0 Hatchback", "Metro 1.3 Sedan". A prompt that repeats
    the same words is what Whisper copies into its text when it hears noise.
    """
    split = [n.split() for n in names if n.strip()]
    if not split:
        return []
    counts: dict[str, int] = {}
    for words in split:
        for w in {w.lower() for w in words}:
            counts[w] = counts.get(w, 0) + 1
    shared = {w for w, c in counts.items() if len(split) > 1 and c > len(split) / 2}
    year = re.compile(r"^(?:19|20)\d\d$")
    out: list[str] = []
    common = [w for w in split[0] if w.lower() in shared and not year.match(w)]
    if common:
        out.append(" ".join(common))
    for words in split:
        short = " ".join(w for w in words if w.lower() not in shared and not year.match(w))
        if short and short not in out:
            out.append(short)
    return out


class STTService:
    def __init__(self, provider: STTProvider, settings: Settings) -> None:
        self.provider = provider
        self.settings = settings
        # Returns the names of the products on sale, so live speech hears them right. Set at startup.
        self.vocabulary: Callable[[], Awaitable[list[str]]] | None = None

    async def _prompt(self) -> str | None:
        names: list[str] = []
        if self.vocabulary is not None:
            try:
                names = await self.vocabulary()
            except Exception:  # speech must work without the catalogue
                logger.warning("The product names for speech recognition could not be read", exc_info=True)
        text = self.settings.stt_prompt.strip()
        if names:
            text = f"{text} Our products: {', '.join(compact_names(names))}.".strip()
        return text[:900] or None

    @property
    def max_bytes(self) -> int:
        return int(self.settings.stt_max_file_mb * 1024 * 1024)

    def options(self, language: str | None = None) -> TranscriptionOptions:
        lang = (language or self.settings.stt_language).strip().lower()
        if lang != "auto" and (not lang.isalpha() or not 2 <= len(lang) <= 8):
            raise InvalidLanguageError('language must be "auto" or a code such as "en".')
        return TranscriptionOptions(
            language=None if lang == "auto" else lang,
            beam_size=self.settings.stt_beam_size,
            vad_filter=self.settings.stt_vad_filter,
            max_duration_s=self.settings.stt_max_duration_seconds,
        )

    async def transcribe_upload(
        self,
        read: Callable[[int], Awaitable[bytes]],
        *,
        filename: str | None,
        language: str | None = None,
    ) -> TranscriptionOutcome:
        options = self.options(language)
        # Fail fast on a missing model before reading the whole upload.
        await self.provider.ensure_ready()
        started = time.perf_counter()
        async with store_upload(read, filename=filename, max_bytes=self.max_bytes) as stored:
            audio = await anyio.to_thread.run_sync(
                lambda: probe_audio(stored.path, max_duration_s=self.settings.stt_max_duration_seconds)
            )
            model_start = time.perf_counter()
            result = await self.provider.transcribe(stored.path, options)
            processing_ms = round((time.perf_counter() - model_start) * 1000, 1)
        total_ms = round((time.perf_counter() - started) * 1000, 1)
        logger.info(
            "transcription",
            extra={
                "model": result.model,
                "device": result.device,
                "format": stored.detected_format,
                "size_bytes": stored.size_bytes,
                "audio_s": audio.duration_s,
                "processing_ms": processing_ms,
                "real_time_factor": round(processing_ms / 1000 / audio.duration_s, 3) if audio.duration_s else None,
                "segments": len(result.segments),
                "language": result.language,
                "low_confidence": result.has_low_confidence,
                "no_speech": result.no_speech,
            },
        )
        return TranscriptionOutcome(
            result=result,
            audio=audio,
            detected_format=stored.detected_format,
            size_bytes=stored.size_bytes,
            processing_ms=processing_ms,
            total_ms=total_ms,
        )

    async def transcribe_samples(self, samples: Any, *, language: str | None = None) -> TranscriptionResult:
        """Transcribe 16 kHz mono float32 audio held in memory (one live utterance)."""
        options = replace(self.options(language), prompt=await self._prompt(), fallback=False)
        started = time.perf_counter()
        result = await self.provider.transcribe_samples(samples, options)
        logger.info(
            "utterance transcription",
            extra={
                "model": result.model,
                "audio_s": round(len(samples) / 16_000, 2),
                "processing_ms": round((time.perf_counter() - started) * 1000, 1),
                "no_speech": result.no_speech,
            },
        )
        return result

    async def status(self) -> STTModelStatus:
        return await self.provider.status()

    def supported_models(self) -> list[str]:
        return self.provider.supported_models()

    async def preload(self) -> None:
        status = await self.provider.status()
        if not status.model_available:
            logger.warning("Speech model not preloaded", extra={"reason": status.message})
            return
        try:
            await self.provider.ensure_ready()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Speech model preload failed", extra={"reason": str(exc)[:200]})
