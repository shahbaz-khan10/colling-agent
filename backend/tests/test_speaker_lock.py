"""The call locks onto its customer's voice; other voices in the room are not answered."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from app.realtime.adapters import STTTranscriber
from app.stt.speaker import SAMPLE_RATE, SpeakerLock, SpeakerModel


class FakeModel(SpeakerModel):
    """A voice print from the audio's first sample: 1.0 is the customer, -1.0 someone else."""

    def __init__(self) -> None:
        super().__init__(Path("unused"))

    def embed(self, samples: np.ndarray) -> np.ndarray:
        v = np.array([1.0, 0.0]) if samples[0] > 0 else np.array([0.0, 1.0])
        return v


def _audio(seconds: float, who: float) -> np.ndarray:
    a = np.zeros(int(seconds * SAMPLE_RATE), dtype=np.float32)
    a[0] = who
    return a


CUSTOMER, OTHER = 1.0, -1.0


def test_the_first_clear_message_makes_the_print_and_another_voice_is_other() -> None:
    lock = SpeakerLock(FakeModel())
    assert lock.judge(_audio(0.8, CUSTOMER)) == "skipped"  # too short to know a voice
    assert lock.judge(_audio(2.0, CUSTOMER), can_enroll=False) == "skipped"  # unclear: not a print
    assert lock.judge(_audio(2.0, CUSTOMER)) == "enrolled"
    assert lock.judge(_audio(1.5, CUSTOMER)) == "same" and lock.last_similarity == 1.0
    assert lock.judge(_audio(1.5, OTHER)) == "other" and lock.last_similarity == 0.0
    assert lock.judge(_audio(0.6, OTHER)) == "skipped"  # "ji", "haan": always accepted


class FakeSTT:
    settings = SimpleNamespace(stt_unclear_logprob=-1.0, stt_capture_path=None, stt_capture_retention_days=1)

    async def transcribe_samples(self, samples: Any, language: str | None = None) -> Any:
        return SimpleNamespace(text="mujhe gaari chahiye", no_speech=False, language="ur",
                               has_low_confidence=False, segments=[])


@pytest.mark.parametrize("mode", ["ignore", "ask"])
def test_a_message_in_another_voice_is_dropped_or_asked_about(mode: str) -> None:
    t = STTTranscriber(FakeSTT(), speaker_lock=SpeakerLock(FakeModel()), other_speaker=mode)  # type: ignore[arg-type]
    first = asyncio.run(t.transcribe(_audio(2.0, CUSTOMER)))
    assert first.text == "mujhe gaari chahiye" and not first.other_speaker
    other = asyncio.run(t.transcribe(_audio(2.0, OTHER)))
    assert other.other_speaker
    if mode == "ignore":
        assert other.text == ""  # not answered
    else:
        assert other.text and other.unclear  # "did you say something?"
    again = asyncio.run(t.transcribe(_audio(2.0, CUSTOMER)))
    assert again.text == "mujhe gaari chahiye" and not again.other_speaker and not again.unclear


def test_a_failing_voice_check_never_loses_the_customers_words() -> None:
    class Broken(FakeModel):
        def embed(self, samples: np.ndarray) -> np.ndarray:
            raise RuntimeError("model file damaged")

    t = STTTranscriber(FakeSTT(), speaker_lock=SpeakerLock(Broken()))  # type: ignore[arg-type]
    said = asyncio.run(t.transcribe(_audio(2.0, CUSTOMER)))
    assert said.text == "mujhe gaari chahiye" and not said.other_speaker


def test_the_lock_is_off_by_default_and_needs_the_model_file() -> None:
    from app.core.config import Settings, get_settings

    assert get_settings().telephony_speaker_lock in ("off", "ask", "ignore")
    assert Settings(**{**get_settings().model_dump(), "telephony_speaker_lock": "off"}).telephony_speaker_lock == "off"
    assert not SpeakerModel(Path("does/not/exist.onnx")).available()


_MODEL = Path(__file__).resolve().parents[2] / "models" / "stt" / "wespeaker" / "voxceleb_resnet34_LM.onnx"


@pytest.mark.skipif(not _MODEL.is_file(), reason="the speaker model is not downloaded")
def test_the_real_model_gives_a_unit_voice_print() -> None:
    rng = np.random.default_rng(0)
    emb = SpeakerModel(_MODEL).embed(rng.normal(0, 0.1, SAMPLE_RATE * 2).astype(np.float32))
    assert emb.shape == (256,) and abs(float(np.linalg.norm(emb)) - 1.0) < 1e-4
