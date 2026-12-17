"""Turn-taking, interruption and error handling of the voice engine, with
synthetic audio and scripted STT / AI / TTS. These prove the conversation
logic, not recognition or voice quality."""

from __future__ import annotations

import asyncio

import numpy as np
import pytest

from app.realtime.endpointing import EndpointConfig, Endpointer, SpeechEnded, SpeechStarted, looks_incomplete
from app.realtime.engine import State
from app.stt.providers.base import STTTranscriptionError
from tests.realtime_fakes import (
    FakeBrain,
    FakeSpeaker,
    FakeTranscriber,
    Harness,
    engine_config,
    silence,
    speech,
)

pytestmark = pytest.mark.anyio


def _assert_never_spoke_over_customer(h: Harness) -> None:
    """No AI audio may be sent while the customer is speaking."""
    state = "idle"
    for msg in h.received:
        if msg["type"] == "state":
            state = msg["state"]
        if msg["type"] == "audio":
            assert state in ("processing", "ai_speaking"), f"audio sent while {state}"


# --- 1. a complete sentence -------------------------------------------------------------


async def test_complete_sentence_gets_one_spoken_reply() -> None:
    h = Harness()
    await h.start()
    await h.feed(silence(200) + speech(800) + silence(500))
    reply = await h.wait_for("ai_reply")
    assert reply["text"].startswith("Sure.")
    await h.wait_for("state", state="listening", previous="ai_speaking")
    assert h.brain.calls == [("Hello, do you sell wireless headphones?", None)]
    assert len(h.transcriber.calls) == 1
    assert [m["text"] for m in h.of("audio")] == ["Sure.", "We have two models.", "Which colour do you like?"]
    assert h.states == ["listening", "customer_speaking", "processing", "ai_speaking", "listening"]
    logged = h.events.types()
    for event in (
        "customer_speech_started",
        "customer_speech_ended",
        "stt_completed",
        "ai_response_received",
        "tts_started",
        "tts_completed",
    ):
        assert event in logged
    metrics = h.of("turn_metrics")[0]
    assert metrics["response_ms"] is not None and metrics["from_last_word_ms"] > metrics["response_ms"]
    _assert_never_spoke_over_customer(h)


async def test_audio_starts_with_the_first_syllable() -> None:
    """Pre-roll keeps the audio from before speech was confirmed."""
    h = Harness()
    await h.start()
    await h.feed(silence(300) + speech(640) + silence(500))
    await h.wait_for("transcript")
    samples = h.transcriber.calls[0]
    assert samples >= 16 * 640  # all of the speech is there
    assert samples <= 16 * (96 + 640 + 200 + 64)  # pre-roll + speech + kept trailing silence


# --- 2. a brief pause inside the sentence -------------------------------------------------


async def test_brief_pause_does_not_end_the_turn() -> None:
    h = Harness()
    await h.start()
    # 192 ms pause < 320 ms end-of-speech silence: one utterance.
    await h.feed(speech(500) + silence(192) + speech(500, seed=1) + silence(500))
    await h.wait_for("ai_reply")
    assert len(h.transcriber.calls) == 1
    assert h.transcriber.calls[0] >= 16 * (500 + 192 + 500)
    assert len(h.of("speech_started")) == 1
    _assert_never_spoke_over_customer(h)


async def test_no_reply_while_the_customer_is_still_talking() -> None:
    h = Harness()
    await h.start()
    await h.feed(speech(3000), pace_s=0.002)
    await h.settle(0.2)
    assert h.session.state is State.CUSTOMER_SPEAKING
    assert h.transcriber.calls == [] and h.brain.calls == []
    assert "audio" not in h.types()


# --- 3. a question --------------------------------------------------------------------------


async def test_question_is_answered_without_waiting_for_more() -> None:
    h = Harness(transcriber=FakeTranscriber(["Do you have them in black?"]))
    await h.start()
    await h.feed(speech(600) + silence(500))
    await h.wait_for("ai_reply")
    assert h.brain.calls[0][0] == "Do you have them in black?"
    assert "waiting_for_more" not in h.types()


# --- 4. a slow speaker --------------------------------------------------------------------


