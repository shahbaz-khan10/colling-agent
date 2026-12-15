"""Upload storage and audio validation (no model, no database)."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.stt.audio import (
    AudioTooLargeError,
    AudioTooLongError,
    EmptyAudioError,
    InvalidAudioError,
    UnsupportedAudioFormatError,
    decode_pcm16k,
    probe_audio,
    sniff_format,
    store_upload,
    temp_root,
)
from tests.stt_fakes import make_wav

pytestmark = pytest.mark.anyio


def _reader(data: bytes):  # type: ignore[no-untyped-def]
    pos = 0

    async def read(n: int) -> bytes:
        nonlocal pos
        chunk = data[pos : pos + n]
        pos += len(chunk)
        return chunk

    return read


@pytest.mark.parametrize(
    ("head", "expected"),
    [
        (b"RIFF\x00\x00\x00\x00WAVEfmt ", "wav"),
        (b"fLaC\x00\x00\x00\x22", "flac"),
        (b"OggS\x00\x02\x00\x00", "ogg"),
        (b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81", "webm"),
        (b"\x00\x00\x00\x20ftypM4A ", "m4a"),
        (b"ID3\x04\x00\x00\x00\x00", "mp3"),
        (b"\xff\xfb\x90\x64\x00\x00", "mp3"),
        (b"MZ\x90\x00\x03\x00\x00\x00", None),  # Windows executable
        (b"%PDF-1.7\n", None),
        (b"#!/bin/sh\nrm -rf /", None),
        (b"", None),
    ],
)
def test_sniff_format(head: bytes, expected: str | None) -> None:
    assert sniff_format(head) == expected


def _leftovers() -> set[Path]:
    return set(temp_root().iterdir())


async def test_store_upload_writes_then_deletes_temp_file() -> None:
    before = _leftovers()
    data = make_wav(0.5)
    async with store_upload(_reader(data), filename="clip.wav", max_bytes=10_000_000) as stored:
        assert stored.path.read_bytes() == data
        assert stored.detected_format == "wav" and stored.size_bytes == len(data)
        assert stored.path.parent == temp_root()
    assert not stored.path.exists()
    assert _leftovers() == before


async def test_store_upload_deletes_temp_file_when_caller_fails() -> None:
    before = _leftovers()
    with pytest.raises(RuntimeError):
        async with store_upload(_reader(make_wav(0.2)), filename="a.wav", max_bytes=10_000_000) as stored:
            path = stored.path
            raise RuntimeError("boom")
    assert not path.exists()
    assert _leftovers() == before


@pytest.mark.parametrize("name", ["virus.exe", "notes.txt", "song.mid", "clip.mov.sh"])
async def test_store_upload_rejects_unsupported_extension(name: str) -> None:
    before = _leftovers()
    with pytest.raises(UnsupportedAudioFormatError):
        async with store_upload(_reader(make_wav(0.2)), filename=name, max_bytes=10_000_000):
            pass
    assert _leftovers() == before


async def test_store_upload_rejects_non_audio_content_with_audio_extension() -> None:
    before = _leftovers()
    with pytest.raises(UnsupportedAudioFormatError):
        async with store_upload(_reader(b"MZ" + b"\x00" * 500), filename="fake.mp3", max_bytes=10_000_000):
            pass
    assert _leftovers() == before


async def test_store_upload_rejects_empty_file() -> None:
    with pytest.raises(EmptyAudioError):
        async with store_upload(_reader(b""), filename="empty.wav", max_bytes=1000):
            pass


async def test_store_upload_stops_reading_at_size_limit() -> None:
    before = _leftovers()
    reads = 0
    big = make_wav(1.0)

    async def read(n: int) -> bytes:
        nonlocal reads
        reads += 1
        return big[:n]  # endless stream

    with pytest.raises(AudioTooLargeError):
        async with store_upload(read, filename="big.wav", max_bytes=len(big) * 3):
            pass
    assert reads <= 4  # stopped promptly instead of consuming the whole stream
    assert _leftovers() == before


async def test_store_upload_accepts_missing_filename_when_content_is_audio() -> None:
    async with store_upload(_reader(make_wav(0.2)), filename=None, max_bytes=10_000_000) as stored:
        assert stored.detected_format == "wav"


def test_probe_valid_wav(tmp_path: Path) -> None:
    path = tmp_path / "a.wav"
    path.write_bytes(make_wav(2.0, rate=8000))
    info = probe_audio(path, max_duration_s=60)
    assert info.duration_s == pytest.approx(2.0, abs=0.05)
    assert info.sample_rate == 8000 and info.channels == 1


def test_probe_corrupted_audio(tmp_path: Path) -> None:
    path = tmp_path / "bad.mp3"
    path.write_bytes(b"ID3\x04\x00\x00\x00\x00\x00\x00" + bytes(range(256)) * 20)
    with pytest.raises((InvalidAudioError, EmptyAudioError)):
        probe_audio(path, max_duration_s=60)


def test_probe_truncated_wav_header(tmp_path: Path) -> None:
    path = tmp_path / "trunc.wav"
    path.write_bytes(make_wav(1.0)[:30])
    with pytest.raises((InvalidAudioError, EmptyAudioError)):
        probe_audio(path, max_duration_s=60)


def test_probe_wav_without_samples(tmp_path: Path) -> None:
    path = tmp_path / "silent.wav"
    path.write_bytes(make_wav(0.0))
    with pytest.raises((EmptyAudioError, InvalidAudioError)):
        probe_audio(path, max_duration_s=60)


def test_probe_rejects_audio_over_duration_limit(tmp_path: Path) -> None:
    path = tmp_path / "long.wav"
    path.write_bytes(make_wav(3.0, rate=8000))
    with pytest.raises(AudioTooLongError):
        probe_audio(path, max_duration_s=2)


def test_decode_resamples_to_16k_mono_float(tmp_path: Path) -> None:
    path = tmp_path / "a.wav"
    path.write_bytes(make_wav(1.0, rate=8000))
    samples = decode_pcm16k(path, max_duration_s=60)
    assert samples.dtype.name == "float32"
    assert abs(samples.size - 16_000) < 400
    assert float(abs(samples).max()) <= 1.0


def test_decode_enforces_duration_limit(tmp_path: Path) -> None:
    path = tmp_path / "a.wav"
    path.write_bytes(make_wav(4.0, rate=8000))
    with pytest.raises(AudioTooLongError):
        decode_pcm16k(path, max_duration_s=2)


def test_decode_corrupted(tmp_path: Path) -> None:
    path = tmp_path / "bad.wav"
    path.write_bytes(b"RIFF\x00\x00\x00\x00WAVE" + b"\xde\xad" * 50)
    with pytest.raises((InvalidAudioError, EmptyAudioError)):
        decode_pcm16k(path, max_duration_s=60)
