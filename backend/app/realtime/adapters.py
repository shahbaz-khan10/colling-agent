"""The engine's ports implemented with the existing STT, AI brain and TTS services."""

from __future__ import annotations

import asyncio
import logging
import re
import json
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import aclosing
from typing import Any

import numpy as np

from app.ai.services import ConversationService
from app.models import ConversationChannel, ResponseMode
from app.realtime.ports import BrainReply, SpokenAudio, Transcript
from app.stt.roman import has_devanagari, to_roman
from app.stt.speaker import SpeakerLock
from app.stt.service import STTService
from app.tts.providers.base import CancellationToken
from app.tts.service import SynthesisRequest, TTSService


logger = logging.getLogger("app.realtime")


class STTTranscriber:
    def __init__(
        self, stt: STTService, language: str | None = None, language_for: Callable[[], str | None] | None = None,
        speaker_lock: SpeakerLock | None = None, other_speaker: str = "ignore",
    ) -> None:
        """`language_for`: asked before each message, for a language that follows the call
        (Roman Urdu); None from it means `language`. `speaker_lock`: this call's customer voice;
        a message in another voice is dropped ("ignore") or marked unclear ("ask")."""
        self._stt = stt
        self._language = language
        self._language_for = language_for
        self._speaker = speaker_lock
        self._other_speaker = other_speaker

    async def transcribe(self, samples: np.ndarray) -> Transcript:
        language = (self._language_for() if self._language_for else None) or self._language
        result = await self._stt.transcribe_samples(samples, language=language)
        text = "" if result.no_speech else result.text.strip()
        if has_devanagari(text):
            text = to_roman(text).strip()  # Hindi script for spoken Urdu: written the way customers type it
        if text and not re.search(r"[^\W\d_]", text):
            text = ""  # no letter at all ("...", "ॐ ॐ"): noise, not words to answer
        unclear = bool(text) and unclear_result(result, self._stt.settings.stt_unclear_logprob)
        other, similarity = False, None
        if text and self._speaker is not None:
            try:
                verdict = await asyncio.to_thread(self._speaker.judge, samples, can_enroll=not unclear)
            except Exception:  # noqa: BLE001 - never lose a customer's words to the voice check
                logger.exception("The speaker check failed")
                verdict = "skipped"
            similarity = self._speaker.last_similarity
            if verdict == "other":
                other = True
                if self._other_speaker == "ask":
                    unclear = True
                else:
                    text = ""
        if (folder := self._stt.settings.stt_capture_path) is not None:
            days = self._stt.settings.stt_capture_retention_days
            await asyncio.to_thread(_capture, folder, samples, result, unclear, days)
        return Transcript(
            text=text, language=result.language, low_confidence=result.has_low_confidence, unclear=unclear,
            other_speaker=other, speaker_similarity=similarity,
        )


def unclear_result(result: Any, threshold: float) -> bool:
    """The words' log-probability, averaged over the segments by their length, is below
    `threshold`: Whisper was guessing, so its text must not be answered as if it were heard."""
    scored = [(max(s.end - s.start, 0.1), s.avg_logprob) for s in result.segments if s.avg_logprob is not None]
    if not scored:
        return False
    weight = sum(w for w, _ in scored)
    return sum(w * lp for w, lp in scored) / weight < threshold


def expire_captures(folder: Path, days: int, now: float | None = None) -> int:
    """Removes this folder's own recordings (.wav/.json) older than `days`. 0 = keep all."""
    if days <= 0 or not folder.is_dir():
        return 0
    limit = (now or time.time()) - days * 86_400
    removed = 0
    for f in folder.iterdir():
        if f.suffix in (".wav", ".json") and f.is_file() and f.stat().st_mtime < limit:
            f.unlink()
            removed += 1
    return removed


def _capture(folder: Path, samples: np.ndarray, result: Any, unclear: bool, retention_days: int = 0) -> None:
    """One utterance as Whisper received it, with what it heard (consented test recordings only).
    No phone number or caller identity is stored with it."""
    import soundfile as sf

    folder.mkdir(parents=True, exist_ok=True)
    expire_captures(folder, retention_days)
    name = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
    sf.write(folder / f"{name}.wav", np.clip(samples, -1, 1), 16_000, subtype="PCM_16")
    info = {
        "heard": result.text, "unclear": unclear, "model": result.model,
        "segments": [{"text": s.text, "avg_logprob": s.avg_logprob, "no_speech_prob": s.no_speech_prob}
                     for s in result.segments],
    }
    (folder / f"{name}.json").write_text(json.dumps(info, indent=1), encoding="utf-8")


def _language(message: Any) -> str | None:
    """The language the sales engine chose for this reply."""
    return ((getattr(message, "meta", None) or {}).get("sales") or {}).get("language")


def _ends_call(message: Any) -> bool:
    """The sales engine said goodbye with this reply (after a second no, for example)."""
    return bool(((getattr(message, "meta", None) or {}).get("sales") or {}).get("end_call"))


