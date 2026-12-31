"""Real-time voice conversation: one customer, one AI agent, turn by turn.

Audio from the customer's microphone arrives as 16 kHz PCM. Every 32 ms frame
goes through voice activity detection and the endpointer, which drive a
state machine:

    IDLE → LISTENING → CUSTOMER_SPEAKING → PROCESSING → AI_SPEAKING → LISTENING
                                                ▲              │
                                                └─ INTERRUPTED ◄┘  (barge-in)

The agent never answers while the customer is talking:
- A turn ends only after `end_silence_ms` of silence; shorter pauses are part
  of the same utterance.
- If the transcript looks unfinished ("...and the", "because"), the agent
  waits a little longer (`incomplete_wait_ms`) for the rest.
- If the customer starts talking again while the reply is being prepared
  (before any audio was played), the half-finished turn is withdrawn (nothing
  is kept in memory) and the new words are joined to it as one message.
- If the customer talks while the AI is speaking (barge-in), playback stops at
  once, speech generation is cancelled, memory keeps only what was actually
  said aloud, and the customer's new words become the next turn.

The engine is transport-independent: audio goes in through `feed_audio()`,
client events through `handle_client_event()`, and everything for the client
comes out of `outbox`.
"""

from __future__ import annotations

import asyncio
import base64
import enum
import re
import time
import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from typing import Any, Literal

import numpy as np

from app.ai.safety import split_sentences
from app.ai.services.conversation_service import TurnSupersededError
from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.realtime.endpointing import (
    EndpointConfig,
    Endpointer,
    SpeechEnded,
    SpeechStarted,
    Utterance,
    looks_incomplete,
)
from app.realtime.events import EventRecord, EventSink
from app.realtime.ports import Brain, BrainReply, Speaker, Transcriber, SpokenAudio
from app.realtime.vad import FRAME_MS, FRAME_SAMPLES, SAMPLE_RATE, SpeechDetector, pcm16_to_float
from app.tts.providers.base import CancellationToken, TTSCancelledError

logger = get_logger("app.realtime")

_MERGE_GAP_S = 0.3  # silence placed between joined pieces of one customer message


class State(str, enum.Enum):
    IDLE = "idle"
    LISTENING = "listening"
    CUSTOMER_SPEAKING = "customer_speaking"
    PROCESSING = "processing"
    AI_SPEAKING = "ai_speaking"
    INTERRUPTED = "interrupted"


_ALLOWED: dict[State, set[State]] = {
    State.IDLE: {State.LISTENING},
    State.LISTENING: {State.CUSTOMER_SPEAKING, State.PROCESSING},
    State.CUSTOMER_SPEAKING: {State.PROCESSING, State.LISTENING},
    State.PROCESSING: {State.AI_SPEAKING, State.LISTENING, State.CUSTOMER_SPEAKING},
    State.AI_SPEAKING: {State.LISTENING, State.INTERRUPTED},
    State.INTERRUPTED: {State.CUSTOMER_SPEAKING, State.LISTENING},
}


_CLAUSE_END = re.compile(r"[,;:]\s+|\s[–—-]\s")


def speech_parts(text: str, *, long: int = 60, shortest: int = 15) -> list[str]:
    """The sentences to speak one after another. A long first sentence is cut at a
    comma, so the customer hears the start while the rest is being generated."""
    parts = split_sentences(text) or [text]
    first = parts[0]
    if len(first) > long:
        for m in _CLAUSE_END.finditer(first, shortest):
            if len(first) - m.end() >= shortest:
                return [first[: m.end()].strip(), first[m.end() :].strip(), *parts[1:]]
    return parts


