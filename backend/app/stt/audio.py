"""Upload handling and audio validation.

Uploaded files are treated as untrusted data:
- the format is identified from the file's first bytes, not its name;
- the upload is streamed to a private temporary file with a hard size limit;
- the file is opened only by the audio decoder (PyAV/FFmpeg), never executed;
- every temporary file is deleted when the request finishes, even on errors.
"""

from __future__ import annotations

import itertools
import os
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.exceptions import AppError

_CHUNK = 1024 * 1024
TEMP_DIR_NAME = "sales-agent-stt"

# format id -> (label, extensions)
SUPPORTED_FORMATS: dict[str, tuple[str, tuple[str, ...]]] = {
    "wav": ("WAV", (".wav", ".wave")),
    "mp3": ("MP3", (".mp3",)),
    "m4a": ("M4A / AAC (MP4 audio)", (".m4a", ".mp4", ".aac")),
    "flac": ("FLAC", (".flac",)),
    "ogg": ("OGG (Vorbis / Opus)", (".ogg", ".oga", ".opus")),
    "webm": ("WebM (Opus)", (".webm",)),
}
_EXTENSIONS = {ext for _, exts in SUPPORTED_FORMATS.values() for ext in exts}


class UnsupportedAudioFormatError(AppError):
    status_code = 415
    code = "unsupported_audio_format"


class AudioTooLargeError(AppError):
    status_code = 413
    code = "audio_too_large"


class AudioTooLongError(AppError):
    status_code = 422
    code = "audio_too_long"


class InvalidAudioError(AppError):
    status_code = 422
    code = "invalid_audio"


class EmptyAudioError(AppError):
    status_code = 422
    code = "empty_audio"


def supported_formats_text() -> str:
    return ", ".join(label for label, _ in SUPPORTED_FORMATS.values())


def sniff_format(head: bytes) -> str | None:
    """Identify the container from its signature bytes."""
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "wav"
    if head[:4] == b"fLaC":
        return "flac"
    if head[:4] == b"OggS":
        return "ogg"
    if head[:4] == b"\x1a\x45\xdf\xa3":  # EBML (WebM / Matroska)
        return "webm"
    if len(head) >= 8 and head[4:8] == b"ftyp":
        return "m4a"
    if head[:3] == b"ID3":
        return "mp3"
    if len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0:
        # MPEG audio frame sync; ADTS AAC (0xFFF1/0xFFF9) also matches and decodes fine.
        return "mp3"
    return None


def temp_root() -> Path:
    root = Path(tempfile.gettempdir()) / TEMP_DIR_NAME
    root.mkdir(mode=0o700, exist_ok=True)
    return root


@dataclass(frozen=True)
class StoredUpload:
    path: Path
    size_bytes: int
    detected_format: str
    filename: str | None


@asynccontextmanager
async def store_upload(
    read: Callable[[int], Awaitable[bytes]],
    *,
    filename: str | None,
    max_bytes: int,
) -> AsyncIterator[StoredUpload]:
    """Copy an upload to a private temp file (size-limited) and delete it afterwards."""
    ext = Path(filename or "").suffix.lower()
    if ext and ext not in _EXTENSIONS:
        raise UnsupportedAudioFormatError(
            f"Files of type '{ext}' are not supported. Supported formats: {supported_formats_text()}."
        )
    fd, raw_path = tempfile.mkstemp(prefix="upload-", suffix=".bin", dir=temp_root())
    path = Path(raw_path)
    try:
        size = 0
        head = b""
        with os.fdopen(fd, "wb") as out:
            while chunk := await read(_CHUNK):
                size += len(chunk)
                if size > max_bytes:
                    raise AudioTooLargeError(
                        f"The file is larger than the {max_bytes / 1_048_576:g} MB limit.",
                        details={"max_bytes": max_bytes},
                    )
                if len(head) < 64:
                    head += chunk[: 64 - len(head)]
                out.write(chunk)
        if size == 0:
            raise EmptyAudioError("The uploaded file is empty.")
        detected = sniff_format(head)
        if detected is None:
            raise UnsupportedAudioFormatError(
                f"The file content is not a supported audio format. Supported formats: {supported_formats_text()}."
            )
        yield StoredUpload(path=path, size_bytes=size, detected_format=detected, filename=filename)
    finally:
        path.unlink(missing_ok=True)


