"""TTS use-cases, independent of HTTP: clean text → chunk → synthesize → post-process → encode."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Any

import anyio
import numpy as np

from app.ai.safety import split_sentences, to_plain_speech
from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.tts import audio as audio_ops
from app.tts.audio import EncodedAudio, InvalidAudioSettingsError
from app.tts.providers.base import (
    CancellationToken,
    SynthesisOptions,
    TTSBusyError,
    TTSCancelledError,
    TTSError,
    TTSModelStatus,
    TTSProvider,
    TTSSynthesisError,
    TTSTimeoutError,
    VoiceProfile,
)

logger = get_logger("app.tts")

_BUSY_TIMEOUT_S = 120.0
_SILENT = 0.01  # peak level below which a piece of speech holds no speech


class InvalidTextError(AppError):
    status_code = 422
    code = "invalid_text"


class UnknownVoiceError(AppError):
    status_code = 422
    code = "unsupported_voice"


@dataclass(frozen=True)
class SynthesisRequest:
    text: str
    voice: str | None = None
    language: str | None = None
    speed: float | None = None
    format: str | None = None
    sample_rate: int | None = None


@dataclass
class SynthesisOutcome:
    audio: EncodedAudio
    voice: VoiceProfile
    language: str
    speed: float
    text: str  # the text actually spoken (after cleanup)
    chunks: int
    processing_ms: float  # model + post-processing
    model_ms: float
    first_chunk_ms: float | None
    real_time_factor: float | None  # processing time / audio duration (lower is faster)
    model: str
    provider: str
    device: str | None
    warnings: list[str] = field(default_factory=list)


def chunk_text(text: str, max_chars: int) -> list[str]:
    """Group whole sentences into chunks of at most `max_chars` (a longer sentence is split between words)."""
    chunks: list[str] = []
    current = ""
    for sentence in split_sentences(text) or [text]:
        pieces = [sentence]
        if len(sentence) > max_chars:
            pieces, buf = [], ""
            for word in sentence.split():
                if buf and len(buf) + 1 + len(word) > max_chars:
                    pieces.append(buf)
                    buf = word
                else:
                    buf = f"{buf} {word}".strip()
            if buf:
                pieces.append(buf)
        for piece in pieces:
            if current and len(current) + 1 + len(piece) > max_chars:
                chunks.append(current)
                current = piece
            else:
                current = f"{current} {piece}".strip()
    if current:
        chunks.append(current)
    return chunks


class TTSService:
    def __init__(self, provider: TTSProvider, settings: Settings) -> None:
        self.provider = provider
        self.settings = settings
        self._semaphore = asyncio.Semaphore(settings.tts_max_concurrency)

    # --- validation ------------------------------------------------------------------

    def voices(self) -> list[VoiceProfile]:
        return self.provider.voices()

    def resolve_voice(self, voice_id: str | None, language: str | None) -> tuple[VoiceProfile, str]:
        voices = {v.id: v for v in self.provider.voices()}
        wanted = (voice_id or self.settings.tts_default_voice).strip().lower()
        voice = voices.get(wanted)
        if voice is None:
            available = ", ".join(sorted(voices)) or "none"
            raise UnknownVoiceError(
                f"Voice '{wanted}' is not available with the current model. Available voices: {available}.",
                details={"available": sorted(voices)},
            )
        lang = (language or voice.language).strip().lower()
        if lang != voice.language:
            raise UnknownVoiceError(f"Voice '{voice.id}' speaks '{voice.language}', not '{lang}'.")
        return voice, lang

    def prepare_text(self, text: str) -> str:
        cleaned = to_plain_speech(text or "").strip()
        if not cleaned:
            raise InvalidTextError("Text is empty. Provide something to say.")
        if len(cleaned) > self.settings.tts_max_text_chars:
            raise InvalidTextError(
                f"Text is {len(cleaned)} characters; the limit is {self.settings.tts_max_text_chars}.",
                details={"max_chars": self.settings.tts_max_text_chars},
            )
        return cleaned

    def _settings_for(self, req: SynthesisRequest) -> tuple[float, str, int | None]:
        speed = self.settings.tts_default_speed if req.speed is None else req.speed
        if not 0.8 <= speed <= 1.25:
            raise InvalidAudioSettingsError("speed must be between 0.8 and 1.25.")
        if speed != 1.0 and not self.provider.controls.speed:
            raise InvalidAudioSettingsError(f"The {self.provider.name} provider does not support speed changes.")
        fmt = (req.format or self.settings.tts_default_format).lower()
        if fmt not in audio_ops.MIME_TYPES:
            raise InvalidAudioSettingsError(f"Unsupported audio format '{fmt}'. Use wav, mp3 or pcm.")
        rate = req.sample_rate if req.sample_rate is not None else (self.settings.tts_sample_rate or None)
        if rate is not None and rate not in (8000, 16000, 22050, 24000, 44100, 48000):
            raise InvalidAudioSettingsError("sample_rate must be one of 8000, 16000, 22050, 24000, 44100, 48000.")
        return speed, fmt, rate

    # --- synthesis -----------------------------------------------------------------

    async def synthesize(
        self, req: SynthesisRequest, *, cancel: CancellationToken | None = None
    ) -> SynthesisOutcome:
        text = self.prepare_text(req.text)
        voice, language = self.resolve_voice(req.voice, req.language)
        speed, fmt, out_rate = self._settings_for(req)
        await self.provider.ensure_ready()

        try:
            await asyncio.wait_for(self._semaphore.acquire(), timeout=_BUSY_TIMEOUT_S)
        except TimeoutError:
            raise TTSBusyError("The speech generator is busy. Try again shortly.") from None
        try:
            return await asyncio.wait_for(
                self._run(text, voice, language, speed, fmt, out_rate, cancel),
                timeout=self.settings.tts_timeout_seconds,
            )
        except TimeoutError:
            raise TTSTimeoutError(
                f"Speech generation took longer than {self.settings.tts_timeout_seconds:g} s. "
                "Try shorter text, or a GPU."
            ) from None
        finally:
            self._semaphore.release()

    async def _run(
        self,
        text: str,
        voice: VoiceProfile,
        language: str,
        speed: float,
        fmt: str,
        out_rate: int | None,
        cancel: CancellationToken | None,
    ) -> SynthesisOutcome:
        options = SynthesisOptions(
            voice=voice, language=language, cancel_event=cancel.thread_event if cancel else None
        )
        chunks = chunk_text(text, self.settings.tts_chunk_max_chars)
        start = time.perf_counter()
        parts: list[np.ndarray] = []
        rate: int | None = None
        first_chunk_ms: float | None = None
        model_s = 0.0
        pause = self.settings.tts_sentence_pause_ms / 1000
        for i, chunk in enumerate(chunks):
            if cancel is not None and cancel.cancelled:
                raise TTSCancelledError(f"Speech generation was cancelled ({cancel.reason}).")
            t0 = time.perf_counter()
            try:
                raw = await anyio.to_thread.run_sync(self.provider.synthesize_sync, chunk, options)
            except TTSError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.exception("TTS synthesis failed", extra={"chunk": i})
                raise TTSSynthesisError(f"Speech generation failed ({type(exc).__name__}).") from None
            if cancel is not None and cancel.cancelled:
                raise TTSCancelledError(f"Speech generation was cancelled ({cancel.reason}).")
            model_s += time.perf_counter() - t0
            samples = np.asarray(raw.samples, dtype=np.float32).reshape(-1)
            if samples.size == 0 or not np.isfinite(samples).all():
                raise TTSSynthesisError("The model produced no usable audio for this text.")
            rate = rate or raw.sample_rate
            if raw.sample_rate != rate:
                samples = audio_ops.resample(samples, raw.sample_rate, rate)
            samples = audio_ops.trim_and_fade(samples, rate)
            if parts and pause:
                parts.append(audio_ops.silence(pause, rate))
            parts.append(samples)
            if first_chunk_ms is None:
                first_chunk_ms = round((time.perf_counter() - start) * 1000, 1)

        assert rate is not None
        combined = np.concatenate(parts)

        def post() -> EncodedAudio:
            x = audio_ops.change_speed(combined, rate, speed)
            final_rate = out_rate or rate
            x = audio_ops.resample(x, rate, final_rate)
            return audio_ops.encode(x, final_rate, fmt)

        encoded = await anyio.to_thread.run_sync(post)
        processing_ms = round((time.perf_counter() - start) * 1000, 1)
        rtf = round(processing_ms / 1000 / encoded.duration_s, 3) if encoded.duration_s else None
        status_device = getattr(self.provider, "device", None)
        outcome = SynthesisOutcome(
            audio=encoded,
            voice=voice,
            language=language,
            speed=speed,
            text=text,
            chunks=len(chunks),
            processing_ms=processing_ms,
            model_ms=round(model_s * 1000, 1),
            first_chunk_ms=first_chunk_ms if len(chunks) > 1 else None,
            real_time_factor=rtf,
            model=getattr(self.provider, "model_name", "unknown"),
            provider=self.provider.name,
            device=status_device,
        )
        logger.info(
            "tts synthesis",
            extra={
                "provider": outcome.provider,
                "model": outcome.model,
                "device": outcome.device,
                "voice": voice.id,
                "chars": len(text),
                "chunks": len(chunks),
                "audio_s": encoded.duration_s,
                "processing_ms": processing_ms,
                "real_time_factor": rtf,
                "format": fmt,
            },
        )
        return outcome

    def can_stream(self, req: SynthesisRequest) -> bool:
        """Pieces must play as they are: no tempo change, native rate."""
        speed, _, rate = self._settings_for(req)
        return self.settings.tts_streaming and self.provider.controls.streaming and speed == 1.0 and rate is None

    async def stream(self, req: SynthesisRequest, *, cancel: CancellationToken) -> AsyncGenerator[EncodedAudio]:
        """Speech in pieces, the first long before the last word is ready. One piece when the
        provider or the settings do not allow that. Close the iterator when you stop early."""
        await self.provider.ensure_ready()
        if not self.can_stream(req):
            yield (await self.synthesize(req, cancel=cancel)).audio
            return
        text = self.prepare_text(req.text)
        voice, language = self.resolve_voice(req.voice, req.language)
        _, fmt, _ = self._settings_for(req)
        try:
            await asyncio.wait_for(self._semaphore.acquire(), timeout=_BUSY_TIMEOUT_S)
        except TimeoutError:
            raise TTSBusyError("The speech generator is busy. Try again shortly.") from None
        started = time.perf_counter()
        loop = asyncio.get_running_loop()
        pieces: asyncio.Queue[tuple[Any, int, bool] | None] = asyncio.Queue()
        closed = False

        def on_audio(samples: Any, rate: int, final: bool) -> None:
            if closed:
                raise TTSCancelledError("Nobody is listening any more.")
            loop.call_soon_threadsafe(pieces.put_nowait, (samples, rate, final))

        async def generate() -> None:
            options = SynthesisOptions(voice, language, cancel_event=cancel.thread_event, on_audio=on_audio)
            try:
                await anyio.to_thread.run_sync(self.provider.synthesize_sync, text, options)
            finally:
                self._semaphore.release()
                pieces.put_nowait(None)

        # Its own task: the model must be free again before the next text, even if we are left early.
        task = asyncio.create_task(generate())
        task.add_done_callback(lambda t: t.cancelled() or t.exception())
        seconds, first_ms = 0.0, None
        try:
            rest = np.zeros(0, dtype=np.float32)
            while True:
                left = started + self.settings.tts_timeout_seconds - time.perf_counter()
                try:
                    item = await asyncio.wait_for(pieces.get(), timeout=max(0.01, left))
                except TimeoutError:
                    raise TTSTimeoutError(
                        f"Speech generation took longer than {self.settings.tts_timeout_seconds:g} s."
                    ) from None
                if item is None:
                    break
                samples, rate, final = item
                samples = np.concatenate([rest, np.asarray(samples, dtype=np.float32).reshape(-1)])
                if not np.isfinite(samples).all():
                    raise TTSSynthesisError("The model produced no usable audio for this text.")
                cut = samples.size if final else audio_ops.quiet_cut(samples, rate)
                if not final and first_ms is None and np.abs(samples[:cut]).max(initial=0) < _SILENT:
                    rest = samples  # nothing to hear yet
                    continue
                piece, rest = samples[:cut], samples[cut:]
                if final and first_ms is not None and np.abs(piece).max(initial=0) < _SILENT:
                    continue  # only the silence after the last word
                if piece.size:
                    piece = audio_ops.trim_and_fade(piece, rate, start=first_ms is None, end=final)
                    if not final:  # the start was trimmed: whole 20 ms frames again
                        odd = piece.size % (rate // 50)
                        piece, rest = piece[: piece.size - odd], np.concatenate([piece[piece.size - odd :], rest])
                if not piece.size:
                    continue
                encoded = audio_ops.encode(piece, rate, fmt)
                if first_ms is None:
                    first_ms = round((time.perf_counter() - started) * 1000, 1)
                seconds += encoded.duration_s
                yield encoded
            try:
                await task
            except TTSError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.exception("TTS synthesis failed")
                raise TTSSynthesisError(f"Speech generation failed ({type(exc).__name__}).") from None
            if first_ms is None:
                raise TTSSynthesisError("The model produced no usable audio for this text.")
        finally:
            closed = True
        took = round((time.perf_counter() - started) * 1000, 1)
        logger.info(
            "tts stream",
            extra={"voice": voice.id, "chars": len(text), "audio_s": round(seconds, 3), "first_ms": first_ms,
                   "processing_ms": took, "real_time_factor": round(took / 1000 / seconds, 3) if seconds else None},
        )

    async def status(self) -> TTSModelStatus:
        return await self.provider.status()

    async def preload(self) -> None:
        status = await self.provider.status()
        if not status.model_available:
            logger.warning("TTS model not preloaded", extra={"reason": status.message})
            return
        try:
            await self.provider.ensure_ready()
        except Exception as exc:  # noqa: BLE001
            logger.warning("TTS model preload failed", extra={"reason": str(exc)[:200]})
