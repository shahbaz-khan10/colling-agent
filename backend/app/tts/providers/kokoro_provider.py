"""Kokoro-82M (ONNX, CPU): the voice for calls in Roman Urdu.

Qwen3-TTS has English voices only; it reads Roman Urdu like English words ("Kya aap" came
back from Whisper as "Curve"). Kokoro has Hindi voices, and spoken Hindi and Urdu share their
sounds: given Devanagari with the Urdu sounds marked (q, kh, gh, z, f), it speaks Urdu with a
local accent. app.tts.urdu_speech turns the Roman Urdu into that; English words stay English.

Runs on the CPU (~1.5 s a sentence, 0.25x real time), so the GPU keeps its memory for the
speech recogniser and the other TTS. Apache-2.0 licensed model (hexgrad/Kokoro-82M);
files: kokoro-v1.0.onnx and voices-v1.0.bin from the kokoro-onnx releases.
"""

from __future__ import annotations

import logging
import re
import threading
from pathlib import Path
from typing import Any

import anyio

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
from app.tts.urdu_speech import to_speech

MODEL_FILE, VOICES_FILE = "kokoro-v1.0.onnx", "voices-v1.0.bin"
SAMPLE_RATE = 24_000
_VOICES = {
    "hm_omega": ("Omar (Urdu, male)", "male"),
    "hm_psi": ("Saad (Urdu, male)", "male"),
    "hf_alpha": ("Sana (Urdu, female)", "female"),
    "hf_beta": ("Hina (Urdu, female)", "female"),
}
_SWITCH = re.compile(r"\((?:en|hi)\)")  # espeak marks where it changed language
# English words in an Urdu sentence are expected: espeak warns about each language switch.
logging.getLogger("phonemizer").setLevel(logging.ERROR)


class KokoroUrduProvider(TTSProvider):
    name = "kokoro"
    controls = VoiceControls(speed=False, pitch=False, expressiveness=False, streaming=False)

    def __init__(self, *, model_dir: Path, cpu_threads: int = 0) -> None:
        self.model_name = "Kokoro-82M"
        self.device = "cpu"
        self.model_dir = model_dir
        self.cpu_threads = cpu_threads
        self._kokoro: Any = None
        self._load_error: str | None = None
        self._lock = threading.Lock()

    def _problem(self) -> str | None:
        missing = [f for f in (MODEL_FILE, VOICES_FILE) if not (self.model_dir / f).is_file()]
        if missing:
            return f"Kokoro files not found in {self.model_dir}: {', '.join(missing)}."
        try:
            import kokoro_onnx  # noqa: F401
        except ImportError:
            return "The kokoro-onnx package is not installed (pip install -r requirements-tts.txt)."
        return None

    def available(self) -> bool:
        return self._problem() is None

    async def status(self) -> TTSModelStatus:
        problem = await anyio.to_thread.run_sync(self._problem)
        return TTSModelStatus(
            provider=self.name,
            model=self.model_name,
            model_available=problem is None,
            model_loaded=self._kokoro is not None,
            device_requested="cpu",
            device="cpu" if self._kokoro is not None else None,
            dtype="float32",
            native_sample_rate=SAMPLE_RATE,
            message=self._load_error or problem,
            load_error=self._load_error,
        )

    def voices(self) -> list[VoiceProfile]:
        return [
            VoiceProfile(id=vid, label=label, provider_voice=vid, language="ur", accent="unspecified", gender=gender,
                         description="Kokoro Hindi voice, given Urdu words with their Urdu sounds")
            for vid, (label, gender) in _VOICES.items()
        ]

    def _load(self) -> Any:
        with self._lock:
            if self._kokoro is None:
                if (problem := self._problem()) is not None:
                    raise TTSModelNotAvailableError(problem)
                try:
                    import onnxruntime as ort
                    from kokoro_onnx import Kokoro

                    opts = ort.SessionOptions()
                    if self.cpu_threads:
                        opts.intra_op_num_threads = self.cpu_threads
                    session = ort.InferenceSession(
                        str(self.model_dir / MODEL_FILE), sess_options=opts, providers=["CPUExecutionProvider"]
                    )
                    self._kokoro = Kokoro.from_session(session, str(self.model_dir / VOICES_FILE))
                except Exception as exc:  # noqa: BLE001
                    self._load_error = f"Kokoro could not be loaded: {type(exc).__name__}: {exc}"
                    raise TTSModelLoadError(self._load_error) from exc
            return self._kokoro

    async def ensure_ready(self) -> None:
        await anyio.to_thread.run_sync(self._load)

    def phonemes(self, text: str) -> str:
        kokoro = self._load()
        return _SWITCH.sub("", kokoro.tokenizer.phonemize(to_speech(text), "hi")).strip()

    def synthesize_sync(self, text: str, options: SynthesisOptions) -> RawAudio:
        if options.cancel_event is not None and options.cancel_event.is_set():
            raise TTSCancelledError("Speech was cancelled.")
        kokoro = self._load()
        phonemes = self.phonemes(text)
        if not phonemes:
            return RawAudio(samples=_silence(), sample_rate=SAMPLE_RATE)
        samples, rate = kokoro.create(phonemes, voice=options.voice.provider_voice, speed=1.0, lang="hi", is_phonemes=True)
        return RawAudio(samples=samples.astype("float32"), sample_rate=rate)


def _silence() -> Any:
    import numpy as np

    return np.zeros(SAMPLE_RATE // 10, dtype="float32")