@dataclass(frozen=True)
class EngineConfig:
    endpoint: EndpointConfig = field(default_factory=EndpointConfig)
    incomplete_wait_ms: int = 1200
    semantic_endpointing: bool = True
    response_delay_ms: int = 0
    response_timeout_s: float = 30.0
    silence_timeout_s: float = 10.0
    max_reprompts: int = 1
    reprompt_text: str = "Sorry, are you still there?"
    error_text: str = "Sorry, I didn't catch that. Could you say it again?"
    ai_error_text: str = "Sorry, I'm having a little trouble right now. Could you say that again?"
    clarify_unclear: bool = False
    clarify_text: str = "Sorry, I didn't catch that clearly. Could you say it again?"
    playback_grace_s: float = 3.0
    stream_speech: bool = False  # the client plays pieces of a sentence without a gap
    # Speak each sentence of the reply as soon as the model has written it (needs a brain with
    # `reply_stream`). Otherwise the whole reply is written first.
    stream_reply: bool = False
    # With stream_reply: after the first sentence, wait up to this long for the rest of the
    # reply before speaking, so the voice is not made while the model still writes (one GPU).
    reply_gather_ms: int = 0
    silence_goodbye_text: str = ""  # said before a session ends because the customer stayed silent
    unclear_again_text: str = ""  # said when the customer is unclear again after being asked once
    max_message_s: float = 120.0  # cap on audio joined into one customer message
    # The fixed words above in other languages, e.g. {"roman_ur": {"reprompt_text": "..."}}: used
    # once a reply says the call is in that language; any other language uses the words above.
    texts_by_language: dict[str, dict[str, str]] = field(default_factory=dict)

    @classmethod
    def from_settings(cls, s: Settings) -> EngineConfig:
        return cls(
            endpoint=EndpointConfig(
                threshold=s.conv_vad_threshold,
                neg_threshold=s.conv_vad_neg_threshold,
                min_speech_ms=s.conv_min_speech_ms,
                end_silence_ms=s.conv_end_silence_ms,
                pre_roll_ms=s.conv_pre_roll_ms,
                max_utterance_s=s.conv_max_utterance_s,
                strict_threshold=s.conv_barge_in_threshold,
                strict_min_speech_ms=s.conv_barge_in_min_ms,
            ),
            incomplete_wait_ms=s.conv_incomplete_wait_ms,
            semantic_endpointing=s.conv_semantic_endpointing,
            response_delay_ms=s.conv_response_delay_ms,
            response_timeout_s=s.conv_response_timeout_s,
            silence_timeout_s=s.conv_silence_timeout_s,
            max_reprompts=s.conv_max_reprompts,
            reprompt_text=s.conv_reprompt_text,
            error_text=s.conv_error_text,
            ai_error_text=s.conv_ai_error_text,
            clarify_unclear=s.conv_clarify_unclear,
            clarify_text=s.conv_clarify_text,
            playback_grace_s=s.conv_playback_grace_s,
        )


@dataclass
class _Sent:
    seq: int
    text: str
    duration_s: float
    expected_start: float  # perf_counter time the client should start playing it


@dataclass
class _Turn:
    number: int
    kind: Literal["reply", "prompt", "notice"]
    audio: np.ndarray | None = None
    speech_ms: int = 0
    parts: int = 1  # utterances joined into this message
    ended_at: float = field(default_factory=time.perf_counter)  # end of speech detected
    text: str = ""
    extended: bool = False  # already waited once for a sentence to be finished
    transcribed_parts: int = 0  # `text` belongs to this many joined parts
    superseded: bool = False
    abandoned: bool = False  # timed out: the brain must not save it any more
    committing: bool = False
    protected: bool = False  # cannot be interrupted (the AI disclosure on a phone call)
    ends_session: bool = False  # close the session once this was said
    end_reason: str = "opening_finished"
    interrupted: bool = False
    heard: str | None = None  # what the customer heard before they interrupted
    reply: BrainReply | None = None
    task: asyncio.Task[None] | None = None
    cancel: CancellationToken = field(default_factory=CancellationToken)
    sent: list[_Sent] = field(default_factory=list)
    started_seqs: set[int] = field(default_factory=set)
    synthesis_done: bool = False
    playback_done: asyncio.Event = field(default_factory=asyncio.Event)
    metrics: dict[str, float | int | None] = field(default_factory=dict)

    def allow_commit(self) -> bool:
        """Called by the brain just before it saves the exchange."""
        if self.superseded or self.abandoned:
            return False
        self.committing = True
        return True


