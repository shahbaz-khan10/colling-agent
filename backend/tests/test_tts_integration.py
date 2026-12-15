"""Real Qwen3-TTS model (marker `tts`). Skipped when qwen-tts or the model is missing.

Slow on CPU (tens of seconds). Checks that real audio is produced and that
the Phase 3 speech recogniser can understand it. That is an intelligibility
check, not a measurement of how natural or human-like the voice sounds.
"""

from __future__ import annotations

import io
import wave
from pathlib import Path

import pytest

from app.core.config import get_settings
from app.stt.providers.base import TranscriptionOptions
from app.stt.runtime import create_stt_provider
from app.tts.runtime import build_tts_runtime
from app.tts.service import SynthesisRequest

pytestmark = [pytest.mark.tts, pytest.mark.anyio]

TEXT = "Would you prefer the black model or the silver one?"


@pytest.fixture(scope="module")
def runtime():  # type: ignore[no-untyped-def]
    pytest.importorskip("qwen_tts")
    rt = build_tts_runtime(get_settings())
    if rt.provider.missing_files():  # type: ignore[attr-defined]
        pytest.skip(f"TTS model '{get_settings().tts_model}' is not downloaded")
    return rt


async def test_real_synthesis_is_intelligible(runtime, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    outcome = await runtime.service.synthesize(SynthesisRequest(text=TEXT, voice="aiden"))
    with wave.open(io.BytesIO(outcome.audio.data)) as w:
        assert w.getnframes() / w.getframerate() > 1.5
    assert outcome.device in ("cpu", "cuda")

    stt = create_stt_provider(get_settings())
    if stt.resolve_model_path() is None:  # type: ignore[attr-defined]
        pytest.skip("STT model not downloaded; cannot check intelligibility")
    path = tmp_path / "out.wav"
    path.write_bytes(outcome.audio.data)
    heard = (await stt.transcribe(path, TranscriptionOptions("en", 5, True))).text.lower()
    for word in ("prefer", "black", "silver"):
        assert word in heard, heard


async def test_voices_come_from_the_loaded_model(runtime) -> None:  # type: ignore[no-untyped-def]
    await runtime.provider.ensure_ready()
    assert {v.id for v in runtime.service.voices()} == {"aiden", "ryan"}
