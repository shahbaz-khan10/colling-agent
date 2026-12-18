"""Wiring for real-time voice sessions: the shared VAD model, the event log and
the registry of open sessions."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from fastapi import FastAPI

from app.auth.access import Tickets
from app.core.config import Settings
from app.core.logging import get_logger
from app.realtime.engine import EngineConfig, VoiceSession
from app.realtime.events import DatabaseEventSink, EventSink
from app.realtime.vad import SileroModel, SpeechDetector, VADUnavailableError

logger = get_logger(__name__)


@dataclass
class RealtimeRuntime:
    settings: Settings
    events: EventSink
    detector_factory: Callable[[], SpeechDetector] | None
    vad_name: str
    vad_error: str | None = None
    tickets: Tickets = field(default_factory=Tickets)
    sessions: dict[uuid.UUID, VoiceSession] = field(default_factory=dict)

    @property
    def engine_config(self) -> EngineConfig:
        return EngineConfig.from_settings(self.settings)

    @property
    def vad_ready(self) -> bool:
        return self.detector_factory is not None

    async def aclose(self) -> None:
        for session in list(self.sessions.values()):
            await session.close("server_shutdown")
        await self.events.aclose()


def build_realtime_runtime(
    settings: Settings,
    *,
    detector_factory: Callable[[], SpeechDetector] | None = None,
    events: EventSink | None = None,
) -> RealtimeRuntime:
    vad_error: str | None = None
    vad_name = "custom"
    if detector_factory is None:
        try:
            model = SileroModel()
            detector_factory = model.stream
            vad_name = "silero-vad-v6"
        except VADUnavailableError as exc:
            vad_error = str(exc)
            vad_name = "silero-vad-v6"
            logger.warning("Voice activity detection unavailable: %s", exc)
    return RealtimeRuntime(
        settings=settings,
        events=events or DatabaseEventSink(),
        detector_factory=detector_factory,
        vad_name=vad_name,
        vad_error=vad_error,
    )


async def start_realtime_runtime(app: FastAPI, settings: Settings) -> RealtimeRuntime:
    runtime = build_realtime_runtime(settings)
    app.state.realtime = runtime
    return runtime
