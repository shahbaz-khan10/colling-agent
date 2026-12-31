"""Who is speaking: the customer, or someone in the room with them (a TV, another person).

Each call locks onto its customer: the first clear message makes a voice print (a 256-number
speaker embedding from WeSpeaker ResNet34, CC-BY-4.0, run on the CPU with onnxruntime), and every
later message is compared with it. A message from another voice can then be ignored, or the
customer asked whether they said something.

Nothing is stored: the print lives in the call's memory only and is gone when the call ends.

Limits, measured: on clean synthetic voices at 8 kHz one speaker's messages score 0.70-0.85
against each other and different speakers 0.18-0.50; on a real call over a weak Bluetooth mic
the customer's own messages scored only 0.47-0.67. So the line between "same" and "other" is
narrow on a poor line: the default threshold (0.40) favours never refusing the customer, and
the "ask" mode asks instead of ignoring. Short messages ("ji", "haan") carry too little voice
to judge and are always accepted.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np

logger = logging.getLogger("app.stt")

SAMPLE_RATE = 16_000
Verdict = Literal["enrolled", "same", "other", "skipped"]


class SpeakerModel:
    """The embedding model, loaded on first use and shared by all calls."""

    def __init__(self, model_path: Path) -> None:
        self.model_path = model_path
        self._session: Any = None
        self._lock = threading.Lock()

    def available(self) -> bool:
        return self.model_path.is_file()

    def _load(self) -> Any:
        with self._lock:
            if self._session is None:
                import onnxruntime as ort

                options = ort.SessionOptions()
                options.intra_op_num_threads = 2  # small and quick: leave the CPU to the rest of the call
                self._session = ort.InferenceSession(str(self.model_path), options, providers=["CPUExecutionProvider"])
            return self._session

    def embed(self, samples: np.ndarray) -> np.ndarray:
        """Unit-length voice print of 16 kHz mono float samples."""
        import torch
        import torchaudio.compliance.kaldi as kaldi

        wave = torch.from_numpy(np.ascontiguousarray(samples, dtype=np.float32)).unsqueeze(0) * 32768
        feats = kaldi.fbank(wave, num_mel_bins=80, frame_length=25, frame_shift=10, dither=0.0,
                            sample_frequency=SAMPLE_RATE).numpy()
        feats = feats - feats.mean(axis=0)  # the model was trained with mean-normalised features
        emb = self._load().run(None, {"feats": feats[None].astype(np.float32)})[0][0]
        return emb / (np.linalg.norm(emb) or 1.0)


@dataclass
class SpeakerLock:
    """One call's customer voice. `judge` each message's audio."""

    model: SpeakerModel
    threshold: float = 0.40
    min_enroll_s: float = 1.5  # enough voice for a print
    min_check_s: float = 1.0  # shorter messages are accepted unjudged
    print_: np.ndarray | None = field(default=None, repr=False)
    last_similarity: float | None = None

    def judge(self, samples: np.ndarray, *, can_enroll: bool = True) -> Verdict:
        seconds = len(samples) / SAMPLE_RATE
        self.last_similarity = None
        if self.print_ is None:
            if not can_enroll or seconds < self.min_enroll_s:
                return "skipped"
            self.print_ = self.model.embed(samples)
            return "enrolled"
        if seconds < self.min_check_s:
            return "skipped"
        emb = self.model.embed(samples)
        similarity = float(emb @ self.print_)
        self.last_similarity = round(similarity, 3)
        if similarity < self.threshold:
            return "other"
        # The customer again: the print learns their voice a little more (a phone line changes).
        mixed = 0.8 * self.print_ + 0.2 * emb
        self.print_ = mixed / (np.linalg.norm(mixed) or 1.0)
        return "same"
