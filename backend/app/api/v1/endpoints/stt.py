"""Speech-to-text endpoints."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request, Response, status
from starlette.datastructures import UploadFile

from app.ai.providers import LLMError
from app.ai.runtime import ConversationServiceDep
from app.api.deps import SettingsDep
from app.api.v1.endpoints.ai import _chat_response
from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.models import ConversationChannel, ResponseMode
from app.stt.audio import SUPPORTED_FORMATS
from app.stt.providers.faster_whisper_provider import download_command
from app.stt.runtime import STTServiceDep
from app.stt.schemas import (
    AIErrorRead,
    SegmentRead,
    STTFormat,
    STTHealthResponse,
    STTModelsResponse,
    TranscribeResponse,
    TranscriptionRead,
)

logger = get_logger(__name__)

router = APIRouter(prefix="/stt", tags=["speech-to-text"])


class STTRequestError(AppError):
    status_code = 422
    code = "validation_error"


def _bool(value: Any, name: str) -> bool:
    if value is None or value == "":
        return False
    text = str(value).strip().lower()
    if text in ("true", "1", "yes", "on"):
        return True
    if text in ("false", "0", "no", "off"):
        return False
    raise STTRequestError(f"'{name}' must be true or false.")


def _enum(value: Any, cls: type, name: str) -> Any:
    if value in (None, ""):
        return None
    try:
        return cls(str(value))
    except ValueError:
        allowed = ", ".join(m.value for m in cls)  # type: ignore[attr-defined]
        raise STTRequestError(f"'{name}' must be one of: {allowed}.") from None


_MULTIPART_SCHEMA = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {
                        "file": {"type": "string", "format": "binary", "description": "Audio file"},
                        "language": {"type": "string", "description": '"auto" or a code like "en" (default: STT_LANGUAGE)'},
                        "ai_reply": {"type": "boolean", "default": False, "description": "Also send the transcript to the AI brain"},
                        "conversation_id": {"type": "string", "format": "uuid", "description": "Continue this AI conversation"},
                        "mode": {"type": "string", "enum": ["phone", "chat"], "description": "Mode for a new conversation"},
                        "channel": {"type": "string", "enum": ["playground", "api", "phone"], "default": "api"},
                    },
                }
            }
        },
    }
}


@router.post(
    "/transcribe",
    response_model=TranscribeResponse,
    summary="Transcribe an audio file (optionally get the AI's reply)",
    openapi_extra=_MULTIPART_SCHEMA,
    responses={
        413: {"description": "File too large"},
        415: {"description": "Unsupported audio format"},
        422: {"description": "Empty, damaged or too long audio; invalid fields"},
        503: {"description": "Speech model not downloaded or failed to load"},
    },
)
async def transcribe(
    request: Request, stt: STTServiceDep, conversations: ConversationServiceDep
) -> TranscribeResponse:
    # Parsed here (not by FastAPI) so upload-limit errors keep their own status code.
    content_type = request.headers.get("content-type", "")
    if not content_type.startswith("multipart/form-data"):
        raise STTRequestError("Send the audio as multipart/form-data with a 'file' field.")
    async with request.form(max_files=1, max_fields=10) as form:
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise STTRequestError("The 'file' field with an audio file is required.")
        ai_reply = _bool(form.get("ai_reply"), "ai_reply")
        mode = _enum(form.get("mode"), ResponseMode, "mode")
        channel = _enum(form.get("channel"), ConversationChannel, "channel") or ConversationChannel.API
        raw_cid = form.get("conversation_id")
        conversation_id = None
        if raw_cid not in (None, ""):
            try:
                conversation_id = uuid.UUID(str(raw_cid))
            except ValueError:
                raise STTRequestError("'conversation_id' must be a UUID.") from None
        language = form.get("language")
        if language is not None and not isinstance(language, str):
            raise STTRequestError("'language' must be text.")
        if conversation_id is not None:
            # Fail before transcribing if the conversation does not exist.
            await conversations.store.get(conversation_id)

        outcome = await stt.transcribe_upload(upload.read, filename=upload.filename, language=language or None)

    r = outcome.result
    transcription = TranscriptionRead(
        text=r.text,
        no_speech=r.no_speech,
        has_low_confidence=r.has_low_confidence,
        language=r.language,
        language_probability=r.language_probability,
        audio_duration_s=r.audio_duration_s if r.audio_duration_s is not None else outcome.audio.duration_s,
        speech_duration_s=r.speech_duration_s,
        processing_ms=outcome.processing_ms,
        total_ms=outcome.total_ms,
        model=r.model,
        device=r.device,
        compute_type=r.compute_type,
        detected_format=outcome.detected_format,
        segments=[SegmentRead(**s.__dict__) for s in r.segments],
    )
    response = TranscribeResponse(transcription=transcription, ai_requested=ai_reply, ai_response=None)
    if not ai_reply:
        return response
    if r.no_speech:
        response.ai_skipped_reason = "no_speech"
        return response
    # Reuse the Phase 2 brain unchanged: same memory, prompts and guardrails.
    try:
        turn = await conversations.chat(r.text, conversation_id=conversation_id, mode=mode, channel=channel)
        response.ai_response = _chat_response(turn)
    except (LLMError, AppError) as exc:
        logger.warning("AI reply after transcription failed", extra={"error_code": exc.code})
        response.ai_error = AIErrorRead(code=exc.code, message=exc.message)
    return response


@router.get(
    "/health",
    response_model=STTHealthResponse,
    summary="Speech model availability and device",
    responses={503: {"model": STTHealthResponse, "description": "Model not downloaded or failed to load"}},
)
async def stt_health(stt: STTServiceDep, settings: SettingsDep, response: Response) -> STTHealthResponse:
    s = await stt.status()
    ready = s.ready
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return STTHealthResponse(
        status="ok" if ready else "unavailable",
        ready=ready,
        provider=s.provider,
        model=s.model,
        model_available=s.model_available,
        model_loaded=s.model_loaded,
        device_requested=s.device_requested,
        device=s.device,
        compute_type=s.compute_type,
        language=settings.stt_language,
        vad_filter=settings.stt_vad_filter,
        max_file_mb=settings.stt_max_file_mb,
        max_duration_seconds=settings.stt_max_duration_seconds,
        message=s.message,
    )


@router.get("/models", response_model=STTModelsResponse, summary="Model choices and supported formats")
async def stt_models(stt: STTServiceDep, settings: SettingsDep) -> STTModelsResponse:
    s = await stt.status()
    return STTModelsResponse(
        provider=s.provider,
        configured_model=s.model,
        configured_model_available=s.model_available,
        supported_models=stt.supported_models(),
        supported_formats=[
            STTFormat(id=fid, label=label, extensions=list(exts)) for fid, (label, exts) in SUPPORTED_FORMATS.items()
        ],
        download_command=download_command(settings.stt_model),
    )
