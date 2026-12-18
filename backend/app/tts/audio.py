"""Post-processing and encoding of synthesized audio.

Everything here runs in memory with PyAV (bundled FFmpeg) and numpy; no
temporary files are needed. Quality notes:
- Leading/trailing silence is trimmed and 10 ms fades are applied so clips do
  not start or end with a click.
- Speed changes use FFmpeg's `atempo` (tempo change with pitch kept). At
  1.0 the audio is untouched; other values add slight processing artefacts.
- Resampling (only when a different output rate is requested) uses FFmpeg's
  default resampler.
"""

from __future__ import annotations

import io
import wave
from dataclasses import dataclass
from typing import Any, Literal

from app.core.exceptions import AppError

AudioFormat = Literal["wav", "mp3", "pcm"]

MIME_TYPES: dict[str, str] = {
    "wav": "audio/wav",
    "mp3": "audio/mpeg",
    "pcm": "audio/L16",  # raw 16-bit little-endian mono; rate in the response
}

_SILENCE_DB = -45.0
_FADE_S = 0.010


class InvalidAudioSettingsError(AppError):
    status_code = 422
    code = "invalid_audio_settings"


@dataclass(frozen=True)
class EncodedAudio:
    data: bytes
    format: str
    mime_type: str
    sample_rate: int
    duration_s: float


def trim_and_fade(samples: Any, sample_rate: int, *, start: bool = True, end: bool = True) -> Any:
    """Without silence around the speech. `start` / `end`: for a piece of speech that goes on."""
    import numpy as np

    x = np.asarray(samples, dtype=np.float32).reshape(-1)
    if x.size == 0:
        return x
    threshold = 10 ** (_SILENCE_DB / 20) * max(float(np.abs(x).max()), 1e-6)
    loud = np.flatnonzero(np.abs(x) > threshold)
    if loud.size:
        pad = int(0.05 * sample_rate)  # keep 50 ms around speech
        x = x[max(0, loud[0] - pad) if start else 0 : min(x.size, loud[-1] + pad) if end else x.size]
    n = min(int(_FADE_S * sample_rate), x.size // 2)
    if n > 0:
        ramp = np.linspace(0.0, 1.0, n, dtype=np.float32)
        x = x.copy()
        if start:
            x[:n] *= ramp
        if end:
            x[-n:] *= ramp[::-1]
    return x


def quiet_cut(samples: Any, sample_rate: int, *, window_s: float = 0.3) -> int:
    """Where to cut speech that goes on: at the quietest moment near the end, so that the
    join cannot be heard, after a whole number of 20 ms frames (the unit of phone calls)."""
    import numpy as np

    frame = sample_rate // 50
    n = samples.size // frame
    first = max(1, n - int(window_s * 50))
    if n <= first:
        return int(n * frame)
    edge = frame // 4
    levels = [float(np.abs(samples[i * frame - edge : i * frame + edge]).max()) for i in range(first, n + 1)]
    return int((first + int(np.argmin(levels))) * frame)


def silence(seconds: float, sample_rate: int) -> Any:
    import numpy as np

    return np.zeros(int(seconds * sample_rate), dtype=np.float32)


def _filter(samples: Any, sample_rate: int, *, tempo: float | None, out_rate: int | None) -> tuple[Any, int]:
    """Run tempo and/or resampling through an FFmpeg filter graph."""
    import av
    import numpy as np

    graph = av.filter.Graph()
    src = graph.add_abuffer(format="flt", sample_rate=sample_rate, layout="mono")
    chain = [src]
    if tempo is not None:
        chain.append(graph.add("atempo", f"{tempo:.4f}"))
    if out_rate is not None:
        chain.append(graph.add("aresample", str(out_rate)))
    chain.append(graph.add("aformat", f"sample_fmts=flt:channel_layouts=mono:sample_rates={out_rate or sample_rate}"))
    sink = graph.add("abuffersink")
    chain.append(sink)
    for a, b in zip(chain, chain[1:], strict=False):
        a.link_to(b)
    graph.configure()

    frame = av.AudioFrame.from_ndarray(np.asarray(samples, dtype=np.float32).reshape(1, -1), format="flt", layout="mono")
    frame.sample_rate = sample_rate
    graph.push(frame)
    graph.push(None)
    out: list[Any] = []
    while True:
        try:
            f = graph.pull()
        except (av.error.EOFError, av.error.BlockingIOError):
            break
        out.append(f.to_ndarray().reshape(-1))
    result = np.concatenate(out).astype(np.float32) if out else np.zeros(0, dtype=np.float32)
    return result, out_rate or sample_rate


def change_speed(samples: Any, sample_rate: int, speed: float) -> Any:
    if abs(speed - 1.0) < 1e-3:
        return samples
    return _filter(samples, sample_rate, tempo=speed, out_rate=None)[0]


def resample(samples: Any, sample_rate: int, out_rate: int) -> Any:
    if out_rate == sample_rate:
        return samples
    return _filter(samples, sample_rate, tempo=None, out_rate=out_rate)[0]


def to_pcm16(samples: Any) -> bytes:
    import numpy as np

    x = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    return (x * 32767.0).astype("<i2").tobytes()


def _encode_mp3(samples: Any, sample_rate: int) -> bytes:
    import av
    import numpy as np

    buf = io.BytesIO()
    with av.open(buf, mode="w", format="mp3") as out:
        stream = out.add_stream("libmp3lame", rate=sample_rate)
        stream.codec_context.layout = "mono"
        stream.codec_context.bit_rate = 128_000
        frame_size = 1152
        x = np.asarray(samples, dtype=np.float32)
        pts = 0
        for i in range(0, x.size, frame_size):
            chunk = x[i : i + frame_size].reshape(1, -1)
            frame = av.AudioFrame.from_ndarray(chunk, format="flt", layout="mono")
            frame.sample_rate = sample_rate
            frame.pts = pts
            pts += chunk.shape[1]
            for packet in stream.encode(frame):
                out.mux(packet)
        for packet in stream.encode(None):
            out.mux(packet)
    return buf.getvalue()


def encode(samples: Any, sample_rate: int, fmt: str) -> EncodedAudio:
    import numpy as np

    x = np.asarray(samples, dtype=np.float32).reshape(-1)
    duration = round(x.size / sample_rate, 3) if sample_rate else 0.0
    if fmt == "wav":
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sample_rate)
            w.writeframes(to_pcm16(x))
        data = buf.getvalue()
    elif fmt == "pcm":
        data = to_pcm16(x)
    elif fmt == "mp3":
        if sample_rate not in (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000):
            raise InvalidAudioSettingsError(f"MP3 does not support a {sample_rate} Hz sample rate.")
        data = _encode_mp3(x, sample_rate)
    else:
        raise InvalidAudioSettingsError(f"Unsupported audio format '{fmt}'. Use wav, mp3 or pcm.")
    return EncodedAudio(data=data, format=fmt, mime_type=MIME_TYPES[fmt], sample_rate=sample_rate, duration_s=duration)