async def test_slow_speaker_with_long_pauses_stays_one_turn() -> None:
    h = Harness()
    await h.start()
    slow = speech(400) + silence(288) + speech(400, seed=2) + silence(288) + speech(400, seed=3)
    await h.feed(slow + silence(500))
    await h.wait_for("ai_reply")
    assert len(h.transcriber.calls) == 1
    assert len(h.of("speech_started")) == 1


async def test_unfinished_sentence_waits_and_joins_the_rest() -> None:
    transcriber = FakeTranscriber(["I'm looking for headphones with", "I'm looking for headphones with a long battery life."])
    h = Harness(transcriber=transcriber)
    await h.start()
    await h.feed(speech(600) + silence(400))
    await h.wait_for("waiting_for_more")
    assert h.brain.calls == []
    assert h.session.state is State.LISTENING
    # The customer continues within the wait.
    await h.feed(silence(160) + speech(600, seed=4) + silence(400))
    await h.wait_for("ai_reply")
    assert h.brain.calls == [("I'm looking for headphones with a long battery life.", None)]
    # The second transcription covered both parts of the message.
    assert transcriber.calls[1] > transcriber.calls[0] + 16 * 600


async def test_unfinished_sentence_is_answered_if_nothing_follows() -> None:
    transcriber = FakeTranscriber(["So I was thinking about the"])
    h = Harness(transcriber=transcriber)
    await h.start()
    await h.feed(speech(600) + silence(400))
    await h.wait_for("waiting_for_more")
    await h.feed(silence(600))  # longer than incomplete_wait_ms (480)
    await h.wait_for("ai_reply")
    assert h.brain.calls == [("So I was thinking about the", None)]
    assert len(transcriber.calls) == 1  # not transcribed twice


def test_incomplete_sentence_heuristic() -> None:
    assert looks_incomplete("I want the one with")
    assert looks_incomplete("My budget is, um")
    assert looks_incomplete("Well, I was going to say...")
    assert not looks_incomplete("I want the black one.")
    assert not looks_incomplete("Can you tell me more about it?")
    assert not looks_incomplete("")


async def test_customer_resuming_before_reply_withdraws_the_half_turn() -> None:
    """Customer pauses past the end-of-speech silence, then keeps talking while
    the reply is being prepared: the agent must not answer the first half."""
    transcriber = FakeTranscriber(["I need headphones.", "I need headphones. Actually, earbuds for the gym."])
    speaker = FakeSpeaker(delay_s=0.3)
    h = Harness(transcriber=transcriber, speaker=speaker)
    await h.start()
    await h.feed(speech(600) + silence(400))
    await h.wait_for("ai_reply")  # reply exists, speech not generated yet
    assert h.session.state is State.PROCESSING
    await h.feed(speech(600, seed=5) + silence(400))
    await h.wait_for("ai_reply", turn=2)
    await h.wait_for("state", state="listening", previous="ai_speaking")
    first_turn_audio = [m for m in h.of("audio") if m["turn"] == 1]
    assert first_turn_audio == []
    assert h.brain.calls[-1][0] == "I need headphones. Actually, earbuds for the gym."
    # Memory holds only the joined message, not the withdrawn half.
    (memory,) = h.brain.memory.values()
    assert [m.user for m in memory] == ["I need headphones. Actually, earbuds for the gym."]
    assert "turn_withdrawn" in h.events.types()
    assert h.of("turn_withdrawn")[0]["turn"] == 1
    _assert_never_spoke_over_customer(h)


# --- 5 & 6. barge-in -------------------------------------------------------------------------


