"""Text-to-speech endpoints."""

from __future__ import annotations

import base64

from fastapi import APIRouter, Response, status

from app.ai.providers import LLMError
from app.ai.runtime import ConversationServiceDep
from app.api.deps import SettingsDep
from app.api.v1.endpoints.ai import _chat_response
from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.tts.audio import MIME_TYPES
from app.tts.providers.base import TTSError, TTSStreamingNotSupportedError, VoiceProfile
from app.tts.schemas import (
    AudioRead,
    SynthesisTimingRead,
    SynthesizeRequest,
    SynthesizeResponse,
    TTSChatRequest,
    TTSChatResponse,
    TTSErrorRead,
    TTSHealthResponse,
    VoiceControlsRead,
    VoiceRead,
    VoicesResponse,
)
from app.tts.service import SynthesisOutcome, SynthesisRequest
from app.tts.runtime import TTSServiceDep

logger = get_logger(__name__)

router = APIRouter(prefix="/tts", tags=["text-to-speech"])

# Profiles the product wants; reported as unavailable when the model lacks them.
_TARGET_PROFILES = (
    ("american", "male"),
    ("american", "female"),
    ("british", "male"),
    ("british", "female"),
)


def _voice(v: VoiceProfile) -> VoiceRead:
    return VoiceRead(
        id=v.id,
        label=v.label,
        language=v.language,
        accent=v.accent,
        gender=v.gender,
        description=v.description,
        accent_source=v.accent_source,
    )


def _response(o: SynthesisOutcome) -> SynthesizeResponse:
    return SynthesizeResponse(
        audio=AudioRead(
            format=o.audio.format,
            mime_type=o.audio.mime_type,
            sample_rate=o.audio.sample_rate,
            duration_s=o.audio.duration_s,
            size_bytes=len(o.audio.data),
            audio_base64=base64.b64encode(o.audio.data).decode("ascii"),
        ),
        text=o.text,
        voice=_voice(o.voice),
        language=o.language,
        speed=o.speed,
        chunks=o.chunks,
        timing=SynthesisTimingRead(
            processing_ms=o.processing_ms,
            model_ms=o.model_ms,
            first_chunk_ms=o.first_chunk_ms,
            real_time_factor=o.real_time_factor,
        ),
        provider=o.provider,
        model=o.model,
        device=o.device,
    )


@router.post(
    "/synthesize",
    response_model=SynthesizeResponse,
    summary="Turn text into speech",
    responses={
        200: {"content": {m: {} for m in MIME_TYPES.values()}, "description": 'Audio bytes when response="audio"'},
        422: {"description": "Empty/too long text, unknown voice, invalid audio settings"},
        503: {"description": "Model not downloaded, failed to load, or busy"},
        504: {"description": "Generation timed out"},
    },
)
async def synthesize(body: SynthesizeRequest, tts: TTSServiceDep) -> SynthesizeResponse | Response:
    outcome = await tts.synthesize(
        SynthesisRequest(
            text=body.text,
            voice=body.voice,
            language=body.language,
            speed=body.speed,
            format=body.format,
            sample_rate=body.sample_rate,
        )
    )
    if body.response == "audio":
        return Response(
            content=outcome.audio.data,
            media_type=outcome.audio.mime_type,
            headers={
                "X-Audio-Duration": str(outcome.audio.duration_s),
                "X-Audio-Sample-Rate": str(outcome.audio.sample_rate),
                "X-Processing-Ms": str(outcome.processing_ms),
                "X-TTS-Provider": outcome.provider,
                "X-TTS-Model": outcome.model,
                "X-TTS-Voice": outcome.voice.id,
                "Content-Disposition": f'inline; filename="speech.{outcome.audio.format}"',
            },
        )
    return _response(outcome)


@router.post(
    "/stream",
    status_code=status.HTTP_501_NOT_IMPLEMENTED,
    summary="Streaming synthesis (only for providers that really stream)",
    responses={501: {"description": "The configured provider cannot stream audio"}},
)
async def stream(body: SynthesizeRequest, tts: TTSServiceDep) -> Response:
    if not tts.provider.controls.streaming:
        raise TTSStreamingNotSupportedError(
            f"The {tts.provider.name} provider generates complete audio only (the qwen-tts package has no "
            "streaming output), so streaming is not offered. Use POST /api/v1/tts/synthesize.",
        )
    raise TTSStreamingNotSupportedError("Streaming is not implemented for this provider yet.")


@router.post(
    "/chat",
    response_model=TTSChatResponse,
    summary="Customer text → AI brain → spoken reply",
)
async def chat_and_speak(
    body: TTSChatRequest, tts: TTSServiceDep, conversations: ConversationServiceDep
) -> TTSChatResponse:
    # Check the voice before spending time on the AI reply.
    tts.resolve_voice(body.voice, None)
    turn = await conversations.chat(
        body.message, conversation_id=body.conversation_id, mode=body.mode, channel=body.channel
    )
    chat = _chat_response(turn)
    try:
        outcome = await tts.synthesize(
            SynthesisRequest(text=chat.reply.content, voice=body.voice, speed=body.speed, format=body.format)
        )
    except (TTSError, AppError, LLMError) as exc:
        logger.warning("Speech for AI reply failed", extra={"error_code": exc.code})
        return TTSChatResponse(chat=chat, speech=None, tts_error=TTSErrorRead(code=exc.code, message=exc.message))
    return TTSChatResponse(chat=chat, speech=_response(outcome))


@router.get(
    "/health",
    response_model=TTSHealthResponse,
    summary="TTS model availability and device",
    responses={503: {"model": TTSHealthResponse, "description": "Model not downloaded or failed to load"}},
)
async def tts_health(tts: TTSServiceDep, settings: SettingsDep, response: Response) -> TTSHealthResponse:
    s = await tts.status()
    if not s.ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return TTSHealthResponse(
        status="ok" if s.ready else "unavailable",
        ready=s.ready,
        provider=s.provider,
        model=s.model,
        model_available=s.model_available,
        model_loaded=s.model_loaded,
        device_requested=s.device_requested,
        device=s.device,
        dtype=s.dtype,
        sample_rate=s.native_sample_rate,
        voices=len(tts.voices()),
        streaming=tts.provider.controls.streaming,
        max_text_chars=settings.tts_max_text_chars,
        message=s.message,
    )


@router.get("/voices", response_model=VoicesResponse, summary="Voices the current model can really produce")
async def voices(tts: TTSServiceDep, settings: SettingsDep) -> VoicesResponse:
    available = tts.voices()
    have = {(v.accent, v.gender) for v in available}
    c = tts.provider.controls
    return VoicesResponse(
        provider=tts.provider.name,
        model=getattr(tts.provider, "model_name", settings.tts_model),
        default_voice=settings.tts_default_voice,
        voices=[_voice(v) for v in available],
        controls=VoiceControlsRead(speed=c.speed, pitch=c.pitch, expressiveness=c.expressiveness, streaming=c.streaming),
        formats=list(MIME_TYPES),
        unavailable_profiles=[f"{a} {g}" for a, g in _TARGET_PROFILES if (a, g) not in have],
    )
