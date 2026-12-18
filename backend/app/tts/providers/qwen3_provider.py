"""Qwen3-TTS provider (official `qwen-tts` package, CustomVoice models).

Facts this provider is built on (checked against the model card, the
model's config.json and the qwen-tts 0.1.1 source):

- CustomVoice models have 9 preset speakers. Only two are native English
  speakers, both male: Ryan (accent not stated) and Aiden ("Sunny American
  male voice"). There is no English female or British speaker, so none is
  offered here.
- The 0.6B model ignores style instructions (`instruct`); the 1.7B model
  accepts them. Neither has speed or pitch parameters.
- The qwen-tts package returns complete waveforms. The model itself produces
  one frame (80 ms) after another and its decoder only looks back, so on a GPU
  this provider reads the frames while they are made and decodes them in pieces
  (see `_Pieces`). On a CPU speech is made slower than it is spoken: no streaming.
- Models are loaded from a local folder with the Hugging Face hub in offline
  mode, so a missing file is an error rather than a download.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import anyio

from app.core.logging import get_logger
from app.tts.providers.base import (
    RawAudio,
    SynthesisOptions,
    TTSCancelledError,
    TTSModelLoadError,
    TTSModelNotAvailableError,
    TTSModelStatus,
    TTSProvider,
    VoiceControls,
    VoiceProfile,
)

logger = get_logger(__name__)

HF_REPO = "Qwen/{name}"
_LANGUAGES = {"en": "english"}


class _Interrupted(Exception):
    """Raised inside the model's forward pass to abandon a cancelled generation."""

# Native-English speakers of the CustomVoice models, from the model card.
_ENGLISH_VOICES: tuple[VoiceProfile, ...] = (
    VoiceProfile(
        id="aiden",
        label="Aiden · American English · male",
        provider_voice="aiden",
        language="en",
        accent="american",
        gender="male",
        description="Sunny American male voice.",
        accent_source="Qwen3-TTS model card",
    ),
    VoiceProfile(
        id="ryan",
        label="Ryan · English · male",
        provider_voice="ryan",
        language="en",
        accent="unspecified",
        gender="male",
        description="Dynamic male voice with rhythm (accent not stated by the publisher).",
        accent_source=None,
    ),
)

_REQUIRED_FILES = ("config.json", "model.safetensors", "speech_tokenizer/model.safetensors")


def _cpu_has_bf16() -> bool:
    import torch

    try:
        return bool(torch.ops.mkldnn._is_mkldnn_bf16_supported())
    except Exception:  # noqa: BLE001 - private API; absent on some builds
        return False


def _quiet_libraries() -> None:
    """Silence per-call notices from transformers and the SoX wrapper."""
    import logging

    logging.getLogger("sox").setLevel(logging.ERROR)
    try:
        from transformers.utils import logging as hf_logging

        hf_logging.set_verbosity_error()
    except ImportError:
        pass


class _Pieces:
    """Decodes speech while it is being generated, instead of after the last word."""

    FIRST, NEXT = 12, 8  # frames of 80 ms
    CONTEXT = 72  # frames the decoder looks back

    def __init__(self, model: Any, on_audio: Callable[[Any, int, bool], None]) -> None:
        self._decoder = model.model.speech_tokenizer.model.decoder
        self._end_code = model.model.config.talker_config.codec_eos_token_id
        self._on_audio = on_audio
        self._frames: list[Any] = []
        self._done = 0  # frames already handed over
        self.samples_per_frame = int(self._decoder.total_upsample)
        self.sample_rate = int(model.model.speech_tokenizer.get_output_sample_rate())

    def after_step(self, _module: object, _args: object, output: Any) -> None:
        codes = output.hidden_states[1]
        if codes is None or int(codes[0, 0]) == self._end_code:
            return
        self._frames.append(codes)
        if len(self._frames) - self._done >= (self.NEXT if self._done else self.FIRST):
            import torch

            start = max(0, self._done - self.CONTEXT)
            wav = self._decoder(torch.stack(self._frames[start:], dim=-1))
            new = wav.reshape(-1)[(self._done - start) * self.samples_per_frame :]
            self._done = len(self._frames)
            self._on_audio(new.float().cpu().numpy(), self.sample_rate, False)

    def finish(self, whole: Any) -> None:
        self._on_audio(whole[self._done * self.samples_per_frame :], self.sample_rate, True)


