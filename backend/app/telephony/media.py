"""The live, two-way audio of one phone call.

Every provider delivers the caller's voice as 16 kHz PCM (what the speech
recogniser uses) and takes speech at any rate. Each provider converts at most
once, directly to the format its connection needs."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Callable
from typing import Any

import numpy as np


class MediaClosedError(Exception):
    """The audio connection is gone (the caller hung up, or the provider failed)."""


class MediaStream(ABC):
    def __init__(self) -> None:
        # Called with a mark's name when playback has reached it.
        self.on_mark: Callable[[str], None] = lambda name: None

    @abstractmethod
    def frames(self) -> AsyncIterator[bytes]:
        """The caller's voice, 16-bit mono PCM at 16 kHz, as it arrives. Ends with the connection."""

    @abstractmethod
    async def play(self, samples: np.ndarray, sample_rate: int, *, start: str, end: str) -> None:
        """Queue speech. `on_mark` gets `start` / `end` when it starts / has finished playing."""

    @abstractmethod
    async def clear(self) -> None:
        """Stop talking now: drop everything queued but not yet heard."""

    @abstractmethod
    async def close(self) -> None: ...


# --- G.711 mu-law (Twilio) -----------------------------------------------------------

_BIAS, _CLIP = 0x84, 32635


def _decode_table() -> Any:
    code = ~np.arange(256, dtype=np.int32) & 0xFF
    magnitude = ((((code & 0x0F) << 3) + _BIAS) << ((code >> 4) & 7)) - _BIAS
    return np.where(code & 0x80, -magnitude, magnitude).astype(np.int16)


_ULAW_TO_PCM = _decode_table()


def ulaw_decode(data: bytes) -> np.ndarray:
    return _ULAW_TO_PCM[np.frombuffer(data, dtype=np.uint8)]


def ulaw_encode(pcm: np.ndarray) -> bytes:
    x = pcm.astype(np.int32)
    sign = np.where(x < 0, 0x80, 0)
    x = np.minimum(np.abs(x), _CLIP) + _BIAS
    exponent = np.floor(np.log2(x)).astype(np.int32) - 7
    mantissa = (x >> (exponent + 3)) & 0x0F
    return (~(sign | (exponent << 4) | mantissa) & 0xFF).astype(np.uint8).tobytes()


class StreamResampler:
    """Resamples a continuous stream in small pieces without clicks at the edges."""

    def __init__(self, in_rate: int, out_rate: int) -> None:
        import av

        self._av = av
        self._rate = in_rate
        self._resampler = av.AudioResampler(format="s16", layout="mono", rate=out_rate)

    def feed(self, pcm: np.ndarray) -> bytes:
        frame = self._av.AudioFrame.from_ndarray(pcm.astype(np.int16).reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = self._rate
        return b"".join(f.to_ndarray().astype("<i2").tobytes() for f in self._resampler.resample(frame))
