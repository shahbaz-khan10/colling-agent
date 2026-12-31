"""One stretch of AI conversation on a phone call.

Connects the call's audio (`MediaStream`) to the Phase 5 `VoiceSession`, which
does all listening, turn-taking and answering. This module only translates:
caller audio in, speech out, playback marks back to the engine, and "stop
playback" when the customer interrupts.

A call can have several sessions (after a hold or a failed transfer); they
share one conversation, so nothing said earlier is forgotten."""

from __future__ import annotations

import asyncio
import base64
import io
import time
import uuid
import wave
from collections import OrderedDict
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any

import numpy as np

from app.ai.safety import split_sentences
from app.ai.services.conversation_store import AssistantReply, ConversationStore
from app.core.logging import get_logger
from app.realtime.adapters import ConversationBrain, TTSSpeaker
from app.realtime.engine import VoiceSession
from app.realtime.ports import BrainReply, SpokenAudio
from app.realtime.vad import SAMPLE_RATE
from app.sales.language import Language, conversation_language
from app.telephony.intents import Intent, accepts_person, detect
from app.telephony.media import MediaClosedError, MediaStream
from app.telephony.opening import CallOpening
from app.tts.providers.base import CancellationToken

logger = get_logger("app.telephony.session")

_GAP_S = 0.1  # longer than normal network jitter


class PhraseSpeaker:
    """The TTS speaker, remembering fixed phrases (greeting, re-prompts), so a
    caller does not wait in silence for words that are always the same."""

    _MAX = 100

    def __init__(self, speaker: TTSSpeaker, cache: OrderedDict[str, SpokenAudio], fixed: set[str]) -> None:
        self._speaker = speaker
        self._cache = cache
        self._fixed = fixed
        self.available = speaker.available

    async def speak(self, text: str, cancel: CancellationToken) -> SpokenAudio:
        key = self._key(text)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        audio = await self._speaker.speak(text, cancel)
        if text in self._fixed:
            self._cache[key] = audio
            while len(self._cache) > self._MAX:
                self._cache.popitem(last=False)
        return audio

    async def stream(self, text: str, cancel: CancellationToken) -> AsyncGenerator[SpokenAudio]:
        if self._key(text) in self._cache or text in self._fixed:
            yield await self.speak(text, cancel)
            return
        async with aclosing(self._speaker.stream(text, cancel)) as pieces:
            async for piece in pieces:
                yield piece

    def _key(self, text: str, language: str | None = None) -> str:
        key = getattr(self._speaker, "key", None)  # test speakers have one voice
        return key(text, language) if key else text

    def cached(self, text: str, language: str | None = None) -> SpokenAudio | None:
        """`language`: the recording for a call in that language (Roman Urdu has its own voice)."""
        return self._cache.get(self._key(text, language))

    async def prepare(self, phrase: str) -> None:
        for sentence in split_sentences(phrase) or [phrase]:
            self._fixed.add(sentence)
            await self.speak(sentence, CancellationToken())


@dataclass(frozen=True)
class ControlReplies:
    # Said only when a colleague's phone is reachable, and still no promise that they answer:
    # success is announced by the colleague's own voice, never by the AI.
    connecting: str = "Of course. Let me see if a colleague is free to take your call. Please hold for a moment."
    nobody: str = (
        "I'm sorry, I can't connect you with a colleague on this call. "
        "I've noted your request, so a colleague can call you back."
    )
    # A colleague is configured, but their phone is not reachable right now.
    unavailable: str = (
        "I'm sorry, no colleague is free to take your call right now. I've noted your request, so a colleague "
        "can call you back. Is there anything I can help you with meanwhile?"
    )
    opted_out: str = "Understood. I've added your number to our do-not-call list. Goodbye."


# The same answers for a customer who speaks Roman Urdu.
ROMAN_URDU_REPLIES = ControlReplies(
    connecting="Ji zaroor. Main dekhta hoon ke koi colleague aap ki call le sakta hai ya nahi. Baraye meherbani thora intezar kijiye.",
    nobody=("Maaf kijiye, is call par main aap ko kisi colleague se nahi mila sakta. "
            "Maine aap ki darkhwast note kar li hai, hamara colleague aap ko call kar lega."),
    unavailable=("Maaf kijiye, abhi koi colleague call lene ke liye free nahi hai. Maine aap ki darkhwast note kar li hai, "
                 "colleague aap ko call kar lega. Tab tak kya main aap ki kisi aur cheez mein madad kar sakta hoon?"),
    opted_out="Ji samajh gaya. Maine aap ka number do-not-call list mein daal diya hai. Khuda hafiz.",
)