async def test_customer_interrupts_and_ai_stops_at_once() -> None:
    speaker = FakeSpeaker(delay_s=0.15, duration_s=2.0)
    transcriber = FakeTranscriber(["Tell me about your headphones.", "Wait, how much is it?"])
    brain = FakeBrain(lambda t, h: "We have two models. Both have noise cancelling. The pro has longer battery life." if not h else "The pro is 99 dollars.")
    h = Harness(transcriber=transcriber, speaker=speaker, brain=brain, auto_ack=False)
    await h.start()
    await h.feed(speech(600) + silence(400))
    first = await h.wait_for("audio")
    h.session.handle_client_event({"type": "playback", "event": "started", "seq": first["seq"]})
    assert h.session.state is State.AI_SPEAKING
    # Customer talks over the AI.
    await h.feed(speech(400, seed=6))
    stop = await h.wait_for("stop_playback")
    assert stop["reason"] == "barge_in"
    assert "interrupted" in h.states
    assert h.session.state is State.CUSTOMER_SPEAKING
    sent_before_stop = len(h.of("audio"))
    await h.settle(0.4)
    assert len(h.of("audio")) == sent_before_stop  # nothing more of the old reply
    assert speaker.cancelled  # generation of the next sentence was cancelled
    # The interruption is the next turn.
    await h.feed(silence(400))
    reply = await h.wait_for("ai_reply", turn=2)
    assert reply["text"] == "The pro is 99 dollars."
    assert brain.calls[1][0] == "Wait, how much is it?"
    # Memory keeps only what the customer actually heard.
    assert brain.interruptions == ["We have two models."]
    (memory,) = brain.memory.values()
    assert memory[0].assistant == "We have two models." and memory[0].meta["interrupted"]
    assert "ai_interrupted" in h.events.types()


async def test_echo_or_short_noise_does_not_interrupt() -> None:
    speaker = FakeSpeaker(duration_s=2.0)
    h = Harness(speaker=speaker, auto_ack=False)
    await h.start()
    await h.feed(speech(600) + silence(400))
    await h.wait_for("audio")
    # 96 ms of sound: enough to start a turn when listening, not to interrupt the AI.
    await h.feed(speech(96, seed=7) + silence(200))
    await h.settle(0.1)
    assert "stop_playback" not in h.types()
    assert h.session.state is State.AI_SPEAKING


# --- 7. memory ----------------------------------------------------------------------------------


async def test_ai_remembers_previous_answers() -> None:
    def reply(text: str, history: list) -> str:  # type: ignore[type-arg]
        if not history:
            return "Nice to meet you. What is your budget?"
        name = history[0].user.split()[-1].rstrip(".")
        return f"Thanks {name}. I will find something under that budget."

    transcriber = FakeTranscriber(["My name is Sara.", "About fifty dollars."])
    h = Harness(transcriber=transcriber, brain=FakeBrain(reply))
    await h.start()
    await h.feed(speech(600) + silence(400))
    first = await h.wait_for("ai_reply")
    await h.wait_for("state", state="listening", previous="ai_speaking")
    await h.feed(speech(600, seed=8) + silence(400))
    second = await h.wait_for("ai_reply", turn=2)
    assert second["text"] == "Thanks Sara. I will find something under that budget."
    # Both turns went to the same conversation.
    assert h.brain.calls[1][1] is not None
    assert str(h.brain.calls[1][1]) == first["conversation_id"]
    assert h.session.conversation_id is not None


# --- 8. STT error ------------------------------------------------------------------------------


async def test_stt_error_is_reported_and_conversation_continues() -> None:
    transcriber = FakeTranscriber([STTTranscriptionError("boom"), "Hello again."])
    h = Harness(transcriber=transcriber)
    await h.start()
    await h.feed(speech(600) + silence(400))
    err = await h.wait_for("error")
    assert err["code"] == "stt_transcription_failed" and err["recoverable"]
    await h.wait_for("state", state="listening", previous="ai_speaking")
    assert h.speaker.spoken == ["Sorry, I didn't catch that.", "Could you say it again?"]
    assert h.brain.calls == []
    # The next turn works normally.
    await h.feed(speech(600, seed=9) + silence(400))
    await h.wait_for("ai_reply", turn=2)


async def test_empty_transcript_is_ignored() -> None:
    h = Harness(transcriber=FakeTranscriber([""]))
    await h.start()
    await h.feed(speech(600) + silence(400))
    await h.wait_for("ignored")
    await h.wait_for("state", state="listening", previous="processing")
    assert h.brain.calls == [] and h.speaker.spoken == []


async def test_click_shorter_than_min_speech_is_not_a_turn() -> None:
    h = Harness()
    await h.start()
    await h.feed(speech(64) + silence(600))
    await h.settle()
    assert "speech_started" not in h.types() and h.transcriber.calls == []