def download_command(model: str) -> str:
    return f"python -m app.tts.download {model}"


class Qwen3TTSProvider(TTSProvider):
    name = "qwen3"

    def __init__(
        self,
        *,
        model: str,
        model_path: Path,
        device: str,
        dtype: str,
        cpu_threads: int = 0,
    ) -> None:
        self.model_name = model
        self.model_path = model_path
        self.device_requested = device
        self.dtype_requested = dtype
        self.cpu_threads = cpu_threads
        self._load_lock = asyncio.Lock()
        self._model: Any = None
        self._device: str | None = None
        self._dtype: str | None = None
        self._sample_rate: int | None = None
        self._speakers: set[str] | None = None
        self._load_error: str | None = None
        # The model is not thread-safe; this also keeps a timed-out request's
        # thread from overlapping with the next one.
        self._infer_lock = threading.Lock()
        self.controls = VoiceControls(speed=True, pitch=False, expressiveness=False, streaming=False)

    # --- availability -------------------------------------------------------------

    def missing_files(self) -> list[str]:
        return [f for f in _REQUIRED_FILES if not (self.model_path / f).is_file()]

    def _model_config(self) -> dict[str, Any] | None:
        try:
            data: dict[str, Any] = json.loads((self.model_path / "config.json").read_text(encoding="utf-8"))
            return data
        except (OSError, ValueError):
            return None

    def _config_speakers(self) -> set[str]:
        cfg = self._model_config() or {}
        return {s.lower() for s in (cfg.get("talker_config", {}).get("spk_id") or {})}

    def model_type(self) -> str | None:
        cfg = self._model_config()
        return cfg.get("tts_model_type") if cfg else None

    def _missing_message(self) -> str:
        return (
            f"Speech model '{self.model_name}' is not downloaded. From the backend folder run "
            f"'{download_command(self.model_name)}', or set TTS_MODEL to a downloaded model."
        )

    def _availability_problem(self) -> str | None:
        import importlib.util

        if importlib.util.find_spec("qwen_tts") is None:
            return (
                "The qwen-tts package is not installed in this backend. TTS runs in the local backend "
                "only (see README: 'Text-to-speech'); install it with requirements-tts.txt."
            )
        if self.missing_files():
            return self._missing_message()
        kind = self.model_type()
        if kind != "custom_voice":
            return (
                f"Model '{self.model_name}' is a '{kind}' model. This provider supports Qwen3-TTS "
                "CustomVoice models (preset voices) only."
            )
        return None

    def voices(self) -> list[VoiceProfile]:
        speakers = self._speakers if self._speakers is not None else self._config_speakers()
        if not speakers:
            return []
        return [v for v in _ENGLISH_VOICES if v.provider_voice in speakers]

    async def status(self) -> TTSModelStatus:
        problem = await anyio.to_thread.run_sync(self._availability_problem)
        return TTSModelStatus(
            provider=self.name,
            model=self.model_name,
            model_available=problem is None,
            model_loaded=self._model is not None,
            device_requested=self.device_requested,
            device=self._device,
            dtype=self._dtype,
            native_sample_rate=self._sample_rate,
            message=self._load_error or problem,
            load_error=self._load_error,
        )

    # --- loading -------------------------------------------------------------------

    def _resolve_device(self) -> tuple[str, Any]:
        import torch

        if self.device_requested == "cuda" and not torch.cuda.is_available():
            raise TTSModelLoadError(
                "TTS_DEVICE=cuda but PyTorch cannot use a GPU (CPU-only build or no CUDA device). "
                "Install a CUDA build of PyTorch or set TTS_DEVICE=cpu."
            )
        device = "cuda" if self.device_requested in ("cuda", "auto") and torch.cuda.is_available() else "cpu"
        name = self.dtype_requested
        if name == "auto":
            # The weights are published in bfloat16. On CPUs with native BF16
            # (AVX512-BF16/AMX) it is ~2x faster than float32 and uses less RAM;
            # elsewhere BF16 is emulated and slow, so float32 is used.
            name = "bfloat16" if device == "cuda" or _cpu_has_bf16() else "float32"
        return device, getattr(torch, name)

    def _load_sync(self) -> tuple[Any, str, str, int, set[str]]:
        import numpy as np
        import torch

        os.environ["HF_HUB_OFFLINE"] = "1"  # never fetch anything while loading
        if self.cpu_threads:
            torch.set_num_threads(self.cpu_threads)
        _quiet_libraries()
        from qwen_tts import Qwen3TTSModel

        device, dtype = self._resolve_device()
        model = Qwen3TTSModel.from_pretrained(str(self.model_path), device_map=device, dtype=dtype)
        speakers = set(model.get_supported_speakers() or [])
        if device == "cuda":
            from app.tts.providers.qwen3_fast import install

            if install(model):
                self.controls = replace(self.controls, streaming=True)
        # Short warm-up so the first real request does not pay one-time costs.
        wavs, sr = model.generate_custom_voice(text="Hello.", language="english", speaker="aiden")
        if not len(wavs) or not np.isfinite(np.asarray(wavs[0])).all():
            raise RuntimeError("warm-up produced no audio")
        return model, device, str(dtype).replace("torch.", ""), int(sr), speakers

    async def ensure_ready(self) -> None:
        if self._model is not None:
            return
        async with self._load_lock:
            if self._model is not None:
                return
            problem = await anyio.to_thread.run_sync(self._availability_problem)
            if problem is not None:
                raise TTSModelNotAvailableError(problem, details={"model": self.model_name})
            try:
                import qwen_tts  # noqa: F401
            except ImportError:
                self._load_error = (
                    "The qwen-tts package is not installed. Run 'pip install -r requirements-tts.txt' "
                    "in the backend folder."
                )
                raise TTSModelLoadError(self._load_error) from None
            start = time.perf_counter()
            try:
                model, device, dtype, sr, speakers = await anyio.to_thread.run_sync(self._load_sync)
            except TTSModelLoadError as exc:
                self._load_error = exc.message
                raise
            except Exception as exc:  # noqa: BLE001
                self._load_error = f"Speech model failed to load: {type(exc).__name__}: {str(exc)[:200]}"
                logger.exception("TTS model load failed", extra={"model": self.model_name})
                raise TTSModelLoadError(self._load_error) from None
            self._model, self._device, self._dtype, self._sample_rate, self._speakers = (
                model, device, dtype, sr, speakers,
            )
            self._load_error = None
            logger.info(
                "TTS model loaded",
                extra={
                    "model": self.model_name,
                    "device": device,
                    "dtype": dtype,
                    "sample_rate": sr,
                    "wall_ms": round((time.perf_counter() - start) * 1000, 1),
                },
            )

    # --- synthesis -----------------------------------------------------------------

    @property
    def device(self) -> str | None:
        return self._device

    def synthesize_sync(self, text: str, options: SynthesisOptions) -> RawAudio:
        import numpy as np

        language = _LANGUAGES.get(options.language)
        if language is None:
            raise ValueError(f"unsupported language {options.language}")
        with self._infer_lock:
            stop = options.cancel_event
            if stop is not None and stop.is_set():
                raise TTSCancelledError("Speech generation was cancelled.")
            hooks = []
            pieces = None
            if stop is not None:
                # qwen-tts does not forward stopping criteria to generate(), so a
                # pre-forward hook on the talker stops the decoding loop within one
                # step (~1 frame of audio) once the listener interrupts.
                def _check(*_: object) -> None:
                    if stop.is_set():
                        raise _Interrupted

                hooks.append(self._model.model.talker.register_forward_pre_hook(_check))
            if options.on_audio is not None and self.controls.streaming:
                pieces = _Pieces(self._model, options.on_audio)
                hooks.append(self._model.model.talker.register_forward_hook(pieces.after_step))
            try:
                wavs, sr = self._model.generate_custom_voice(
                    text=text, language=language, speaker=options.voice.provider_voice
                )
            except _Interrupted:
                raise TTSCancelledError("Speech generation was cancelled.") from None
            finally:
                for hook in hooks:
                    hook.remove()
        samples = np.asarray(wavs[0], dtype=np.float32).reshape(-1)
        if pieces is not None:
            pieces.finish(samples)
        return RawAudio(samples=samples, sample_rate=int(sr))

    async def aclose(self) -> None:
        self._model = None