class ConversationBrain:
    def __init__(
        self,
        conversations: ConversationService,
        *,
        channel: ConversationChannel = ConversationChannel.VOICE,
        call_context: str | None = None,
    ) -> None:
        self._conversations = conversations
        self._channel = channel
        self._call_context = call_context

    async def reply(
        self, text: str, conversation_id: uuid.UUID | None, before_commit: Callable[[], bool]
    ) -> BrainReply:
        turn = await self._conversations.chat(
            text,
            conversation_id=conversation_id,
            mode=ResponseMode.PHONE,
            channel=self._channel,
            before_commit=before_commit,
            call_context=self._call_context,
        )
        return BrainReply(
            conversation_id=turn.conversation.id,
            user_message_id=turn.user_message.id,
            assistant_message_id=turn.assistant_message.id,
            text=turn.assistant_message.content,
            model=turn.assistant_message.model,
            latency_ms=turn.total_ms,
            end_call=_ends_call(turn.assistant_message),
            language=_language(turn.assistant_message),
        )

    async def reply_stream(
        self, text: str, conversation_id: uuid.UUID | None, before_commit: Callable[[], bool]
    ) -> AsyncIterator[str | BrainReply]:
        """The reply sentence by sentence as the model writes it (each already checked by the
        guardrails), then the saved BrainReply. Falls back to one piece when streaming is off."""
        if not self._conversations.llm.streaming_enabled:
            answered = await self.reply(text, conversation_id, before_commit)
            yield answered.text
            yield answered
            return
        async with aclosing(
            self._conversations.chat_stream(
                text,
                conversation_id=conversation_id,
                mode=ResponseMode.PHONE,
                channel=self._channel,
                before_commit=before_commit,
                call_context=self._call_context,
            )
        ) as events:
            async for kind, value in events:
                if kind == "delta":
                    yield value
                elif kind == "done":
                    yield BrainReply(
                        conversation_id=value.conversation.id,
                        user_message_id=value.user_message.id,
                        assistant_message_id=value.assistant_message.id,
                        text=value.assistant_message.content,
                        model=value.assistant_message.model,
                        latency_ms=value.total_ms,
                        end_call=_ends_call(value.assistant_message),
                        language=_language(value.assistant_message),
                    )

    async def record_interruption(
        self, conversation_id: uuid.UUID, assistant_message_id: uuid.UUID, spoken_text: str
    ) -> None:
        await self._conversations.store.record_interruption(conversation_id, assistant_message_id, spoken_text)

    async def discard(
        self, conversation_id: uuid.UUID, user_message_id: uuid.UUID, assistant_message_id: uuid.UUID
    ) -> None:
        await self._conversations.store.discard_exchange(conversation_id, user_message_id, assistant_message_id)


URDU_LANGUAGES = frozenset({"roman_ur", "ur"})


class TTSSpeaker:
    def __init__(
        self,
        tts: TTSService,
        *,
        voice: str | None,
        speed: float | None,
        available: bool,
        urdu: TTSService | None = None,
        urdu_voice: str | None = None,
        language_for: Callable[[], str] | None = None,
    ) -> None:
        """`urdu`: the voice for Roman Urdu, used while `language_for()` says the call is in it."""
        self._tts = tts
        self._voice = voice
        self._speed = speed
        self._urdu = urdu
        self._urdu_voice = urdu_voice
        self._language_for = language_for
        self.available = available

    def urdu(self, language: str | None = None) -> bool:
        """Whether the Urdu voice speaks now (or for `language`)."""
        if self._urdu is None:
            return False
        lang = language or (self._language_for() if self._language_for else None)
        return lang in URDU_LANGUAGES

    def key(self, text: str, language: str | None = None) -> str:
        """What a remembered recording of `text` is filed under: the same words in another voice differ."""
        return f"ur|{text}" if self.urdu(language) else text

    def _request(self, text: str) -> tuple[TTSService, SynthesisRequest]:
        if self.urdu():
            assert self._urdu is not None
            return self._urdu, SynthesisRequest(text=text, voice=self._urdu_voice, format="wav")
        return self._tts, SynthesisRequest(text=text, voice=self._voice, speed=self._speed, format="wav")

    async def stream(self, text: str, cancel: CancellationToken) -> AsyncGenerator[SpokenAudio]:
        tts, request = self._request(text)
        started = time.perf_counter()
        async with aclosing(tts.stream(request, cancel=cancel)) as pieces:
            async for p in pieces:
                yield SpokenAudio(p.data, p.format, p.sample_rate, p.duration_s, (time.perf_counter() - started) * 1000)

    async def speak(self, text: str, cancel: CancellationToken) -> SpokenAudio:
        tts, request = self._request(text)
        out = await tts.synthesize(request, cancel=cancel)
        return SpokenAudio(
            data=out.audio.data,
            format=out.audio.format,
            sample_rate=out.audio.sample_rate,
            duration_s=out.audio.duration_s,
            processing_ms=out.processing_ms,
        )
