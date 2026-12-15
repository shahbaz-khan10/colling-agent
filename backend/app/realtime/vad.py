"""Voice activity detection: is the customer speaking in this 32 ms of audio?

Uses Silero VAD v6 (ONNX), the model that ships inside faster-whisper, so no
extra download is needed. One `SileroVAD` keeps the recurrent state of one
audio stream; the ONNX session itself is shared by all streams.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

import numpy as np

SAMPLE_RATE = 16_000
FRAME_SAMPLES = 512  # Silero's frame size at 16 kHz
FRAME_MS = FRAME_SAMPLES * 1000 // SAMPLE_RATE  # 32
_CONTEXT = 64  # samples of the previous frame the model sees


class SpeechDetector(Protocol):
    """Returns the probability (0..1) that a frame of FRAME_SAMPLES float32 samples is speech."""

    def __call__(self, frame: np.ndarray) -> float: ...

    def reset(self) -> None: ...


class VADUnavailableError(RuntimeError):
    pass


def default_model_path() -> Path:
    try:
        from faster_whisper.utils import get_assets_path
    except ImportError as exc:  # pragma: no cover - faster-whisper is a base requirement
        raise VADUnavailableError("faster-whisper is not installed, so Silero VAD is unavailable.") from exc
    return Path(get_assets_path()) / "silero_vad_v6.onnx"


class SileroModel:
    """The loaded ONNX model; thread-safe and shared between streams."""

    def __init__(self, path: Path | None = None) -> None:
        try:
            import onnxruntime
        except ImportError as exc:
            raise VADUnavailableError("onnxruntime is not installed, so Silero VAD is unavailable.") from exc
        path = path or default_model_path()
        if not path.is_file():
            raise VADUnavailableError(f"Silero VAD model not found at {path}.")
        opts = onnxruntime.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        opts.log_severity_level = 4
        self.path = path
        self.session: Any = onnxruntime.InferenceSession(
            str(path), providers=["CPUExecutionProvider"], sess_options=opts
        )

    def stream(self) -> SileroVAD:
        return SileroVAD(self)


class SileroVAD:
    """Streaming detector for one audio stream (keeps the model's LSTM state)."""

    def __init__(self, model: SileroModel) -> None:
        self._model = model
        self.reset()

    def reset(self) -> None:
        self._h = np.zeros((1, 1, 128), dtype=np.float32)
        self._c = np.zeros((1, 1, 128), dtype=np.float32)
        self._context = np.zeros(_CONTEXT, dtype=np.float32)

    def __call__(self, frame: np.ndarray) -> float:
        frame = np.asarray(frame, dtype=np.float32).reshape(-1)
        if frame.size != FRAME_SAMPLES:
            raise ValueError(f"VAD frames must have {FRAME_SAMPLES} samples, got {frame.size}")
        x = np.concatenate([self._context, frame])[None, :]
        out, self._h, self._c = self._model.session.run(None, {"input": x, "h": self._h, "c": self._c})
        self._context = frame[-_CONTEXT:]
        return float(np.asarray(out).reshape(-1)[0])


def pcm16_to_float(data: bytes) -> np.ndarray:
    return np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0
