"""Audio post-processing and encoding (no model)."""

from __future__ import annotations

import io
import wave

import numpy as np
import pytest

from app.tts.audio import (
    InvalidAudioSettingsError,
    change_speed,
    encode,
    resample,
    silence,
    to_pcm16,
    trim_and_fade,
)
from app.tts.service import chunk_text

SR = 24_000


def _tone(seconds: float, sr: int = SR) -> np.ndarray:
    t = np.arange(int(seconds * sr), dtype=np.float32) / sr
    return (0.5 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def test_trim_removes_long_silence_and_fades_edges() -> None:
    x = np.concatenate([silence(1.0, SR), _tone(1.0), silence(1.0, SR)])
    y = trim_and_fade(x, SR)
    assert 1.0 <= y.size / SR <= 1.2  # tone + ~50 ms margin each side
    assert abs(y[0]) < 1e-6 and abs(y[-1]) < 1e-6  # no click at the edges


def test_trim_of_empty_audio() -> None:
    assert trim_and_fade(np.zeros(0, dtype=np.float32), SR).size == 0


@pytest.mark.parametrize("speed", [0.8, 1.25])
def test_speed_changes_duration_not_sample_rate(speed: float) -> None:
    x = _tone(2.0)
    y = change_speed(x, SR, speed)
    assert y.size / SR == pytest.approx(2.0 / speed, rel=0.05)


def test_speed_one_is_untouched() -> None:
    x = _tone(0.5)
    assert change_speed(x, SR, 1.0) is x


def test_resample() -> None:
    y = resample(_tone(1.0), SR, 8000)
    assert y.size == pytest.approx(8000, rel=0.02)


def test_pcm16_clips_and_is_little_endian() -> None:
    data = to_pcm16(np.array([0.0, 1.0, -1.0, 2.0], dtype=np.float32))
    assert np.frombuffer(data, "<i2").tolist() == [0, 32767, -32767, 32767]


def test_encode_wav_is_valid() -> None:
    out = encode(_tone(1.5), SR, "wav")
    assert out.mime_type == "audio/wav" and out.duration_s == pytest.approx(1.5)
    with wave.open(io.BytesIO(out.data)) as w:
        assert w.getframerate() == SR and w.getnchannels() == 1 and w.getsampwidth() == 2
        assert w.getnframes() == int(1.5 * SR)


def test_encode_mp3_is_decodable() -> None:
    import av

    out = encode(_tone(1.0), SR, "mp3")
    assert out.mime_type == "audio/mpeg"
    assert out.data[:3] == b"ID3" or out.data[0] == 0xFF  # ID3 tag or MPEG frame sync
    with av.open(io.BytesIO(out.data)) as c:
        decoded = sum(f.samples for f in c.decode(audio=0)) / SR
    assert decoded == pytest.approx(1.0, abs=0.1)


def test_encode_pcm_size() -> None:
    out = encode(_tone(1.0, 8000), 8000, "pcm")
    assert out.mime_type == "audio/L16" and len(out.data) == 8000 * 2


def test_encode_rejects_unknown_format() -> None:
    with pytest.raises(InvalidAudioSettingsError):
        encode(_tone(0.1), SR, "ogg")


def test_chunking_keeps_sentences_whole() -> None:
    text = "First sentence here. Second one is here too! Third? Fourth sentence ends it."
    assert chunk_text(text, 40) == ["First sentence here.", "Second one is here too! Third?", "Fourth sentence ends it."]
    assert chunk_text(text, 500) == [text]


def test_chunking_splits_a_very_long_sentence_between_words() -> None:
    sentence = " ".join(["word"] * 50) + "."
    chunks = chunk_text(sentence, 60)
    assert all(len(c) <= 60 for c in chunks) and " ".join(chunks) == sentence
