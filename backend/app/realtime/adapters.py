"""The engine's ports implemented with the existing STT, AI brain and TTS services."""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing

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
        return Transcript(text=text, language=result.language, low_confidence=result.has_low_confidence)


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
