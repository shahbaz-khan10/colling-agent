"""T06: what speech recognition must never pass on as something the customer said."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.realtime.adapters import unclear_result
from app.realtime.ports import Transcript
from app.stt.providers.faster_whisper_provider import _clean, _garbage, _invented
from tests.realtime_fakes import FakeBrain, FakeTranscriber, Harness, engine_config, silence, speech
from tests.stt_eval.wer import wer

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("heard", "kept"),
    [
        # A real call produced hundreds of underscores after the customer's words.
        ("Do you have infillati because I'm interested about the price of " + "_" * 300,
         "Do you have infillati because I'm interested about the price of"),
        ("________", ""),
        ("What is the price?", "What is the price?"),
        ("Hmm... okay.", "Hmm... okay."),
    ],
)
def test_runs_of_one_symbol_are_removed_and_the_words_kept(heard: str, kept: str) -> None:
    assert _clean(heard) == kept


@pytest.mark.parametrize(
    ("text", "ratio", "garbage"),
    [
        ("...", None, True),
        ("aaaaaaaa", None, True),
        ("the price the price the price the price the price", 3.1, True),  # looping
        ("What is the price?", 1.1, False),
        ("Yes.", None, False),
    ],
)
def test_text_no_person_said_is_recognised(text: str, ratio: float | None, garbage: bool) -> None:
    assert _garbage(text, ratio) is garbage


def test_invented_subtitle_lines_are_still_caught() -> None:
    assert _invented("Thank you for watching!")
    assert not _invented("Thank you, I am interested.")


def _result(*segments: tuple[float, float, float]) -> SimpleNamespace:
    return SimpleNamespace(segments=[SimpleNamespace(start=a, end=b, avg_logprob=lp) for a, b, lp in segments])


def test_a_guess_is_unclear_and_a_confident_answer_is_not() -> None:
    assert unclear_result(_result((0, 1.2, -1.4)), -1.0)
    assert not unclear_result(_result((0, 1.2, -0.3)), -1.0)
    # Weighted by length: a long sure part outweighs a short unsure word.
    assert not unclear_result(_result((0, 2.0, -0.3), (2.0, 2.3, -1.8)), -1.0)
    assert not unclear_result(_result(), -1.0)


async def test_unclear_speech_is_not_answered_but_the_customer_is_asked_to_repeat() -> None:
    transcriber = FakeTranscriber([Transcript("Do you have one, Derek?", unclear=True), "Honda car?"])
    brain = FakeBrain(lambda text, history: "Yes, we have Honda cars.")
    h = Harness(transcriber=transcriber, brain=brain, config=engine_config(clarify_unclear=True))
    await h.start()
    await h.feed(speech(600) + silence(400))
    await h.wait_for("state", state="listening", previous="ai_speaking")
    assert " ".join(m["text"] for m in h.of("audio")) == "Sorry, I didn't catch that clearly. Could you say it again?"
    assert brain.calls == []  # the guess never reached the AI, and nothing was saved
    assert "unclear_speech" in h.events.types()
    await h.feed(speech(600, seed=3) + silence(400))
    reply = await h.wait_for("ai_reply")
    assert reply["text"] == "Yes, we have Honda cars." and brain.calls[0][0] == "Honda car?"


async def test_the_customer_is_asked_only_once_in_a_row() -> None:
    unsure = Transcript("Stop following me.", unclear=True)
    transcriber = FakeTranscriber([unsure, unsure])
    brain = FakeBrain(lambda text, history: "Sorry, could you tell me more?")
    h = Harness(transcriber=transcriber, brain=brain, config=engine_config(clarify_unclear=True))
    await h.start()
    await h.feed(speech(600) + silence(400))
    await h.wait_for("state", state="listening", previous="ai_speaking")
    await h.feed(speech(600, seed=4) + silence(400))
    await h.wait_for("ai_reply")  # the second unclear try is answered, never a loop
    assert brain.calls == [("Stop following me.", None)]


async def test_clarifying_can_be_switched_off() -> None:
    transcriber = FakeTranscriber([Transcript("Honda car?", unclear=True)])
    h = Harness(transcriber=transcriber, config=engine_config(clarify_unclear=False))
    await h.start()
    await h.feed(speech(600) + silence(400))
    await h.wait_for("ai_reply")


@pytest.mark.parametrize(
    ("ref", "hyp", "errors"),
    [("Honda car?", "Do you have one, Derek?", 5), ("Stop calling me.", "stop calling me", 0),
     ("I am interested.", "I'm interested", 0), ("", "Thank you.", 2)],
)
def test_word_error_rate(ref: str, hyp: str, errors: int) -> None:
    assert wer(ref, hyp)[0] == errors


# --- recording needs explicit consent (security) --------------------------------------------


def test_recording_is_off_by_default_and_needs_consent(tmp_path: Path) -> None:
    from app.core.config import Settings

    assert Settings().stt_capture_path is None
    assert Settings(stt_capture_dir=str(tmp_path)).stt_capture_path is None  # folder alone: still off
    assert Settings(stt_capture_dir=str(tmp_path), stt_capture_consent=True).stt_capture_path == tmp_path.resolve()


def test_recordings_never_go_into_the_web_frontend() -> None:
    from app.core.config import _REPO_ROOT, Settings

    s = Settings(stt_capture_dir=str(_REPO_ROOT / "frontend" / "public" / "rec"), stt_capture_consent=True)
    assert s.stt_capture_path is None


def test_retention_is_opt_in_and_only_removes_old_recordings(tmp_path: Path) -> None:
    import os
    import time

    from app.realtime.adapters import expire_captures

    old, new, other = tmp_path / "a.wav", tmp_path / "b.wav", tmp_path / "notes.txt"
    for f in (old, new, other):
        f.write_text("x")
    long_ago = time.time() - 40 * 86_400
    os.utime(old, (long_ago, long_ago))
    os.utime(other, (long_ago, long_ago))
    assert expire_captures(tmp_path, 0) == 0 and old.exists()  # 0 = keep everything
    assert expire_captures(tmp_path, 30) == 1
    assert not old.exists() and new.exists() and other.exists()


async def test_nothing_is_saved_without_consent(tmp_path: Path) -> None:
    import numpy as np

    from app.core.config import Settings
    from app.realtime.adapters import STTTranscriber
    from app.stt.providers.base import TranscriptionResult

    class _Stt:
        settings = Settings(stt_capture_dir=str(tmp_path))  # no consent

        async def transcribe_samples(self, samples: Any, language: Any = None) -> TranscriptionResult:
            return TranscriptionResult(text="Yes.", segments=(), language="en", language_probability=1.0, audio_duration_s=0.5, speech_duration_s=0.5, model="m", device="cpu", compute_type="int8")

    await STTTranscriber(_Stt()).transcribe(np.zeros(1600, dtype=np.float32))  # type: ignore[arg-type]
    assert list(tmp_path.iterdir()) == []
