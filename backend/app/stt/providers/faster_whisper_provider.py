"""faster-whisper (CTranslate2) speech-to-text provider.

- Models are looked up on disk only (`local_files_only`); a missing model is
  a clear error with the command that downloads it. Nothing is downloaded
  at startup or on request.
- STT_DEVICE=auto tries the GPU first. On Windows/Linux the CUDA libraries
  (cuBLAS, cuDNN) are only loaded when the model first runs, so the GPU is
  verified with a short warm-up; if that fails the model is reloaded on CPU.
- The model is loaded once and shared; a semaphore limits concurrent
  transcriptions to STT_MAX_CONCURRENCY.
"""

from __future__ import annotations

import asyncio
import math
import re
import os
import time
from pathlib import Path
from typing import Any

import anyio

from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.stt.providers.base import (
    Segment,
    STTBusyError,
    STTModelLoadError,
    STTModelNotAvailableError,
    STTModelStatus,
    STTProvider,
    STTTranscriptionError,
    TranscriptionOptions,
    TranscriptionResult,
)

logger = get_logger(__name__)

# Whisper flags a segment as uncertain below/above these values; the text is
# kept as the model heard it, but marked so callers can treat it with care.
_LOW_LOGPROB = -1.0
_HIGH_NO_SPEECH = 0.5
# Whisper's own rule for "nobody spoke here": very likely silence AND an unsure guess. Such
# text is made up from noise (often the words of the prompt), so it is dropped.
_SILENCE_NO_SPEECH = 0.6

# Sentences Whisper is known to invent from silence or noise (it learned them from video
# subtitles). A segment that is only one of these is dropped.
_INVENTED = re.compile(
    r"^(?:(?:thank you|thanks) (?:so much )?for watching|(?:please )?(?:like and )?subscribe(?: to (?:my|our|the) channel)?"
    r"|don'?t forget to (?:like and )?subscribe|subtitles? by .*|transcribed by .*|amara\.org.*"
    r"|(?:thank you|thanks) for watching(?:,)? (?:and )?(?:please |don'?t forget to )?(?:like and )?subscribe.*"
    r"|.*for more videos like this(?: one)?)$",
    re.IGNORECASE,
)


def _invented(text: str) -> bool:
    words = re.sub(r"[^\w' ]+", " ", text).split()
    return bool(words) and bool(_INVENTED.match(" ".join(words)))


# Whisper's own test for text that loops ("the the the ..."): it compresses too well.
_MAX_COMPRESSION = 2.4
_SYMBOL_RUN = re.compile(r"([^\w\s]|_)\1{3,}")  # "______", "......": a call once produced hundreds
_LETTER_RUN = re.compile(r"([^\W\d_])\1{5,}")  # "aaaaaa"


def _clean(text: str) -> str:
    """Removes runs of one symbol and keeps the words around them."""
    return re.sub(r"\s+", " ", _SYMBOL_RUN.sub(" ", text)).strip()


def _garbage(text: str, compression_ratio: float | None) -> bool:
    """Text no person said: no letters or digits at all, a long run of one letter, or a
    looping repetition."""
    if not re.search(r"[^\W_]", text):
        return True
    if _LETTER_RUN.search(text):
        return True
    return compression_ratio is not None and compression_ratio > _MAX_COMPRESSION and len(text) > 20
_BUSY_TIMEOUT_S = 120.0


def download_command(model: str) -> str:
    return f"python -m app.stt.download {model}"


_cuda_paths_registered = False


def register_pip_cuda_libraries() -> list[str]:
    """Make the optional `nvidia-cublas-cu12` / `nvidia-cudnn-cu12` wheels loadable.

    Those wheels put their DLLs/shared libraries in site-packages/nvidia/*/(bin|lib),
    which the loader does not search by default. Does nothing if they are absent
    (then a system CUDA 12 + cuDNN 9 install is needed for the GPU).
    """
    global _cuda_paths_registered
    found: list[str] = []
    try:
        import nvidia  # type: ignore[import-not-found]
    except ImportError:
        return found
    for root in map(Path, getattr(nvidia, "__path__", [])):
        for sub in ("cublas", "cudnn", "cuda_nvrtc"):
            for libdir in ("bin", "lib"):
                d = root / sub / libdir
                if d.is_dir():
                    found.append(str(d))
    if found and not _cuda_paths_registered:
        _cuda_paths_registered = True
        if hasattr(os, "add_dll_directory"):  # Windows
            for d in found:
                os.add_dll_directory(d)
        os.environ["PATH"] = os.pathsep.join([*found, os.environ.get("PATH", "")])
    return found


