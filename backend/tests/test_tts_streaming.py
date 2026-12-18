"""Speech in pieces: the customer hears the start while the rest is being generated."""

from __future__ import annotations

import asyncio
import io
import wave
from collections.abc import AsyncGenerator
from typing import Any

import numpy as np
import pytest

from app.core.config import get_settings
from app.realtime.ports import SpokenAudio
from app.tts import audio as audio_ops
from app.tts.providers.base import CancellationToken, TTSCancelledError
from app.tts.service import SynthesisRequest, TTSService
from tests.realtime_fakes import FakeBrain, FakeSpeaker, Harness, engine_config, silence, speech
from tests.tts_fakes import BrokenAudioProvider, FakeTTSProvider, StreamingTTSProvider

pytestmark = pytest.mark.anyio

TEXT = SynthesisRequest(text="The earbuds cost seventy nine dollars.")


def service(provider: Any, **settings: Any) -> TTSService:
    return TTSService(provider, get_settings().model_copy(update={"tts_sample_rate": 0, "tts_default_speed": 1.0, **settings}))


async def collect(tts: TTSService, req: SynthesisRequest = TEXT) -> list[Any]:
    return [p async for p in tts.stream(req, cancel=CancellationToken())]


def samples(data: bytes) -> np.ndarray:
    with wave.open(io.BytesIO(data)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32767


async def test_pieces_make_up_exactly_the_whole_speech() -> None:
    whole = (await service(FakeTTSProvider(seconds_per_chunk=2)).synthesize(TEXT)).audio
    provider = StreamingTTSProvider(seconds_per_chunk=2)
    pieces = await collect(service(provider))
    assert len(pieces) > 3
    joined = np.concatenate([samples(p.data) for p in pieces])
    expected = samples(whole.data)
    # Only the silence after the last word may differ; everything else is the same.
    assert -1200 <= joined.size - expected.size <= 0.4 * 24_000
    n = min(joined.size, expected.size) - 240  # (the fade-out)
    assert np.abs(joined[:n] - expected[:n]).max() < 0.01  # no sample lost, doubled or faded at a join
    # Phone calls are sent in frames of 20 ms: a piece must not end inside one.
    assert all(samples(p.data).size % 480 == 0 for p in pieces[:-1])


def test_speech_is_cut_where_it_is_quiet() -> None:
    x = np.full(24_000, 0.5, dtype=np.float32)
    x[19_000:19_500] = 0.0
    assert audio_ops.quiet_cut(x, 24_000) == 19_200
    assert audio_ops.quiet_cut(x[:100], 24_000) == 0


@pytest.mark.parametrize(
    ("provider", "settings", "req"),
    [
        (FakeTTSProvider(), {}, TEXT),
        (StreamingTTSProvider(), {"tts_streaming": False}, TEXT),
        (StreamingTTSProvider(), {}, SynthesisRequest(text="Hello.", speed=1.2)),
    ],
)
async def test_one_piece_when_streaming_is_not_possible(provider: Any, settings: dict[str, Any], req: SynthesisRequest) -> None:
    assert len(await collect(service(provider, **settings), req)) == 1


async def test_leaving_early_stops_the_model_and_frees_it() -> None:
    provider = StreamingTTSProvider(seconds_per_chunk=20)
    tts = service(provider)
    stream = tts.stream(TEXT, cancel=CancellationToken())
    await anext(stream)
    await stream.aclose()
    assert len(await asyncio.wait_for(collect(tts), timeout=10)) > 3
    assert provider.pieces < 80  # the first text was not finished


async def test_errors_reach_the_caller() -> None:
    class Failing(StreamingTTSProvider):
        def synthesize_sync(self, text: str, options: Any) -> Any:
            raise RuntimeError("out of memory")

    with pytest.raises(Exception, match="Speech generation failed"):
        await collect(service(Failing()))
    with pytest.raises(Exception, match="no usable audio"):
        await collect(service(BrokenAudioProvider()))


class PieceSpeaker(FakeSpeaker):
    async def stream(self, text: str, cancel: CancellationToken) -> AsyncGenerator[SpokenAudio]:
        for _ in range(3):
            if cancel.cancelled:
                raise TTSCancelledError("cancelled")
            yield await self.speak(text, cancel)


async def test_a_reply_in_pieces_stays_one_sentence_in_memory() -> None:
    brain = FakeBrain(lambda text, history: "We have two models. Both are black.")
    speaker = PieceSpeaker(duration_s=0.3)
    h = Harness(brain=brain, speaker=speaker, config=engine_config(stream_speech=True))
    await h.start()
    await h.feed(silence(200) + speech(800) + silence(500))
    await h.wait_for("turn_metrics")
    assert [m["text"] for m in h.of("audio")] == ["We have two models.", "", "", "Both are black.", "", ""]
    completed = [e for e in h.events.events if e.event_type == "tts_completed"]
    assert completed[0].data["sentences"] == 2


async def test_interrupting_a_piece_remembers_the_sentence_once() -> None:
    brain = FakeBrain(lambda text, history: "We have two models. Both are black.")
    h = Harness(brain=brain, speaker=PieceSpeaker(duration_s=1.0), config=engine_config(stream_speech=True), auto_ack=False)
    await h.start()
    await h.feed(silence(200) + speech(800) + silence(500))
    await h.wait_for("ai_reply")
    await h.settle(0.1)
    for audio in h.of("audio")[:2]:
        h.session.handle_client_event({"type": "playback", "event": "started", "seq": audio["seq"]})
    await h.feed(speech(800))
    await h.wait_for("stop_playback")
    await h.settle(0.1)
    assert brain.interruptions == ["We have two models."]