# --- 9. slow AI ---------------------------------------------------------------------------------


async def test_ai_timeout_apologises_and_saves_nothing() -> None:
    brain = FakeBrain(delay_s=1.5)
    h = Harness(brain=brain, config=engine_config(response_timeout_s=0.3))
    await h.start()
    await h.feed(speech(600) + silence(400))
    err = await h.wait_for("error")
    assert err["code"] == "llm_timeout"
    await h.wait_for("state", state="listening", previous="ai_speaking")
    assert h.speaker.spoken[0] == "Sorry, I'm having a little trouble right now."
    await asyncio.sleep(1.5)
    assert all(not m for m in brain.memory.values())  # the late reply was never saved
    assert "ai_reply" not in h.types()


async def test_ai_error_is_reported() -> None:
    from app.ai.providers import LLMUnavailableError

    h = Harness(brain=FakeBrain(error=LLMUnavailableError("Cannot connect to Ollama.")))
    await h.start()
    await h.feed(speech(600) + silence(400))
    err = await h.wait_for("error")
    assert err["code"] == "llm_unavailable"
    await h.wait_for("state", state="listening", previous="ai_speaking")


# --- 10. silence -------------------------------------------------------------------------------


async def test_silent_customer_is_prompted_then_session_ends() -> None:
    h = Harness()
    await h.start()
    await h.feed(silence(1100))
    await h.wait_for("audio")
    assert h.speaker.spoken == ["Sorry, are you still there?"]
    await h.wait_for("state", state="listening", previous="ai_speaking")
    assert h.brain.calls == []  # a re-prompt is not a conversation turn
    await h.feed(silence(1100))
    ended = await h.wait_for("ended")
    assert ended["reason"] == "customer_silent"
    assert h.session.state is State.IDLE
    assert [e.data.get("action") for e in h.events.events if e.event_type == "customer_silent"] == ["reprompt", "end"]


async def test_customer_answering_the_reprompt_resets_the_count() -> None:
    h = Harness()
    await h.start()
    await h.feed(silence(1100))
    await h.wait_for("state", state="listening", previous="ai_speaking")
    await h.feed(speech(600) + silence(400))
    await h.wait_for("ai_reply")
    await h.wait_for("state", state="listening", previous="ai_speaking")
    await h.feed(silence(1100))
    await h.settle(0.2)
    assert "ended" not in h.types()


# --- other failures ----------------------------------------------------------------------------


async def test_tts_failure_falls_back_to_text() -> None:
    h = Harness(speaker=FakeSpeaker(error=RuntimeError("gpu on fire")))
    await h.start()
    await h.feed(speech(600) + silence(400))
    text = await h.wait_for("text_only")
    assert text["reason"] == "tts_failed" and "two models" in text["text"]
    await h.wait_for("state", state="listening", previous="processing")


async def test_tts_unavailable_gives_text_replies() -> None:
    h = Harness(speaker=FakeSpeaker(available=False))
    await h.start()
    assert h.of("ready")[0]["tts_available"] is False
    await h.feed(speech(600) + silence(400))
    await h.wait_for("text_only")
    await h.wait_for("state", state="listening", previous="processing")


async def test_unconfirmed_playback_does_not_block_the_conversation() -> None:
    h = Harness(speaker=FakeSpeaker(duration_s=0.1), auto_ack=False)
    await h.start()
    await h.feed(speech(600) + silence(400))
    await h.wait_for("state", state="listening", previous="ai_speaking", timeout=3)
    assert "playback_unconfirmed" in h.events.types()


async def test_playback_error_from_client_is_logged() -> None:
    h = Harness(speaker=FakeSpeaker(duration_s=0.1), auto_ack=False)
    await h.start()
    await h.feed(speech(600) + silence(400))
    audio = await h.wait_for("audio")
    await h.wait_for("tts_metrics" if False else "turn_metrics")
    for m in h.of("audio"):
        h.session.handle_client_event({"type": "playback", "event": "error", "seq": m["seq"], "error": "NotAllowedError"})
    await h.wait_for("state", state="listening", previous="ai_speaking")
    assert audio["seq"] == 1
    assert "playback_failed" in h.events.types()