class CallBrain:
    """The AI brain, except for the two requests that the system itself must act on."""

    def __init__(
        self,
        brain: ConversationBrain,
        store: ConversationStore,
        *,
        can_transfer: bool,
        on_opt_out: Callable[[], Awaitable[None]],
        on_human_unavailable: Callable[[], Awaitable[None]],
        replies: ControlReplies = ControlReplies(),
        transfer_available: Callable[[], Awaitable[bool]] | None = None,
        on_transfer_unavailable: Callable[[], Awaitable[None]] | None = None,
        opening: CallOpening | None = None,
        on_wrong_person: Callable[[], Awaitable[None]] | None = None,
        language: Language = Language.ENGLISH,
        replies_ur: ControlReplies = ROMAN_URDU_REPLIES,
    ) -> None:
        self._brain = brain
        # The language of the call: where it started, then the customer's (one clear Roman Urdu
        # message switches to it, two clear English ones switch back).
        self._start_language = language
        self.language = language
        self._heard: list[str] = []
        self._replies_ur = replies_ur
        self._store = store
        self._can_transfer = can_transfer
        # Asked before promising anything: is a colleague's phone reachable at this moment?
        self._transfer_available = transfer_available
        self._on_transfer_unavailable = on_transfer_unavailable
        self._on_opt_out = on_opt_out
        self._on_human_unavailable = on_human_unavailable
        self._replies = replies
        self.opening = opening  # the fixed start of an outbound sales call
        self._on_wrong_person = on_wrong_person
        self._opening_undo: tuple[uuid.UUID, Any] | None = None
        self.action: str | None = None  # to carry out once the reply was spoken
        self._action_message: uuid.UUID | None = None
        self._last_reply = ""

    def _hear(self, text: str) -> None:
        self._heard.append(text)
        self.language = conversation_language(self._heard, self._start_language)
        if self.opening is not None:
            self.opening.language = self.language

    async def reply(
        self, text: str, conversation_id: uuid.UUID | None, before_commit: Callable[[], bool]
    ) -> BrainReply:
        self._hear(text)
        return await self._answer(text, conversation_id, before_commit)

    async def _answer(
        self, text: str, conversation_id: uuid.UUID | None, before_commit: Callable[[], bool]
    ) -> BrainReply:
        intent = detect(text) or (Intent.HUMAN if accepts_person(self._last_reply, text) else None)
        if intent is None and conversation_id is not None and (said := await self._opening(text, conversation_id, before_commit)):
            return said
        if intent is None or conversation_id is None:
            answered = await self._brain.reply(text, conversation_id, before_commit)
            self._last_reply = answered.text
            self._goodbye(answered)
            return answered
        from app.ai.services.conversation_service import TurnSupersededError

        if not before_commit():
            raise TurnSupersededError("The turn was withdrawn before it was saved.")
        action: str | None
        words = self._replies if self.language is Language.ENGLISH else self._replies_ur
        if intent is Intent.STOP_CALLING:
            # Saved before we promise it. If saving fails, the customer hears an error instead.
            await self._on_opt_out()
            answer, action = words.opted_out, "opted_out"
        elif self._can_transfer and (self._transfer_available is None or await self._transfer_available()):
            answer, action = words.connecting, "handoff_requested"
        elif self._can_transfer:
            if self._on_transfer_unavailable is not None:
                await self._on_transfer_unavailable()
            answer, action = words.unavailable, None
        else:
            await self._on_human_unavailable()
            answer, action = words.nobody, None
        reply = AssistantReply(
            content=answer, model=None, prompt_tokens=None, completion_tokens=None, latency_ms=None,
            finish_reason="call_control", meta={"call_intent": intent.value},
        )
        _, user, assistant = await self._store.append_exchange(conversation_id, text, reply)
        self.action, self._action_message = action, assistant.id
        return BrainReply(conversation_id, user.id, assistant.id, answer, language=self.language.value)

    async def _opening(
        self, text: str, conversation_id: uuid.UUID, before_commit: Callable[[], bool]
    ) -> BrainReply | None:
        """The opening's fixed reply, saved like any other, or None once the sales talk has begun."""
        if self.opening is None or self.opening.done:
            return None
        before = self.opening.snapshot()
        step = self.opening.handle(text)
        if step is None:
            return None
        from app.ai.services.conversation_service import TurnSupersededError

        if not before_commit():
            raise TurnSupersededError("The turn was withdrawn before it was saved.")
        if step.action == "wrong_person" and self._on_wrong_person is not None:
            await self._on_wrong_person()
        reply = AssistantReply(
            content=step.reply, model=None, prompt_tokens=None, completion_tokens=None, latency_ms=None,
            finish_reason="call_opening", meta={"opening": step.step},
        )
        _, user, assistant = await self._store.append_exchange(conversation_id, text, reply)
        self._opening_undo = (assistant.id, before)
        if step.action is not None:
            self.action, self._action_message = step.action, assistant.id
        self._last_reply = step.reply
        return BrainReply(conversation_id, user.id, assistant.id, step.reply, language=self.opening.language.value)

    def _goodbye(self, answered: BrainReply) -> None:
        if answered.end_call and self.action is None:
            self.action, self._action_message = "goodbye", answered.assistant_message_id

    async def reply_stream(
        self, text: str, conversation_id: uuid.UUID | None, before_commit: Callable[[], bool]
    ) -> AsyncIterator[str | BrainReply]:
        """As `reply`, sentence by sentence. Requests the system acts on keep their fixed answer."""
        self._hear(text)
        intent = detect(text) or (Intent.HUMAN if accepts_person(self._last_reply, text) else None)
        opening = self.opening is not None and not self.opening.done
        if (intent is not None or opening) and conversation_id is not None:
            said = await self._opening(text, conversation_id, before_commit) if intent is None else None
            answered = said or (await self._answer(text, conversation_id, before_commit) if intent is not None else None)
            if answered is not None:
                yield answered.text
                yield answered
                return
        async with aclosing(self._brain.reply_stream(text, conversation_id, before_commit)) as items:
            async for item in items:
                if isinstance(item, BrainReply):
                    self._last_reply = item.text
                    self._goodbye(item)
                yield item

    async def record_interruption(self, conversation_id: uuid.UUID, assistant_message_id: uuid.UUID, spoken_text: str) -> None:
        await self._brain.record_interruption(conversation_id, assistant_message_id, spoken_text)

    async def discard(self, conversation_id: uuid.UUID, user_message_id: uuid.UUID, assistant_message_id: uuid.UUID) -> None:
        if assistant_message_id == self._action_message and self.action != "opted_out":
            self.action = None  # the customer kept talking; their whole sentence is judged again
        if self.opening is not None and self._opening_undo and self._opening_undo[0] == assistant_message_id:
            self.opening.restore(self._opening_undo[1])  # and the opening hears it again from where it was
        if self._heard:
            # Their words come again, joined with what they said next.
            self._heard.pop()
            self.language = conversation_language(self._heard, self._start_language)
        await self._brain.discard(conversation_id, user_message_id, assistant_message_id)


