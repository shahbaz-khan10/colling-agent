"""The engine's ports implemented with the existing STT, AI brain and TTS services."""

from __future__ import annotations

import asyncio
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
from app.stt.service import STTService
from app.tts.providers.base import CancellationToken
from app.tts.service import SynthesisRequest, TTSService


class STTTranscriber:
    def __init__(self, stt: STTService, language: str | None = None) -> None:
        self._stt = stt
        self._language = language

    async def transcribe(self, samples: np.ndarray) -> Transcript:
        result = await self._stt.transcribe_samples(samples, language=self._language)
        text = "" if result.no_speech else result.text.strip()
        unclear = bool(text) and unclear_result(result, self._stt.settings.stt_unclear_logprob)
        if (folder := self._stt.settings.stt_capture_path) is not None:
            days = self._stt.settings.stt_capture_retention_days
            await asyncio.to_thread(_capture, folder, samples, result, unclear, days)
        return Transcript(
            text=text, language=result.language, low_confidence=result.has_low_confidence, unclear=unclear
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
                    )

    async def record_interruption(
        self, conversation_id: uuid.UUID, assistant_message_id: uuid.UUID, spoken_text: str
    ) -> None:
        await self._conversations.store.record_interruption(conversation_id, assistant_message_id, spoken_text)

    async def discard(
        self, conversation_id: uuid.UUID, user_message_id: uuid.UUID, assistant_message_id: uuid.UUID
    ) -> None:
        await self._conversations.store.discard_exchange(conversation_id, user_message_id, assistant_message_id)


class TTSSpeaker:
    def __init__(self, tts: TTSService, *, voice: str | None, speed: float | None, available: bool) -> None:
        self._tts = tts
        self._voice = voice
        self._speed = speed
        self.available = available

    async def stream(self, text: str, cancel: CancellationToken) -> AsyncGenerator[SpokenAudio]:
        request = SynthesisRequest(text=text, voice=self._voice, speed=self._speed, format="wav")
        started = time.perf_counter()
        async with aclosing(self._tts.stream(request, cancel=cancel)) as pieces:
            async for p in pieces:
                yield SpokenAudio(p.data, p.format, p.sample_rate, p.duration_s, (time.perf_counter() - started) * 1000)

    async def speak(self, text: str, cancel: CancellationToken) -> SpokenAudio:
        out = await self._tts.synthesize(
            SynthesisRequest(text=text, voice=self._voice, speed=self._speed, format="wav"), cancel=cancel
        )
        return SpokenAudio(
            data=out.audio.data,
            format=out.audio.format,
            sample_rate=out.audio.sample_rate,
            duration_s=out.audio.duration_s,
            processing_ms=out.processing_ms,
        )