async def test_bad_client_input_does_not_crash() -> None:
    h = Harness()
    await h.start()
    h.session.feed_audio(b"\x01\x02\x03")
    h.session.handle_client_event({"type": "dance"})
    h.session.handle_client_event({"type": "playback", "event": "ended", "seq": 999})
    h.drain()
    assert [m["code"] for m in h.of("error")] == ["invalid_audio", "unknown_event"]
    assert h.session.state is State.LISTENING
    await h.feed(speech(600) + silence(400))
    await h.wait_for("ai_reply")


async def test_unexpected_state_is_logged_not_raised() -> None:
    h = Harness()
    await h.start()
    h.session._on_speech_ended(  # speech end without a start
        __import__("app.realtime.endpointing", fromlist=["Utterance"]).Utterance(
            np.zeros(1600, dtype=np.float32), 100, 100, "silence"
        )
    )
    assert "unexpected_state" in h.events.types()
    assert h.session.state is State.LISTENING


async def test_stop_closes_the_session() -> None:
    h = Harness()
    await h.start()
    h.session.handle_client_event({"type": "stop"})
    ended = await h.wait_for("ended")
    assert ended["reason"] == "client_stopped"
    h.session.feed_audio(speech(600))  # ignored after the end
    assert "session_ended" in h.events.types()


async def test_events_never_contain_what_was_said() -> None:
    h = Harness(transcriber=FakeTranscriber(["My card number is 4111 1111 1111 1111."]))
    await h.start()
    await h.feed(speech(600) + silence(400))
    await h.wait_for("state", state="listening", previous="ai_speaking")
    dumped = repr([e.data for e in h.events.events])
    assert "4111" not in dumped and "two models" not in dumped


# --- endpointer unit tests ------------------------------------------------------------------


def _frames(pattern: list[tuple[float, int]]) -> list[tuple[np.ndarray, float]]:
    out = []
    for prob, count in pattern:
        for _ in range(count):
            out.append((np.full(512, 0.1 if prob > 0.5 else 0.0, dtype=np.float32), prob))
    return out


def test_endpointer_hysteresis_keeps_speech_through_uncertain_frames() -> None:
    ep = Endpointer(EndpointConfig(min_speech_ms=64, end_silence_ms=320))
    events = [ep.process(f, p) for f, p in _frames([(0.9, 5), (0.4, 20), (0.9, 3), (0.1, 10)])]
    assert sum(isinstance(e, SpeechStarted) for e in events) == 1
    ended = [e for e in events if isinstance(e, SpeechEnded)]
    assert len(ended) == 1 and ended[0].utterance.reason == "silence"


def test_endpointer_caps_utterance_length() -> None:
    ep = Endpointer(EndpointConfig(min_speech_ms=64, max_utterance_s=1.0))
    events = [ep.process(f, p) for f, p in _frames([(0.9, 40)])]
    ended = [e for e in events if isinstance(e, SpeechEnded)]
    assert ended and ended[0].utterance.reason == "max_length"


def test_endpointer_strict_mode_needs_longer_louder_speech() -> None:
    ep = Endpointer(EndpointConfig(min_speech_ms=64, strict_threshold=0.8, strict_min_speech_ms=256))
    ep.strict = True
    assert not any(isinstance(ep.process(f, p), SpeechStarted) for f, p in _frames([(0.7, 20)]))
    assert any(isinstance(ep.process(f, p), SpeechStarted) for f, p in _frames([(0.9, 8)]))


def test_a_long_first_sentence_is_started_early() -> None:
    from app.realtime.engine import speech_parts

    text = "I am an AI assistant for Demo Store, and I can answer questions about our products. Ask me."
    assert speech_parts(text) == [
        "I am an AI assistant for Demo Store,",
        "and I can answer questions about our products.",
        "Ask me.",
    ]
    assert speech_parts("Yes, we do. It is black.") == ["Yes, we do.", "It is black."]
    whole = "The professional camera set with the two lenses costs $1,299 in our store."
    assert speech_parts(whole) == [whole]  # never inside a number