SAMPLE_RATE = 16_000


def decode_pcm16k(path: Path, *, max_duration_s: float) -> "Any":
    """Decode the first audio track to 16 kHz mono float32 (what Whisper expects).

    Done here rather than inside faster-whisper so the decoder is under our
    control (faster-whisper 1.2.1 calls an `av.open` option removed in PyAV 16+).
    Memory is bounded by the duration limit (10 min ≈ 38 MB).
    """
    import av
    import numpy as np

    max_samples = int(max_duration_s * SAMPLE_RATE) + SAMPLE_RATE
    resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    chunks: list[Any] = []
    total = 0
    try:
        with av.open(str(path), mode="r") as container:
            stream = container.streams.audio[0]
            frames = container.decode(stream)
            for frame in itertools.chain(frames, [None]):
                for out in resampler.resample(frame):
                    arr = out.to_ndarray().reshape(-1)
                    total += arr.size
                    if total > max_samples:
                        raise AudioTooLongError(
                            f"The audio is longer than the {max_duration_s:g} second limit.",
                            details={"max_duration_s": max_duration_s},
                        )
                    chunks.append(arr)
    except AppError:
        raise
    except Exception:  # noqa: BLE001
        raise InvalidAudioError("The audio data could not be decoded. The file may be damaged.") from None
    if total == 0:
        raise EmptyAudioError("The file contains no audio samples.")
    return np.concatenate(chunks).astype(np.float32) / 32768.0


@dataclass(frozen=True)
class AudioInfo:
    duration_s: float
    codec: str | None
    sample_rate: int | None
    channels: int | None


def probe_audio(path: Path, *, max_duration_s: float) -> AudioInfo:
    """Check that the file decodes as audio and measure its duration.

    Uses the container's duration when it is present; otherwise (common for
    browser-recorded WebM) decodes and counts samples, stopping as soon as
    the limit is exceeded so very long files are not fully decoded.
    """
    import av

    try:
        container = av.open(str(path), mode="r")
    except Exception:  # noqa: BLE001 - any FFmpeg/OS error means unreadable
        raise InvalidAudioError("The file could not be read as audio. It may be damaged.") from None
    try:
        if not container.streams.audio:
            raise InvalidAudioError("The file contains no audio track.")
        stream = container.streams.audio[0]
        declared: float | None = None
        if stream.duration is not None and stream.time_base is not None:
            declared = float(stream.duration * stream.time_base)
        elif container.duration is not None:
            declared = container.duration / 1_000_000
        if declared is not None and declared > max_duration_s:
            raise AudioTooLongError(
                f"The audio is {declared:.0f} seconds long; the limit is {max_duration_s:g} seconds.",
                details={"max_duration_s": max_duration_s},
            )

        decoded = 0.0
        frames = 0
        try:
            for frame in container.decode(stream):
                frames += 1
                if frame.sample_rate:
                    decoded += frame.samples / frame.sample_rate
                if declared is not None and decoded >= 1.0:
                    break  # duration known and audio decodes: enough
                if decoded > max_duration_s:
                    raise AudioTooLongError(
                        f"The audio is longer than the {max_duration_s:g} second limit.",
                        details={"max_duration_s": max_duration_s},
                    )
        except AudioTooLongError:
            raise
        except Exception:  # noqa: BLE001
            raise InvalidAudioError("The audio data could not be decoded. The file may be damaged.") from None
        if frames == 0 or (declared is None and decoded == 0):
            raise EmptyAudioError("The file contains no audio samples.")
        duration = declared if declared is not None else decoded
        if duration <= 0.05:
            raise EmptyAudioError("The audio is too short to transcribe.")
        ctx = stream.codec_context
        return AudioInfo(
            duration_s=round(duration, 2),
            codec=ctx.name if ctx else None,
            sample_rate=ctx.sample_rate if ctx else None,
            channels=ctx.channels if ctx else None,
        )
    finally:
        container.close()
