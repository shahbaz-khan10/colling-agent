"""Real faster-whisper model (marker `stt`). Skipped when STT_MODEL is not downloaded.

Uses an English sentence spoken by a speech synthesizer if one is available
(Windows SAPI); this checks the pipeline end to end, not real-world accuracy
on phone calls, accents or noisy audio.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app.core.config import get_settings
from app.stt.providers.base import TranscriptionOptions
from app.stt.runtime import create_stt_provider
from tests.stt_fakes import make_wav

pytestmark = [pytest.mark.stt, pytest.mark.anyio]

SENTENCE = "Hello, I am calling about the wireless headphones you ordered last week."


@pytest.fixture(scope="module")
def provider():  # type: ignore[no-untyped-def]
    p = create_stt_provider(get_settings())
    if p.resolve_model_path() is None:  # type: ignore[attr-defined]
        pytest.skip(f"speech model '{get_settings().stt_model}' is not downloaded")
    return p


def _spoken_wav(tmp_path: Path) -> Path:
    path = tmp_path / "speech.wav"
    if sys.platform != "win32" or shutil.which("powershell") is None:
        pytest.skip("no speech synthesizer available to create test audio")
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        f"$s.SetOutputToWaveFile('{path}');$s.Speak('{SENTENCE}');$s.Dispose()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True, timeout=60)
    return path


async def test_transcribes_spoken_english(provider, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    path = _spoken_wav(tmp_path)
    result = await provider.transcribe(path, TranscriptionOptions("en", 5, True))
    words = result.text.lower()
    for word in ("calling", "wireless", "headphones", "ordered", "last week"):
        assert word in words, result.text
    assert result.segments and result.segments[0].start >= 0
    assert result.audio_duration_s and result.audio_duration_s > 2


async def test_language_detection(provider, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    result = await provider.transcribe(_spoken_wav(tmp_path), TranscriptionOptions(None, 5, True))
    assert result.language == "en"


async def test_pure_tone_yields_little_or_no_text(provider, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "tone.wav"
    path.write_bytes(make_wav(3.0))
    result = await provider.transcribe(path, TranscriptionOptions("en", 5, True))
    # With VAD on, a tone has no speech; the model must not invent a sentence.
    assert len(result.text.split()) <= 3, result.text
