"""Turns frame-level speech probabilities into "customer started / finished speaking".

All timing is measured in audio time (frames received), not wall-clock time,
so behaviour does not depend on network jitter and tests are deterministic.

Rules:
- Speech starts only after `min_speech_ms` of speech-like frames, so clicks,
  coughs and short noises are ignored. The frames before that (`pre_roll_ms`)
  are kept, so the first syllable is not cut off.
- A turn ends only after `end_silence_ms` of continuous silence. Shorter
  pauses (breathing, "hmm", thinking) stay inside the same utterance.
- Hysteresis: a frame must reach `threshold` to count as speech, and must drop
  below `neg_threshold` to count as silence; values between keep the current state.
- `strict` mode (used while the AI is talking) needs a higher probability and
  longer speech before it reports a start, to resist echo and noise.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Literal

import numpy as np

from app.realtime.vad import FRAME_MS


@dataclass(frozen=True)
class EndpointConfig:
    threshold: float = 0.5
    neg_threshold: float = 0.35
    min_speech_ms: int = 250
    end_silence_ms: int = 800
    pre_roll_ms: int = 300
    max_utterance_s: float = 30.0
    strict_threshold: float = 0.6
    strict_min_speech_ms: int = 300
    trailing_keep_ms: int = 200  # silence kept after the last word


@dataclass(frozen=True)
class Utterance:
    audio: np.ndarray  # float32, 16 kHz
    speech_ms: int  # time spent above the silence threshold
    duration_ms: int
    reason: Literal["silence", "max_length"]


@dataclass(frozen=True)
class SpeechStarted:
    pass


@dataclass(frozen=True)
class SpeechEnded:
    utterance: Utterance


EndpointEvent = SpeechStarted | SpeechEnded


class Endpointer:
    def __init__(self, config: EndpointConfig) -> None:
        self.config = config
        self.strict = False
        self.reset()

    def reset(self) -> None:
        cfg = self.config
        self._pre: deque[np.ndarray] = deque(maxlen=max(1, cfg.pre_roll_ms // FRAME_MS))
        self._candidate: list[np.ndarray] = []
        self._candidate_ms = 0
        self._frames: list[np.ndarray] = []
        self._silence_ms = 0
        self._speech_ms = 0
        self.in_speech = False

    @property
    def silence_ms(self) -> int:
        """Silence so far inside the current utterance (0 when not in speech)."""
        return self._silence_ms if self.in_speech else 0

    def process(self, frame: np.ndarray, prob: float) -> EndpointEvent | None:
        cfg = self.config
        if not self.in_speech:
            start_threshold = cfg.strict_threshold if self.strict else cfg.threshold
            min_ms = cfg.strict_min_speech_ms if self.strict else cfg.min_speech_ms
            if prob >= start_threshold:
                self._candidate.append(frame)
                self._candidate_ms += FRAME_MS
                if self._candidate_ms >= min_ms:
                    self._frames = [*self._pre, *self._candidate]
                    self._speech_ms = self._candidate_ms
                    self._silence_ms = 0
                    self._candidate, self._candidate_ms = [], 0
                    self._pre.clear()
                    self.in_speech = True
                    return SpeechStarted()
            elif prob < cfg.neg_threshold:
                # Too short to be speech: becomes context for a later start.
                self._pre.extend(self._candidate)
                self._candidate, self._candidate_ms = [], 0
                self._pre.append(frame)
            elif self._candidate:
                self._candidate.append(frame)
            else:
                self._pre.append(frame)
            return None

        self._frames.append(frame)
        if prob < cfg.neg_threshold:
            self._silence_ms += FRAME_MS
        else:
            self._silence_ms = 0
            self._speech_ms += FRAME_MS
        duration_ms = len(self._frames) * FRAME_MS
        if self._silence_ms >= cfg.end_silence_ms:
            drop = max(0, (self._silence_ms - cfg.trailing_keep_ms) // FRAME_MS)
            return self._finish("silence", drop)
        if duration_ms >= cfg.max_utterance_s * 1000:
            return self._finish("max_length", 0)
        return None

    def _finish(self, reason: Literal["silence", "max_length"], drop_frames: int) -> SpeechEnded:
        frames = self._frames[: len(self._frames) - drop_frames] if drop_frames else self._frames
        audio = np.concatenate(frames) if frames else np.zeros(0, dtype=np.float32)
        utt = Utterance(
            audio=audio.astype(np.float32, copy=False),
            speech_ms=self._speech_ms,
            duration_ms=len(frames) * FRAME_MS,
            reason=reason,
        )
        strict = self.strict
        self.reset()
        self.strict = strict
        return SpeechEnded(utt)


# Words that rarely end a finished sentence. If the transcript ends with one,
# the customer probably paused mid-thought, so the agent waits a little longer.
_DANGLING = {
    "and", "but", "or", "so", "because", "cause", "if", "then", "that", "which", "who",
    "the", "a", "an", "my", "your", "our", "their", "his", "her", "its", "this", "these", "those",
    "to", "for", "of", "with", "about", "from", "in", "on", "at", "by", "like", "than", "as",
    "um", "uh", "erm", "hmm", "i", "i'm", "we", "you", "is", "are", "was", "it's", "maybe",
    "also", "just", "actually", "basically", "well",
}


def looks_incomplete(text: str) -> bool:
    """True when the transcript looks like the customer stopped mid-sentence."""
    t = text.strip()
    if not t:
        return False
    if t.endswith(("...", "…", ",", "-", "–", "—")):
        return True
    words = t.rstrip(".?!").split()
    if not words:
        return False
    if t.endswith("?"):  # a question is a finished turn even if it ends oddly
        return False
    return words[-1].lower().strip("\"'") in _DANGLING