class FasterWhisperProvider(STTProvider):
    name = "faster_whisper"

    def __init__(
        self,
        *,
        model: str,
        model_dir: Path,
        device: str,
        compute_type: str,
        cpu_threads: int = 0,
        max_concurrency: int = 1,
    ) -> None:
        self.model_name = model
        self.model_dir = model_dir
        self.device_requested = device
        self.compute_type = compute_type
        self.cpu_threads = cpu_threads
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._load_lock = asyncio.Lock()
        self._model: Any = None
        self._device: str | None = None
        self._active_compute_type: str = compute_type
        self._load_error: str | None = None

    # --- availability -------------------------------------------------------------

    def supported_models(self) -> list[str]:
        from faster_whisper.utils import available_models

        return list(available_models())

    def resolve_model_path(self) -> Path | None:
        """Path of the model on disk, or None if it has not been downloaded."""
        candidate = Path(self.model_name)
        if candidate.is_dir():
            return candidate if (candidate / "model.bin").is_file() else None
        from faster_whisper.utils import available_models, download_model

        if "/" not in self.model_name and self.model_name not in available_models():
            raise ValueError(
                f"'{self.model_name}' is not a model name, a Hugging Face repo id or a local model folder"
            )
        try:
            path = download_model(self.model_name, local_files_only=True, cache_dir=str(self.model_dir))
        except Exception:  # noqa: BLE001 - huggingface_hub raises several "not cached" types
            return None
        path_obj = Path(path)
        return path_obj if (path_obj / "model.bin").is_file() else None

    def _missing_message(self) -> str:
        return (
            f"Speech model '{self.model_name}' is not downloaded. From the backend folder run "
            f"'{download_command(self.model_name)}' (inside Docker: "
            f"'docker compose exec backend {download_command(self.model_name)}'), "
            "or set STT_MODEL to a model that is already downloaded."
        )

    async def status(self) -> STTModelStatus:
        message = self._load_error
        try:
            path = await anyio.to_thread.run_sync(self.resolve_model_path)
        except ValueError as exc:
            path, message = None, f"Invalid STT_MODEL: {exc}"
        if path is None and message is None:
            message = self._missing_message()
        return STTModelStatus(
            provider=self.name,
            model=self.model_name,
            model_available=path is not None,
            model_loaded=self._model is not None,
            model_path=None,  # never expose filesystem layout over the API
            device_requested=self.device_requested,
            device=self._device,
            compute_type=self._active_compute_type,
            message=message,
            load_error=self._load_error,
        )

    # --- loading -------------------------------------------------------------------

    def _load_sync(self, path: Path, device: str, compute_type: str) -> Any:
        from faster_whisper import WhisperModel

        return WhisperModel(
            str(path),
            device=device,
            compute_type=compute_type,
            cpu_threads=self.cpu_threads,
            local_files_only=True,
        )

    @staticmethod
    def _warm_up_sync(model: Any) -> None:
        """Run the encoder once so missing GPU libraries fail now, not mid-request."""
        import numpy as np

        segments, _ = model.transcribe(np.zeros(16_000, dtype=np.float32), beam_size=1, vad_filter=False, language="en")
        for _ in segments:
            pass

    def _cpu_compute_type(self) -> str:
        import ctranslate2

        supported = ctranslate2.get_supported_compute_types("cpu")
        return self.compute_type if self.compute_type in supported or self.compute_type in ("default", "auto") else "int8"

    def _load_with_fallback(self, path: Path) -> tuple[Any, str, str]:
        import ctranslate2

        want_gpu = self.device_requested == "cuda" or (
            self.device_requested == "auto" and ctranslate2.get_cuda_device_count() > 0
        )
        if want_gpu:
            register_pip_cuda_libraries()
            try:
                model = self._load_sync(path, "cuda", self.compute_type)
                self._warm_up_sync(model)
                return model, "cuda", self.compute_type
            except Exception as exc:  # noqa: BLE001
                if self.device_requested == "cuda":
                    raise STTModelLoadError(
                        "Could not run the speech model on the GPU (STT_DEVICE=cuda). "
                        f"{type(exc).__name__}: {str(exc)[:200]}. Install the CUDA 12 cuBLAS/cuDNN 9 "
                        "libraries or set STT_DEVICE=cpu."
                    ) from None
                logger.warning(
                    "GPU unavailable for speech model, falling back to CPU",
                    extra={"error_type": type(exc).__name__, "error": str(exc)[:200]},
                )
        compute_type = self._cpu_compute_type()
        model = self._load_sync(path, "cpu", compute_type)
        return model, "cpu", compute_type

    async def ensure_ready(self) -> None:
        if self._model is not None:
            return
        async with self._load_lock:
            if self._model is not None:
                return
            try:
                path = await anyio.to_thread.run_sync(self.resolve_model_path)
            except ValueError as exc:
                raise STTModelNotAvailableError(f"Invalid STT_MODEL: {exc}") from None
            if path is None:
                raise STTModelNotAvailableError(
                    self._missing_message(), details={"model": self.model_name}
                )
            start = time.perf_counter()
            try:
                model, device, compute_type = await anyio.to_thread.run_sync(self._load_with_fallback, path)
            except STTModelLoadError as exc:
                self._load_error = exc.message
                raise
            except Exception as exc:  # noqa: BLE001
                self._load_error = f"Speech model failed to load: {type(exc).__name__}: {str(exc)[:200]}"
                raise STTModelLoadError(self._load_error) from None
            self._model, self._device, self._active_compute_type = model, device, compute_type
            self._load_error = None
            logger.info(
                "Speech model loaded",
                extra={
                    "model": self.model_name,
                    "device": device,
                    "compute_type": compute_type,
                    "wall_ms": round((time.perf_counter() - start) * 1000, 1),
                },
            )

    # --- transcription ---------------------------------------------------------------

    def _transcribe_sync(self, audio_path: Path, options: TranscriptionOptions) -> TranscriptionResult:
        from app.stt.audio import decode_pcm16k

        samples = decode_pcm16k(audio_path, max_duration_s=options.max_duration_s)
        return self._transcribe_array(samples, options)

    def _transcribe_array(self, samples: Any, options: TranscriptionOptions) -> TranscriptionResult:
        segments_iter, info = self._model.transcribe(
            samples,
            language=options.language,
            beam_size=options.beam_size,
            vad_filter=options.vad_filter,
            # Prevents a mistake in one segment from repeating through long audio.
            condition_on_previous_text=False,
            initial_prompt=options.prompt or None,
            # faster-whisper's default retries; one pass only when speed matters (live calls).
            temperature=(0.0, 0.2, 0.4, 0.6, 0.8, 1.0) if options.fallback else 0.0,
        )
        segments: list[Segment] = []
        for seg in segments_iter:  # decoding happens while iterating
            text = _clean(seg.text)
            if not text:
                continue
            silent = (
                seg.no_speech_prob is not None
                and seg.no_speech_prob > _SILENCE_NO_SPEECH
                and seg.avg_logprob is not None
                and seg.avg_logprob < _LOW_LOGPROB
            )
            if silent or _invented(text) or _garbage(text, getattr(seg, "compression_ratio", None)):
                continue
            low = (seg.avg_logprob is not None and seg.avg_logprob < _LOW_LOGPROB) or (
                seg.no_speech_prob is not None and seg.no_speech_prob > _HIGH_NO_SPEECH
            )
            segments.append(
                Segment(
                    start=round(seg.start, 2),
                    end=round(seg.end, 2),
                    text=text,
                    avg_logprob=round(seg.avg_logprob, 3) if seg.avg_logprob is not None else None,
                    no_speech_prob=round(seg.no_speech_prob, 3) if seg.no_speech_prob is not None else None,
                    low_confidence=low,
                )
            )
        speech = getattr(info, "duration_after_vad", None) if options.vad_filter else None
        lang_prob = getattr(info, "language_probability", None)
        return TranscriptionResult(
            text=" ".join(s.text for s in segments),
            segments=tuple(segments),
            language=getattr(info, "language", None),
            language_probability=round(lang_prob, 3) if isinstance(lang_prob, float) and not math.isnan(lang_prob) else None,
            audio_duration_s=round(info.duration, 2) if getattr(info, "duration", None) is not None else None,
            speech_duration_s=round(speech, 2) if speech is not None else None,
            model=self.model_name,
            device=self._device or "unknown",
            compute_type=self._active_compute_type,
        )

    async def transcribe(self, audio_path: Path, options: TranscriptionOptions) -> TranscriptionResult:
        return await self._run_locked(self._transcribe_sync, audio_path, options)

    async def transcribe_samples(self, samples: Any, options: TranscriptionOptions) -> TranscriptionResult:
        import numpy as np

        array = np.asarray(samples, dtype=np.float32).reshape(-1)
        return await self._run_locked(self._transcribe_array, array, options)

    async def _run_locked(self, fn: Any, audio: Any, options: TranscriptionOptions) -> TranscriptionResult:
        await self.ensure_ready()
        try:
            await asyncio.wait_for(self._semaphore.acquire(), timeout=_BUSY_TIMEOUT_S)
        except TimeoutError:
            raise STTBusyError("The speech engine is busy. Try again shortly.") from None
        try:
            return await anyio.to_thread.run_sync(fn, audio, options)
        except AppError:
            raise  # audio validation errors from decoding keep their own status
        except Exception as exc:  # noqa: BLE001
            logger.exception("Transcription failed", extra={"model": self.model_name})
            raise STTTranscriptionError(
                f"Transcription failed ({type(exc).__name__}). The audio may be damaged or in an unsupported encoding."
            ) from None
        finally:
            self._semaphore.release()

    async def aclose(self) -> None:
        self._model = None