def decode_wav(data: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(data)) as w:
        samples = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
        return samples, w.getframerate()


class CallSession:
    def __init__(
        self,
        session: VoiceSession,
        stream: MediaStream,
        *,
        brain: CallBrain | None = None,
        filler: SpokenAudio | None = None,
        filler_after_s: float = 0.0,
        fillers: list[SpokenAudio] | None = None,
        fillers_by_language: dict[str, list[SpokenAudio]] | None = None,
    ) -> None:
        self.voice = session
        self._fillers_by_language = {k: v for k, v in (fillers_by_language or {}).items() if v}
        self.stream = stream
        self._brain = brain
        self._filler = filler
        self._filler_after_s = filler_after_s
        self._filler_task: asyncio.Task[None] | None = None
        self._filler_playing = False
        # Several fillers are taken in turn; after a turn with a filler, the next turn gets none.
        self._fillers = fillers or ([filler] if filler else [])
        self._filler_turn = 0
        self._filled_last = False
        self._plays: set[asyncio.Task[None]] = set()
        stream.on_mark = self._on_mark

    async def run(self, opening: str | None, *, end_after: bool = False) -> str:
        """Talk until something ends the session; returns why."""
        await self.voice.start(opening, protect=True, end_after=end_after)
        reader = asyncio.create_task(self._read())
        writer = asyncio.create_task(self._write())
        try:
            await self.voice.ended.wait()
            return self.voice.end_reason or "ended"
        finally:
            self._stop_filler()
            tasks = [reader, writer, *self._plays]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if not self.voice.ended.is_set():
                await self.voice.close("canceled")

    async def stop(self, reason: str) -> None:
        """End the AI conversation now, also mid-sentence (the call itself stays up)."""
        await self.voice.close(reason)
        try:
            await self._silence()
        except MediaClosedError:
            pass

    async def _read(self) -> None:
        """Many phones send nothing at all while nobody speaks, and packets get
        lost. The engine measures pauses in audio time, so gaps are filled with
        silence; otherwise it would wait forever for the end of a sentence."""
        received: asyncio.Queue[bytes | None] = asyncio.Queue()

        async def pump() -> None:
            try:
                async for pcm in self.stream.frames():
                    received.put_nowait(pcm)
            except Exception:  # noqa: BLE001
                logger.exception("Reading call audio failed")
            finally:
                received.put_nowait(None)

        pumping = asyncio.create_task(pump())
        heard_until = time.perf_counter()  # the moment up to which the engine has audio
        try:
            while True:
                try:
                    pcm = await asyncio.wait_for(received.get(), timeout=_GAP_S)
                except TimeoutError:
                    missing = time.perf_counter() - heard_until
                    if missing >= _GAP_S:
                        self.voice.feed_audio(bytes(2 * int(missing * SAMPLE_RATE)))
                        heard_until += missing
                    continue
                if pcm is None:
                    break
                self.voice.feed_audio(pcm)
                # Late packets after a gap must not count as time still to come.
                heard_until = max(heard_until + len(pcm) / 2 / SAMPLE_RATE, time.perf_counter() - _GAP_S)
                heard_until = min(heard_until, time.perf_counter())
        finally:
            pumping.cancel()
        await self.voice.close("audio_disconnected")

    async def _write(self) -> None:
        while True:
            event = await self.voice.outbox.get()
            try:
                await self._handle(event)
            except MediaClosedError:
                continue  # the reader notices too and ends the session
            except Exception:  # noqa: BLE001
                logger.exception("Handling a conversation event failed")

    def _play(self, data: bytes, start: str, end: str) -> None:
        """Sending can wait for the line to catch up, so it must not block a 'stop'.
        The stream itself keeps the order."""
        task = asyncio.create_task(self._send(data, start, end))
        self._plays.add(task)
        task.add_done_callback(self._plays.discard)

    async def _send(self, data: bytes, start: str, end: str) -> None:
        try:
            samples, rate = decode_wav(data)
            await self.stream.play(samples, rate, start=start, end=end)
        except MediaClosedError:
            pass  # the reader notices too
        except Exception as exc:  # noqa: BLE001
            logger.exception("Sending call audio failed")
            if start[1:].isdigit():
                self.voice.handle_client_event(
                    {"type": "playback", "event": "error", "seq": int(start[1:]), "error": type(exc).__name__}
                )

    async def _silence(self) -> None:
        for task in list(self._plays):
            task.cancel()
        self._filler_playing = False
        await self.stream.clear()

    async def _handle(self, event: dict[str, Any]) -> None:
        kind = event["type"]
        if kind == "audio":
            self._stop_filler()
            self._play(base64.b64decode(event["data"]), f"s{event['seq']}", f"e{event['seq']}")
        elif kind == "stop_playback":
            self._stop_filler()
            await self._silence()
        elif kind == "turn_withdrawn":
            self._stop_filler()
            if self._filler_playing:
                await self._silence()
        elif kind == "transcript" and event.get("final") and self._fillers and self._filler_after_s:
            self._stop_filler()
            if self._filled_last:
                self._filled_last = False  # not two turns in a row
            else:
                self._filler_task = asyncio.create_task(self._fill())
        elif kind == "state" and event["state"] in ("listening", "interrupted"):
            self._stop_filler()
            if self._brain is not None and self._brain.action is not None:
                action, self._brain.action = self._brain.action, None
                await self.voice.close(action)

    async def _fill(self) -> None:
        await asyncio.sleep(self._filler_after_s)
        # In the call's language: the brain heard the customer's words before this filler is due.
        language = self._brain.language.value if self._brain is not None else self.voice.language
        fillers = self._fillers_by_language.get(language, self._fillers)
        filler = fillers[self._filler_turn % len(fillers)]
        self._filler_turn += 1
        self._filled_last = True
        self._filler_playing = True
        self._play(filler.data, "filler", "filler-end")

    def _stop_filler(self) -> None:
        # Once it is playing it finishes its few words; the reply is queued behind it.
        if self._filler_task is not None:
            self._filler_task.cancel()
            self._filler_task = None

    def _on_mark(self, name: str) -> None:
        if name == "filler-end":
            self._filler_playing = False
        elif name[:1] in ("s", "e") and name[1:].isdigit():
            what = "started" if name[0] == "s" else "ended"
            self.voice.handle_client_event({"type": "playback", "event": what, "seq": int(name[1:])})
