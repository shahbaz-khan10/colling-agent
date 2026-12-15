"""Real-time voice conversation over WebSocket (Phase 5).

Protocol (one WebSocket per conversation):
- client → server, first message: JSON {"type": "start", "conversation_id"?, "voice"?, "speed"?}
- client → server, audio: binary frames of 16-bit little-endian mono PCM at 16 kHz
- client → server, JSON: {"type": "playback", "event": "started"|"ended"|"error", "seq": n},
  {"type": "stop"}, {"type": "ping"}
- server → client, JSON events: ready, state, speech_started, speech_ended, transcript,
  waiting_for_more, ai_reply, audio (base64 WAV per sentence), stop_playback,
  turn_metrics, text_only, ignored, error, ended
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

from fastapi import APIRouter, Query, Request, WebSocket, WebSocketDisconnect, status
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.ai.runtime import AIRuntime
from app.ai.services import ConversationNotFoundError
from app.core.exceptions import error_response
from app.core.logging import get_logger
from app.realtime.adapters import ConversationBrain, STTTranscriber, TTSSpeaker
from app.realtime.engine import VoiceSession
from app.realtime.events import read_events
from app.realtime.runtime import RealtimeRuntime
from app.realtime.schemas import (
    ComponentStatus,
    ConversationEventRead,
    ConversationEventsResponse,
    RealtimeHealthResponse,
    RealtimeSettingsRead,
    StartMessage,
)
from app.stt.service import STTService
from app.tts.service import TTSService

logger = get_logger(__name__)

router = APIRouter(prefix="/realtime", tags=["real-time conversation"])

WS_PATH = "/api/v1/realtime/ws"
_MAX_AUDIO_MESSAGE = 64 * 1024  # ~2 s of 16 kHz PCM; clients send ~20-100 ms at a time
_START_TIMEOUT_S = 15
_CLOSE_TRY_AGAIN = 1013
_CLOSE_POLICY = 1008


async def _component_status(app: Any) -> dict[str, ComponentStatus]:
    rt: RealtimeRuntime = app.state.realtime
    stt: STTService = app.state.stt.service
    tts: TTSService = app.state.tts.service
    ai: AIRuntime = app.state.ai

    st = await stt.status()
    tt = await tts.status()
    try:
        llm = await ai.llm.status()
        ai_ready, ai_detail = llm.status == "ok", llm.message or llm.model
    except Exception as exc:  # noqa: BLE001
        ai_ready, ai_detail = False, type(exc).__name__
    return {
        "vad": ComponentStatus(ready=rt.vad_ready, detail=rt.vad_error or rt.vad_name),
        "stt": ComponentStatus(ready=st.ready, detail=st.load_error or st.message or st.model),
        "ai": ComponentStatus(ready=ai_ready, detail=ai_detail),
        "tts": ComponentStatus(ready=tt.ready, detail=tt.load_error or tt.message or tt.model),
    }


@router.get("/health", response_model=RealtimeHealthResponse, summary="Readiness of the voice conversation engine")
async def realtime_health(request: Request) -> JSONResponse:
    rt: RealtimeRuntime = request.app.state.realtime
    parts = await _component_status(request.app)
    required = all(parts[k].ready for k in ("vad", "stt", "ai"))
    overall = "ok" if required and parts["tts"].ready else ("degraded" if required else "unavailable")
    message = None
    if overall == "degraded":
        message = "Text-to-speech is not available: replies will be shown as text only."
    elif overall == "unavailable":
        missing = [k for k in ("vad", "stt", "ai") if not parts[k].ready]
        message = f"Voice conversations need: {', '.join(missing)}."
    s = rt.settings
    body = RealtimeHealthResponse(
        status=overall,
        **parts,
        active_sessions=len(rt.sessions),
        max_sessions=s.conv_max_sessions,
        websocket_path=WS_PATH,
        audio_format="pcm_s16le, 16000 Hz, mono",
        settings=RealtimeSettingsRead(
            end_silence_ms=s.conv_end_silence_ms,
            min_speech_ms=s.conv_min_speech_ms,
            pre_roll_ms=s.conv_pre_roll_ms,
            max_utterance_s=s.conv_max_utterance_s,
            incomplete_wait_ms=s.conv_incomplete_wait_ms,
            semantic_endpointing=s.conv_semantic_endpointing,
            barge_in_min_ms=s.conv_barge_in_min_ms,
            response_delay_ms=s.conv_response_delay_ms,
            response_timeout_s=s.conv_response_timeout_s,
            silence_timeout_s=s.conv_silence_timeout_s,
            max_reprompts=s.conv_max_reprompts,
        ),
        message=message,
    )
    code = status.HTTP_200_OK if overall != "unavailable" else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(body.model_dump(mode="json"), status_code=code)


@router.get("/events", response_model=ConversationEventsResponse, summary="Logged events of voice sessions")
async def list_events(
    session_id: uuid.UUID | None = Query(default=None),
    conversation_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=500, ge=1, le=2000),
) -> ConversationEventsResponse | JSONResponse:
    if session_id is None and conversation_id is None:
        return error_response(422, "missing_filter", "Give session_id or conversation_id.")
    rows = await read_events(session_id=session_id, conversation_id=conversation_id, limit=limit)
    return ConversationEventsResponse(items=[ConversationEventRead.model_validate(r) for r in rows])


async def _reject(ws: WebSocket, code: str, message: str, close_code: int = _CLOSE_POLICY) -> None:
    await ws.send_json({"type": "error", "code": code, "message": message, "recoverable": False})
    await ws.close(code=close_code)


@router.websocket("/ws")
async def voice_conversation(ws: WebSocket) -> None:
    app = ws.app
    rt: RealtimeRuntime = app.state.realtime
    settings = rt.settings

    origin = ws.headers.get("origin")
    if origin and origin.rstrip("/") not in settings.cors_origin_list:
        await ws.close(code=_CLOSE_POLICY)  # a web page from another site
        return
    await ws.accept()

    if len(rt.sessions) >= settings.conv_max_sessions:
        await _reject(ws, "too_many_sessions", "The voice engine is busy with other conversations.", _CLOSE_TRY_AGAIN)
        return
    try:
        raw = await asyncio.wait_for(ws.receive_text(), timeout=_START_TIMEOUT_S)
        start = StartMessage.model_validate_json(raw)
    except TimeoutError:
        await _reject(ws, "start_timeout", "Send a start message first.")
        return
    except (ValidationError, ValueError, KeyError) as exc:
        await _reject(ws, "invalid_start", f"Invalid start message: {str(exc)[:300]}")
        return
    except WebSocketDisconnect:
        return

    parts = await _component_status(app)
    missing = [k for k in ("vad", "stt", "ai") if not parts[k].ready]
    if missing:
        await _reject(ws, "engine_unavailable", f"Voice conversations need: {', '.join(missing)}.", _CLOSE_TRY_AGAIN)
        return
    ai: AIRuntime = app.state.ai
    tts: TTSService = app.state.tts.service
    if start.conversation_id is not None:
        try:
            await ai.conversations.store.get(start.conversation_id)
        except ConversationNotFoundError:
            await _reject(ws, "conversation_not_found", "That conversation does not exist.")
            return
    tts_available = parts["tts"].ready
    if tts_available:
        try:
            tts.resolve_voice(start.voice, None)
        except Exception as exc:  # noqa: BLE001
            await _reject(ws, "unsupported_voice", getattr(exc, "message", str(exc)))
            return
    if len(rt.sessions) >= settings.conv_max_sessions:
        await _reject(ws, "too_many_sessions", "The voice engine is busy with other conversations.", _CLOSE_TRY_AGAIN)
        return

    assert rt.detector_factory is not None
    session = VoiceSession(
        config=rt.engine_config,
        detector=rt.detector_factory(),
        transcriber=STTTranscriber(app.state.stt.service),
        brain=ConversationBrain(ai.conversations),
        speaker=TTSSpeaker(tts, voice=start.voice, speed=start.speed, available=tts_available),
        events=rt.events,
        conversation_id=start.conversation_id,
    )
    rt.sessions[session.session_id] = session
    writer = asyncio.create_task(_write(ws, session))
    reason = "client_disconnected"
    try:
        await session.start()
        reader = asyncio.create_task(_read(ws, session))
        ended = asyncio.create_task(session.ended.wait())
        done, _ = await asyncio.wait({reader, ended}, return_when=asyncio.FIRST_COMPLETED)
        if reader in done:
            exc = reader.exception()
            if exc is not None and not isinstance(exc, WebSocketDisconnect):
                logger.warning("Voice WebSocket read failed: %s", type(exc).__name__)
                reason = "connection_error"
        for task in (reader, ended):
            task.cancel()
    finally:
        await session.close(session.end_reason or reason)
        rt.sessions.pop(session.session_id, None)
        try:
            await asyncio.wait_for(writer, timeout=2)
        except (TimeoutError, Exception):  # noqa: BLE001
            writer.cancel()
        try:
            await ws.close()
        except Exception:  # noqa: BLE001
            pass


async def _read(ws: WebSocket, session: VoiceSession) -> None:
    while True:
        message = await ws.receive()
        if message["type"] == "websocket.disconnect":
            raise WebSocketDisconnect(message.get("code", 1000))
        data = message.get("bytes")
        if data is not None:
            if len(data) > _MAX_AUDIO_MESSAGE:
                session.report_error("audio_too_large", f"Send audio in pieces of at most {_MAX_AUDIO_MESSAGE} bytes.")
                continue
            session.feed_audio(data)
            continue
        text = message.get("text")
        if text is None:
            continue
        try:
            event = json.loads(text)
        except json.JSONDecodeError:
            session.report_error("invalid_json", "Client messages must be JSON.")
            continue
        if isinstance(event, dict):
            session.handle_client_event(event)


async def _write(ws: WebSocket, session: VoiceSession) -> None:
    while True:
        message = await session.outbox.get()
        try:
            await ws.send_json(message)
        except Exception:  # noqa: BLE001
            return  # the client is gone; the reader notices too
        if message.get("type") == "ended":
            return
