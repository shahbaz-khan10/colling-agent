"""Whether each part a voice conversation needs is ready."""

from __future__ import annotations

from typing import Any

from app.ai.runtime import AIRuntime
from app.realtime.runtime import RealtimeRuntime
from app.realtime.schemas import ComponentStatus
from app.stt.service import STTService
from app.tts.service import TTSService


async def component_status(app: Any) -> dict[str, ComponentStatus]:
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