class VoiceSession:
    def __init__(
        self,
        *,
        config: EngineConfig,
        detector: SpeechDetector,
        transcriber: Transcriber,
        brain: Brain,
        speaker: Speaker,
        events: EventSink,
        conversation_id: uuid.UUID | None = None,
        session_id: uuid.UUID | None = None,
    ) -> None:
        self.config = config
        self._base_config = config
        self.language = "en"  # the call's language, from the latest reply that named one
        self.session_id = session_id or uuid.uuid4()
        self.conversation_id = conversation_id
        self.state = State.IDLE
        self.outbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.ended = asyncio.Event()
        self.end_reason: str | None = None

        self._detector = detector
        self._transcriber = transcriber
        self._brain = brain
        self._speaker = speaker
        self._events = events
        self._endpointer = Endpointer(config.endpoint)

        self._buffer = np.zeros(0, dtype=np.float32)
        self._turn_counter = 0
        self._seq = 0
        self._current: _Turn | None = None  # turn being processed or spoken
        self._pending: _Turn | None = None  # transcript looked unfinished; waiting for more
        self._merge_base: _Turn | None = None  # audio to put before the utterance being captured
        self._background: set[asyncio.Task[Any]] = set()
        self._before_next_reply: list[asyncio.Task[Any]] = []  # memory updates to finish first
        self._quiet_ms = 0  # audio time spent listening without speech
        self._pending_ms = 0
        self._clarifications = 0
        self._reprompts = 0
        self._goodbye_said = False
        self._expected_end = 0.0

    # --- lifecycle ---------------------------------------------------------------------

    async def start(self, opening: str | None = None, *, protect: bool = True, end_after: bool = False) -> None:
        """`opening` is said before listening. While a protected opening plays, the
        customer's audio is ignored; with `end_after` the session then ends."""
        self._emit(
            "ready",
            session_id=str(self.session_id),
            conversation_id=str(self.conversation_id) if self.conversation_id else None,
            tts_available=self._speaker.available,
            sample_rate=SAMPLE_RATE,
            frame_samples=FRAME_SAMPLES,
            end_silence_ms=self.config.endpoint.end_silence_ms,
        )
        self._log("session_started", data={"tts_available": self._speaker.available})
        self._set_state(State.LISTENING)
        if opening:
            self._say(opening, protected=protect, ends_session=end_after)

    async def close(self, reason: str = "closed") -> None:
        if self.ended.is_set():
            return
        self.end_reason = self.end_reason or reason  # the first reason is the real one
        for turn in (self._current, self._pending):
            if turn is not None:
                turn.cancel.cancel(reason)
                turn.playback_done.set()
                if turn.task is not None and not turn.committing:
                    turn.task.cancel()
        tasks = set(self._background)
        for turn in (self._current, self._pending):
            if turn is not None and turn.task is not None:
                tasks.add(turn.task)
        tasks.discard(asyncio.current_task())  # type: ignore[arg-type]
        if tasks:
            await asyncio.wait(tasks, timeout=5)
        self.state = State.IDLE
        self._log("session_ended", data={"reason": reason, "turns": self._turn_counter})
        self._emit("state", state=State.IDLE.value)
        self._emit("ended", reason=reason)
        self.ended.set()

    # --- input -------------------------------------------------------------------------

    def feed_audio(self, pcm16: bytes) -> None:
        """16-bit little-endian mono PCM at 16 kHz, any length."""
        if self.ended.is_set() or self.state is State.IDLE or not pcm16:
            return
        if len(pcm16) % 2:
            self._error("invalid_audio", "Audio must be 16-bit PCM (an even number of bytes).")
            return
        samples = pcm16_to_float(pcm16)
        self._buffer = np.concatenate([self._buffer, samples]) if self._buffer.size else samples
        while self._buffer.size >= FRAME_SAMPLES and not self.ended.is_set():
            frame, self._buffer = self._buffer[:FRAME_SAMPLES], self._buffer[FRAME_SAMPLES:]
            self._on_frame(frame)

    def handle_client_event(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "playback":
            self._on_playback(event)
        elif kind == "stop":
            self._spawn(self.close("client_stopped"))
        elif kind == "ping":
            self._emit("pong")
        else:
            self._error("unknown_event", f"Unknown client event type: {kind!r}.")

    # --- frames --------------------------------------------------------------------------

    def _on_frame(self, frame: np.ndarray) -> None:
        if self._current is not None and self._current.protected:
            return
        try:
            prob = float(self._detector(frame))
        except Exception:  # noqa: BLE001
            logger.exception("VAD failed")
            prob = 0.0
        # While the AI talks, only clear and sustained speech counts (echo, noise).
        self._endpointer.strict = self.state is State.AI_SPEAKING
        if self._endpointer.strict:
            # How loud the line was while the AI spoke, to tune interruptions (logged per reply).
            self._talk_over_peak = max(getattr(self, "_talk_over_peak", 0.0), prob)
            if prob >= 0.5:
                self._talk_over_ms = getattr(self, "_talk_over_ms", 0) + FRAME_MS
        event = self._endpointer.process(frame, prob)
        if isinstance(event, SpeechStarted):
            self._on_speech_started()
        elif isinstance(event, SpeechEnded):
            self._on_speech_ended(event.utterance)
        elif self.state is State.LISTENING and not self._endpointer.in_speech:
            self._tick_listening()

    def _tick_listening(self) -> None:
        if self._pending is not None:
            self._pending_ms += FRAME_MS
            if self._pending_ms >= self.config.incomplete_wait_ms:
                turn, self._pending = self._pending, None
                self._log("waited_for_more", turn.number, data={"waited_ms": self._pending_ms, "resumed": False})
                self._begin_processing(turn)
            return
        self._quiet_ms += FRAME_MS
        if self._quiet_ms >= self.config.silence_timeout_s * 1000:
            self._quiet_ms = 0
            self._on_customer_silent()

    def _on_speech_started(self) -> None:
        state = self.state
        self._quiet_ms = 0
        self._reprompts = 0
        if state is State.LISTENING:
            if self._pending is not None:
                self._merge_base, self._pending = self._pending, None
                self._log("waited_for_more", self._merge_base.number, data={"waited_ms": self._pending_ms, "resumed": True})
        elif state is State.PROCESSING:
            self._supersede_current()
        elif state is State.AI_SPEAKING:
            self._barge_in()
        elif state is not State.CUSTOMER_SPEAKING:
            self._unexpected("speech_started", state)
        self._set_state(State.CUSTOMER_SPEAKING)
        self._emit("speech_started")
        self._log("customer_speech_started", self._turn_counter + 1)

    def _on_speech_ended(self, utt: Utterance) -> None:
        if self.state is not State.CUSTOMER_SPEAKING:
            self._unexpected("speech_ended", self.state)
            self._merge_base = None
            return
        self._emit("speech_ended", speech_ms=utt.speech_ms, duration_ms=utt.duration_ms, reason=utt.reason)
        self._log(
            "customer_speech_ended",
            self._turn_counter + 1,
            duration_ms=utt.duration_ms,
            data={"speech_ms": utt.speech_ms, "reason": utt.reason},
        )
        audio, parts, speech_ms = utt.audio, 1, utt.speech_ms
        base, self._merge_base = self._merge_base, None
        if base is not None and base.audio is not None:
            gap = np.zeros(int(_MERGE_GAP_S * SAMPLE_RATE), dtype=np.float32)
            joined = np.concatenate([base.audio, gap, audio])
            if joined.size <= self.config.max_message_s * SAMPLE_RATE:
                audio, parts, speech_ms = joined, base.parts + 1, base.speech_ms + utt.speech_ms
        self._turn_counter += 1
        turn = _Turn(self._turn_counter, "reply", audio=audio, speech_ms=speech_ms, parts=parts)
        self._begin_processing(turn)

    # --- turn handling ------------------------------------------------------------------

    def _begin_processing(self, turn: _Turn) -> None:
        self._current = turn
        self._set_state(State.PROCESSING)
        turn.task = asyncio.create_task(self._run_turn(turn))

    def _supersede_current(self) -> None:
        """The customer kept talking before the reply was played: withdraw the turn."""
        turn = self._current
        if turn is None:
            return
        turn.superseded = True
        turn.cancel.cancel("customer_resumed")
        turn.playback_done.set()
        if turn.task is not None:
            if not turn.committing:
                turn.task.cancel()
            self._before_next_reply.append(turn.task)
        if turn.kind == "reply" and turn.audio is not None:
            self._merge_base = turn
        self._current = None
        self._emit("turn_withdrawn", turn=turn.number, reason="customer_resumed")
        self._log("turn_withdrawn", turn.number, data={"reason": "customer_resumed", "kind": turn.kind})

    def _barge_in(self) -> None:
        turn = self._current
        self._set_state(State.INTERRUPTED)
        self._emit("stop_playback", turn=turn.number if turn else None, reason="barge_in")
        if turn is None:
            return
        turn.interrupted = True
        turn.cancel.cancel("barge_in")
        turn.playback_done.set()
        now = time.perf_counter()
        heard = [s for s in turn.sent if s.seq in turn.started_seqs or (not turn.started_seqs and s.expected_start <= now)]
        self._log(
            "ai_interrupted",
            turn.number,
            data={"sentences_sent": sum(1 for s in turn.sent if s.text), "sentences_heard": sum(1 for s in heard if s.text), "kind": turn.kind},
        )
        turn.heard = " ".join(s.text for s in heard if s.text)
        if turn.kind == "reply" and turn.reply is not None:
            spoken = turn.heard
            reply = turn.reply
            task = self._spawn(self._brain.record_interruption(reply.conversation_id, reply.assistant_message_id, spoken))
            self._before_next_reply.append(task)
        self._current = None

    async def _run_turn(self, turn: _Turn) -> None:
        try:
            await self._process(turn)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("Voice turn failed", extra={"session_id": str(self.session_id)})
            self._error("internal_error", "Something went wrong with this turn.", turn=turn.number)
            self._finish_turn(turn)
        finally:
            if turn.superseded and turn.reply is not None:
                # The reply was saved but never heard: take it out of memory.
                r = turn.reply
                try:
                    await self._brain.discard(r.conversation_id, r.user_message_id, r.assistant_message_id)
                except Exception:  # noqa: BLE001
                    logger.exception("Could not withdraw an unheard reply")

    async def _process(self, turn: _Turn) -> None:
        cfg = self.config
        assert turn.audio is not None
        if turn.text and turn.transcribed_parts == turn.parts:
            # Waited for more words and none came: the transcript is still valid.
            return await self._answer(turn, turn.text, float(turn.metrics.get("stt_ms") or 0))
        started = time.perf_counter()
        try:
            transcript = await asyncio.wait_for(
                self._transcriber.transcribe(turn.audio), timeout=cfg.response_timeout_s
            )
        except TimeoutError:
            return await self._fail(turn, "stt_timeout", "Speech recognition took too long.", cfg.error_text)
        except (AppError, Exception) as exc:  # noqa: BLE001
            code = getattr(exc, "code", "stt_failed")
            return await self._fail(turn, code, "Speech recognition failed.", cfg.error_text)
        stt_ms = round((time.perf_counter() - started) * 1000, 1)
        turn.metrics["stt_ms"] = stt_ms
        if turn.superseded:
            return
        text = transcript.text.strip()
        turn.transcribed_parts = turn.parts
        self._log(
            "stt_completed",
            turn.number,
            duration_ms=stt_ms,
            data={
                "audio_ms": round(len(turn.audio) / SAMPLE_RATE * 1000),
                "chars": len(text),
                "parts": turn.parts,
                "low_confidence": transcript.low_confidence,
                "speaker_similarity": transcript.speaker_similarity,
                "other_speaker": transcript.other_speaker,
            },
        )
        if not text and transcript.other_speaker:
            self._emit("ignored", turn=turn.number, reason="other_speaker")
            self._log("other_speaker", turn.number, data={"similarity": transcript.speaker_similarity})
            return self._finish_turn(turn)
        if not text:
            self._emit("ignored", turn=turn.number, reason="no_words")
            self._log("no_words", turn.number)
            return self._finish_turn(turn)
        if transcript.unclear and cfg.clarify_unclear and cfg.unclear_again_text and self._clarifications == 1 and not turn.extended:
            # Still not understood: offer an easier way instead of answering a guess.
            self._clarifications += 1
            self._log("unclear_speech", turn.number, data={"chars": len(text), "again": True})
            self._emit("ignored", turn=turn.number, reason="unclear")
            return await self._speak(turn, cfg.unclear_again_text, kind="notice")
        if transcript.unclear and cfg.clarify_unclear and self._clarifications < 1 and not turn.extended:
            # Never answer a guess. Asked once only: a second unclear try is answered, so a hard
            # line cannot trap the customer in "say it again".
            self._clarifications += 1
            self._log("unclear_speech", turn.number, data={"chars": len(text)})
            self._emit("ignored", turn=turn.number, reason="unclear")
            return await self._speak(turn, cfg.clarify_text, kind="notice")
        self._clarifications = 0
        turn.text = text
        if (
            cfg.semantic_endpointing
            and not turn.extended
            and looks_incomplete(text)
            and len(turn.audio) < cfg.max_message_s * SAMPLE_RATE
        ):
            turn.extended = True
            self._pending, self._pending_ms = turn, 0
            self._current = None
            self._emit("transcript", turn=turn.number, text=text, final=False, stt_ms=stt_ms)
            self._emit("waiting_for_more", turn=turn.number, wait_ms=cfg.incomplete_wait_ms)
            self._set_state(State.LISTENING)
            return
        await self._answer(turn, text, stt_ms)

    async def _answer(self, turn: _Turn, text: str, stt_ms: float) -> None:
        cfg = self.config
        self._emit("transcript", turn=turn.number, text=text, final=True, stt_ms=stt_ms)

        # Memory updates from earlier turns (withdrawn reply, interruption) come first.
        await self._drain_before_reply()
        if turn.superseded:
            return
        if cfg.stream_reply and hasattr(self._brain, "reply_stream"):
            return await self._answer_streamed(turn, text)
        llm_started = time.perf_counter()
        try:
            reply = await asyncio.wait_for(
                self._brain.reply(text, self.conversation_id, turn.allow_commit),
                timeout=cfg.response_timeout_s,
            )
        except TurnSupersededError:
            return
        except TimeoutError:
            turn.abandoned = True
            return await self._fail(turn, "llm_timeout", "The AI took too long to answer.", cfg.ai_error_text)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "code", "llm_failed")
            message = getattr(exc, "message", "The AI could not answer.")
            return await self._fail(turn, code, message, cfg.ai_error_text)
        turn.reply = reply
        self.use_language(reply.language)
        llm_ms = round((time.perf_counter() - llm_started) * 1000, 1)
        turn.metrics["llm_ms"] = llm_ms
        if self.conversation_id is None:
            self.conversation_id = reply.conversation_id
            self._emit("conversation", conversation_id=str(reply.conversation_id))
        self._log("ai_response_received", turn.number, duration_ms=llm_ms, data={"chars": len(reply.text), "model": reply.model})
        if turn.superseded:
            return
        self._emit("ai_reply", turn=turn.number, text=reply.text, llm_ms=llm_ms, conversation_id=str(reply.conversation_id))
        await self._speak(turn, reply.text)

    async def _answer_streamed(self, turn: _Turn, text: str) -> None:
        """Speak the reply sentence by sentence while the model is still writing the rest.

        The model runs in its own task, so the exchange is still saved (or withdrawn) when the
        customer interrupts or talks over the first sentence.
        """
        cfg = self.config
        queue: asyncio.Queue[str | BaseException | None] = asyncio.Queue()
        llm_started = time.perf_counter()
        stream = self._brain.reply_stream  # type: ignore[attr-defined]

        async def produce() -> None:
            try:
                async with aclosing(stream(text, self.conversation_id, turn.allow_commit)) as items:
                    async for item in items:
                        if isinstance(item, BrainReply):
                            self._reply_saved(turn, item, llm_started)
                        else:
                            if "llm_first_ms" not in turn.metrics:
                                turn.metrics["llm_first_ms"] = round((time.perf_counter() - llm_started) * 1000, 1)
                            queue.put_nowait(item)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                queue.put_nowait(exc)
            finally:
                queue.put_nowait(None)

        self._before_next_reply.append(self._spawn(produce()))

        try:
            first = await asyncio.wait_for(queue.get(), timeout=cfg.response_timeout_s)
        except TimeoutError:
            turn.abandoned = True
            return await self._fail(turn, "llm_timeout", "The AI took too long to answer.", cfg.ai_error_text)
        if isinstance(first, TurnSupersededError) or turn.superseded:
            return
        if isinstance(first, BaseException):
            code = getattr(first, "code", "llm_failed")
            message = getattr(first, "message", "The AI could not answer.")
            return await self._fail(turn, code, message, cfg.ai_error_text)
        if first is None:
            return self._finish_turn(turn)

        async def sentences() -> AsyncIterator[str]:
            ready, ended = [first], False
            loop = asyncio.get_running_loop()
            deadline = loop.time() + cfg.reply_gather_ms / 1000
            while cfg.reply_gather_ms > 0 and (left := deadline - loop.time()) > 0:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=left)
                except TimeoutError:
                    break
                if item is None or isinstance(item, TurnSupersededError):
                    ended = True
                    break
                if isinstance(item, BaseException):
                    self._error(getattr(item, "code", "llm_failed"), "The AI stopped in the middle of its answer.", turn=turn.number)
                    ended = True
                    break
                ready.append(item)
            for sentence in ready:
                yield sentence
            if ended:
                return
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=cfg.response_timeout_s)
                except TimeoutError:
                    self._error("llm_timeout", "The AI stopped in the middle of its answer.", turn=turn.number)
                    return
                if item is None or isinstance(item, TurnSupersededError):
                    return
                if isinstance(item, BaseException):
                    self._error(getattr(item, "code", "llm_failed"), "The AI stopped in the middle of its answer.", turn=turn.number)
                    return
                yield item

        await self._speak(turn, sentences())

    def use_language(self, language: str | None) -> None:
        """Say the fixed words (re-prompt, "say that again", goodbye) in the call's language."""
        if not language or language == self.language:
            return
        self.language = language
        texts = self._base_config.texts_by_language.get(language, {})
        base = self._base_config
        fixed = ("reprompt_text", "error_text", "ai_error_text", "clarify_text", "silence_goodbye_text", "unclear_again_text")
        self.config = replace(self.config, **{k: texts.get(k, getattr(base, k)) for k in fixed})

    def _reply_saved(self, turn: _Turn, reply: BrainReply, llm_started: float) -> None:
        """A streamed reply was saved: the same bookkeeping as a reply written in one go."""
        turn.reply = reply
        self.use_language(reply.language)
        llm_ms = round((time.perf_counter() - llm_started) * 1000, 1)
        turn.metrics["llm_ms"] = llm_ms
        if self.conversation_id is None:
            self.conversation_id = reply.conversation_id
            self._emit("conversation", conversation_id=str(reply.conversation_id))
        self._log(
            "ai_response_received",
            turn.number,
            duration_ms=llm_ms,
            data={"chars": len(reply.text), "model": reply.model, "first_sentence_ms": turn.metrics.get("llm_first_ms")},
        )
        self._emit("ai_reply", turn=turn.number, text=reply.text, llm_ms=llm_ms, conversation_id=str(reply.conversation_id))
        if turn.superseded:
            # Saved but never heard. If the turn's task already ended, its clean-up missed this.
            if turn.task is None or turn.task.done():
                self._before_next_reply.append(
                    self._spawn(self._brain.discard(reply.conversation_id, reply.user_message_id, reply.assistant_message_id))
                )
        elif turn.interrupted and turn.heard is not None:
            # The customer interrupted before the reply was saved, so it could not be marked then.
            self._before_next_reply.append(
                self._spawn(self._brain.record_interruption(reply.conversation_id, reply.assistant_message_id, turn.heard))
            )

    async def _fail(self, turn: _Turn, code: str, message: str, say: str) -> None:
        self._error(code, message, turn=turn.number)
        if turn.superseded or self._current is not turn:
            return
        # Tell the customer, in a short spoken line, instead of going silent.
        await self._speak(turn, say, kind="notice")

    async def _speak(
        self, turn: _Turn, text: str | AsyncIterator[str], kind: Literal["reply", "prompt", "notice"] | None = None
    ) -> None:
        """Speak `text`, or the sentences of a reply that is still being written."""
        if kind is not None:
            turn.kind = kind
        if not self._speaker.available:
            if not isinstance(text, str):
                text = " ".join([s async for s in text])
            self._emit("text_only", turn=turn.number, text=text, reason="tts_unavailable")
            return self._finish_turn(turn)
        if isinstance(text, str):
            # Fixed prompts stay whole: callers may keep them ready as complete sentences.
            streaming = self.config.stream_speech
            cut = turn.kind == "reply" and not streaming
            sentences = speech_parts(text) if cut else split_sentences(text) or [text]
            source: AsyncIterator[str] = _iterate(sentences)
        else:
            sentences, source = [], text
        total = 0
        tts_started = time.perf_counter()
        async for sentence in source:
            total += 1
            if turn.cancel.cancelled:
                break
            t0 = time.perf_counter()
            spoken = False  # some of this sentence was sent
            try:
                async with aclosing(self._speech(sentence, turn)) as pieces:
                    async for audio in pieces:
                        if turn.cancel.cancelled or self._current is not turn:
                            break
                        if not turn.sent and not await self._start_speaking(turn, tts_started):
                            break
                        self._send_audio(turn, "" if spoken else sentence, audio, round((time.perf_counter() - t0) * 1000, 1))
                        spoken = True
            except TTSCancelledError:
                break
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self._error(getattr(exc, "code", "tts_failed"), "Speech generation failed; the reply is shown as text.", turn=turn.number)
                rest = sentences[total - 1 :] if sentences else [sentence, *[s async for s in source]]
                self._emit("text_only", turn=turn.number, text=" ".join(rest), reason="tts_failed")
                break
            if turn.cancel.cancelled or self._current is not turn:
                break
        turn.synthesis_done = True
        if turn.sent:
            self._log(
                "tts_completed",
                turn.number,
                duration_ms=round((time.perf_counter() - tts_started) * 1000, 1),
                data={"sentences": sum(1 for s in turn.sent if s.text), "of": max(total, len(sentences)), "audio_s": round(sum(s.duration_s for s in turn.sent), 2)},
            )
            self._emit_metrics(turn)
            await self._wait_for_playback(turn)
        self._finish_turn(turn)

    async def _speech(self, sentence: str, turn: _Turn) -> AsyncGenerator[SpokenAudio]:
        if not self.config.stream_speech:
            yield await self._speaker.speak(sentence, turn.cancel)
            return
        async with aclosing(self._speaker.stream(sentence, turn.cancel)) as pieces:
            async for piece in pieces:
                yield piece

    async def _start_speaking(self, turn: _Turn, tts_started: float) -> bool:
        """The first audio of a turn is ready. False if it is no longer wanted."""
        delay = self.config.response_delay_ms / 1000 - (time.perf_counter() - turn.ended_at)
        if delay > 0:
            await asyncio.sleep(delay)
            if turn.cancel.cancelled or self._current is not turn:
                return False
        self._set_state(State.AI_SPEAKING)
        first_ms = round((time.perf_counter() - tts_started) * 1000, 1)
        response_ms = round((time.perf_counter() - turn.ended_at) * 1000, 1)
        turn.metrics.update(tts_first_ms=first_ms, response_ms=response_ms)
        self._log("tts_started", turn.number, duration_ms=first_ms, data={"kind": turn.kind, "response_ms": response_ms})
        return True

    def _send_audio(self, turn: _Turn, sentence: str, audio: Any, tts_ms: float) -> None:
        self._seq += 1
        now = time.perf_counter()
        start = max(now, self._expected_end)
        if not sentence and now > self._expected_end:  # the rest of a sentence came too late
            self._log("speech_gap", turn.number, duration_ms=round((now - self._expected_end) * 1000, 1))
        self._expected_end = start + audio.duration_s
        turn.sent.append(_Sent(self._seq, sentence, audio.duration_s, start))
        self._emit(
            "audio",
            turn=turn.number,
            seq=self._seq,
            text=sentence,
            format=audio.format,
            sample_rate=audio.sample_rate,
            duration_s=audio.duration_s,
            tts_ms=tts_ms,
            data=base64.b64encode(audio.data).decode("ascii"),
        )

    async def _wait_for_playback(self, turn: _Turn) -> None:
        last = turn.sent[-1].seq
        turn.metrics["last_seq"] = last
        timeout = max(0.0, self._expected_end - time.perf_counter()) + self.config.playback_grace_s
        try:
            await asyncio.wait_for(turn.playback_done.wait(), timeout=timeout)
        except TimeoutError:
            self._log("playback_unconfirmed", turn.number, data={"waited_s": round(timeout, 2)})

    def _finish_turn(self, turn: _Turn) -> None:
        if self._current is not turn or turn.superseded or turn.interrupted:
            return
        self._current = None
        if self.state in (State.PROCESSING, State.AI_SPEAKING):
            self._set_state(State.LISTENING)
        if turn.ends_session:
            self._spawn(self.close(turn.end_reason))

    def _emit_metrics(self, turn: _Turn) -> None:
        m = turn.metrics
        response_ms = m.get("response_ms")
        self._emit(
            "turn_metrics",
            turn=turn.number,
            kind=turn.kind,
            stt_ms=m.get("stt_ms"),
            llm_ms=m.get("llm_ms"),
            tts_first_ms=m.get("tts_first_ms"),
            response_ms=response_ms,
            # Time since the customer's last word: the endpointer waited end_silence_ms first.
            from_last_word_ms=(
                round(response_ms + self.config.endpoint.end_silence_ms, 1)
                if isinstance(response_ms, (int, float)) and turn.kind == "reply"
                else None
            ),
        )

    # --- playback acknowledgements -------------------------------------------------------

    def _on_playback(self, event: dict[str, Any]) -> None:
        seq, what = event.get("seq"), event.get("event")
        turn = self._current
        if turn is None or not isinstance(seq, int) or not any(s.seq == seq for s in turn.sent):
            return  # late acknowledgement for audio that no longer matters
        if what == "started":
            turn.started_seqs.add(seq)
        elif what in ("ended", "error"):
            if what == "error":
                self._log("playback_failed", turn.number, data={"seq": seq, "error": str(event.get("error", ""))[:120]})
            turn.started_seqs.add(seq)
            if turn.synthesis_done and seq == turn.sent[-1].seq:
                turn.playback_done.set()

    # --- silence --------------------------------------------------------------------------

    def _on_customer_silent(self) -> None:
        if self._reprompts >= self.config.max_reprompts:
            self._log("customer_silent", data={"action": "end", "reprompts": self._reprompts})
            if self.config.silence_goodbye_text and not self._goodbye_said:
                self._goodbye_said = True
                self._say(self.config.silence_goodbye_text, protected=True, ends_session=True, end_reason="customer_silent")
                return
            self._spawn(self.close("customer_silent"))
            return
        self._reprompts += 1
        self._log("customer_silent", data={"action": "reprompt", "reprompts": self._reprompts})
        self._say(self.config.reprompt_text)

    def _say(self, text: str, *, protected: bool = False, ends_session: bool = False, end_reason: str = "opening_finished") -> None:
        self._turn_counter += 1
        turn = _Turn(self._turn_counter, "prompt", protected=protected, ends_session=ends_session, end_reason=end_reason)
        self._current = turn
        self._set_state(State.PROCESSING)
        turn.task = asyncio.create_task(self._run_prompt(turn, text))

    async def _run_prompt(self, turn: _Turn, text: str) -> None:
        try:
            await self._speak(turn, text)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("Prompt failed")
            self._finish_turn(turn)

    # --- helpers ------------------------------------------------------------------------

    async def _drain_before_reply(self) -> None:
        tasks, self._before_next_reply = self._before_next_reply, []
        if tasks:
            await asyncio.wait(tasks, timeout=self.config.response_timeout_s)

    def _set_state(self, new: State) -> None:
        old = self.state
        if new is old:
            return
        if new not in _ALLOWED.get(old, set()):
            self._unexpected(f"transition to {new.value}", old)
        self.state = new
        if old is State.AI_SPEAKING:
            self._log(
                "ai_speaking_ended",
                data={
                    "to": new.value,
                    "line_peak": round(getattr(self, "_talk_over_peak", 0.0), 2),
                    "line_speech_ms": getattr(self, "_talk_over_ms", 0),
                },
            )
            self._talk_over_peak, self._talk_over_ms = 0.0, 0
        if new is State.LISTENING:
            self._quiet_ms = 0
        self._emit("state", state=new.value, previous=old.value)

    def _unexpected(self, what: str, state: State) -> None:
        logger.warning("Unexpected %s in state %s", what, state.value, extra={"session_id": str(self.session_id)})
        self._log("unexpected_state", data={"what": what, "state": state.value})

    def report_error(self, code: str, message: str) -> None:
        """For the transport: tell the client about a bad message without ending the session."""
        self._error(code, message)

    def _error(self, code: str, message: str, *, turn: int | None = None) -> None:
        self._emit("error", code=code, message=message, turn=turn, recoverable=True)
        self._log("error", turn, data={"code": code})

    def _emit(self, kind: str, /, **payload: Any) -> None:
        self.outbox.put_nowait({"type": kind, **payload})

    def _log(self, event_type: str, turn: int | None = None, *, duration_ms: float | None = None, data: dict[str, Any] | None = None) -> None:
        record = EventRecord(
            session_id=self.session_id,
            conversation_id=self.conversation_id,
            turn=turn,
            event_type=event_type,
            state=self.state.value,
            duration_ms=duration_ms,
            data=data or {},
        )
        try:
            self._events.record(record)
        except Exception:  # noqa: BLE001
            logger.exception("Could not record a conversation event")
        logger.info(
            "voice %s",
            event_type,
            extra={"session_id": str(self.session_id), "turn": turn, "duration_ms": duration_ms, **(data or {})},
        )

    def _spawn(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        return task



async def _iterate(items: list[str]) -> AsyncIterator[str]:
    for item in items:
        yield item


__all__ = ["EngineConfig", "State", "VoiceSession"]
