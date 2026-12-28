"""Replies spoken sentence by sentence while the model is still writing them (`stream_reply`)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable

import pytest

from app.ai.services.conversation_service import TurnSupersededError
from app.realtime.engine import State
from app.realtime.ports import BrainReply
from tests.realtime_fakes import FakeBrain, FakeSpeaker, FakeTranscriber, Harness, _Stored, engine_config, silence, speech

pytestmark = pytest.mark.anyio


class StreamingBrain(FakeBrain):
    """Writes its reply one sentence at a time, `sentence_s` apart, then saves it."""

    def __init__(self, sentences: list[str], *, sentence_s: float = 0.25) -> None:
        super().__init__(lambda text, history: " ".join(sentences))
        self.sentences = sentences
        self.sentence_s = sentence_s
        self.saved_at: float | None = None

    async def reply_stream(
        self, text: str, conversation_id: uuid.UUID | None, before_commit: Callable[[], bool]
    ) -> AsyncIterator[str | BrainReply]:
        self.calls.append((text, conversation_id))
        for sentence in self.sentences:
            await asyncio.sleep(self.sentence_s)
            yield sentence
        if not before_commit():
            self.withdrawn += 1
            raise TurnSupersededError("withdrawn")
        cid = conversation_id or uuid.uuid4()
        stored = _Stored(uuid.uuid4(), text, uuid.uuid4(), " ".join(self.sentences))
        self.memory.setdefault(cid, []).append(stored)
        self.saved_at = asyncio.get_running_loop().time()
        yield BrainReply(cid, stored.user_id, stored.assistant_id, stored.assistant, "fake-model", 1.0)


def _index(h: Harness, kind: str) -> int:
    return next(i for i, m in enumerate(h.received) if m["type"] == kind)


async def test_first_sentence_is_spoken_before_the_reply_is_written() -> None:
    brain = StreamingBrain(["We have two models.", "Both cancel noise.", "Which colour do you like?"])
    h = Harness(brain=brain, config=engine_config(stream_reply=True, response_timeout_s=3.0))
    await h.start()
    await h.feed(speech(600) + silence(400))
    reply = await h.wait_for("ai_reply")
    await h.wait_for("state", state="listening", previous="ai_speaking")
    # The first sentence went out while the model was still writing the other two.
    assert _index(h, "audio") < _index(h, "ai_reply")
    assert reply["text"] == "We have two models. Both cancel noise. Which colour do you like?"
    assert [m["text"] for m in h.of("audio")] == ["We have two models.", "Both cancel noise.", "Which colour do you like?"]
    (memory,) = brain.memory.values()
    assert [m.assistant for m in memory] == [reply["text"]]
    assert "ai_response_received" in h.events.types()


async def test_interrupting_a_reply_still_being_written_keeps_only_what_was_heard() -> None:
    brain = StreamingBrain(["We have two models.", "Both cancel noise.", "The pro lasts longer."], sentence_s=0.3)
    speaker = FakeSpeaker(duration_s=2.0)
    h = Harness(brain=brain, speaker=speaker, config=engine_config(stream_reply=True, response_timeout_s=3.0), auto_ack=False)
    await h.start()
    await h.feed(speech(600) + silence(400))
    first = await h.wait_for("audio")
    h.session.handle_client_event({"type": "playback", "event": "started", "seq": first["seq"]})
    assert brain.saved_at is None  # still writing
    await h.feed(speech(400, seed=6))
    await h.wait_for("stop_playback")
    await h.settle(1.2)  # the model finishes and saves in the background
    assert brain.interruptions == ["We have two models."]
    (memory,) = brain.memory.values()
    assert memory[0].assistant == "We have two models." and memory[0].meta["interrupted"]


async def test_customer_talking_on_before_the_first_sentence_saves_nothing() -> None:
    transcriber = FakeTranscriber(["I need headphones.", "I need headphones. Actually, earbuds."])
    brain = StreamingBrain(["Sure.", "We have earbuds too."], sentence_s=0.5)
    h = Harness(transcriber=transcriber, brain=brain, config=engine_config(stream_reply=True, response_timeout_s=3.0))
    await h.start()
    await h.feed(speech(600) + silence(400))
    await h.settle(0.1)
    assert h.session.state is State.PROCESSING
    await h.feed(speech(600, seed=5) + silence(400))
    await h.wait_for("ai_reply")
    await h.wait_for("state", state="listening", previous="ai_speaking")
    await h.settle(0.6)
    assert [m["turn"] for m in h.of("audio")] and all(m["turn"] == 2 for m in h.of("audio"))
    (memory,) = brain.memory.values()
    assert [m.user for m in memory] == ["I need headphones. Actually, earbuds."]
    assert brain.withdrawn == 1


async def test_a_brain_without_streaming_still_answers() -> None:
    h = Harness(config=engine_config(stream_reply=True))
    await h.start()
    await h.feed(speech(800) + silence(500))
    reply = await h.wait_for("ai_reply")
    assert reply["text"].startswith("Sure.")
    await h.wait_for("state", state="listening", previous="ai_speaking")


async def test_a_short_reply_is_written_whole_before_the_voice_starts() -> None:
    # One GPU: the voice is not made while the model is still writing a short reply.
    brain = StreamingBrain(["We have two models.", "Which one do you like?"], sentence_s=0.2)
    h = Harness(brain=brain, config=engine_config(stream_reply=True, reply_gather_ms=1500, response_timeout_s=3.0))
    await h.start()
    await h.feed(speech(600) + silence(400))
    await h.wait_for("ai_reply")
    await h.wait_for("state", state="listening", previous="ai_speaking")
    assert _index(h, "ai_reply") < _index(h, "audio")  # the whole reply was written first
    assert [m["text"] for m in h.of("audio")] == ["We have two models.", "Which one do you like?"]


async def test_a_slow_reply_does_not_wait_longer_than_the_limit() -> None:
    brain = StreamingBrain(["We have two models.", "Both cancel noise.", "Which one do you like?"], sentence_s=0.6)
    h = Harness(brain=brain, config=engine_config(stream_reply=True, reply_gather_ms=300, response_timeout_s=3.0))
    await h.start()
    await h.feed(speech(600) + silence(400))
    await h.wait_for("ai_reply")
    await h.wait_for("state", state="listening", previous="ai_speaking")
    assert _index(h, "audio") < _index(h, "ai_reply")  # it spoke before the model had finished
    assert [m["text"] for m in h.of("audio")] == ["We have two models.", "Both cancel noise.", "Which one do you like?"]
