"""Wiring for the TTS engine: startup, dependencies, error mapping."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from app.core.config import Settings
from app.core.exceptions import error_response
from app.tts.providers.base import TTSError, TTSProvider
from app.tts.service import TTSService


@dataclass
class TTSRuntime:
    provider: TTSProvider
    service: TTSService
    preload_task: asyncio.Task[None] | None = None

    async def aclose(self) -> None:
        if self.preload_task and not self.preload_task.done():
            self.preload_task.cancel()
        await self.provider.aclose()


def create_tts_provider(settings: Settings) -> TTSProvider:
    if settings.tts_provider == "qwen3":
        from app.tts.providers.qwen3_provider import Qwen3TTSProvider

        return Qwen3TTSProvider(
            model=settings.tts_model,
            model_path=settings.tts_model_path,
            device=settings.tts_device,
            dtype=settings.tts_dtype,
            cpu_threads=settings.tts_cpu_threads,
        )
    if settings.tts_provider == "cosyvoice3":
        from app.tts.providers.cosyvoice_provider import CosyVoice3Provider

        return CosyVoice3Provider(model=settings.tts_model, model_path=settings.tts_model_path, device=settings.tts_device)
    raise ValueError(f"Unsupported TTS_PROVIDER: {settings.tts_provider}")


def build_tts_runtime(settings: Settings, provider: TTSProvider | None = None) -> TTSRuntime:
    provider = provider or create_tts_provider(settings)
    return TTSRuntime(provider=provider, service=TTSService(provider, settings))


async def start_tts_runtime(app: FastAPI, settings: Settings) -> TTSRuntime:
    runtime = build_tts_runtime(settings)
    app.state.tts = runtime
    if settings.tts_preload_model:
        runtime.preload_task = asyncio.create_task(runtime.service.preload())
    return runtime


def get_tts_service(request: Request) -> TTSService:
    return request.app.state.tts.service  # type: ignore[no-any-return]


TTSServiceDep = Annotated[TTSService, Depends(get_tts_service)]


async def _tts_error_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, TTSError)
    return error_response(exc.status_code, exc.code, exc.message, exc.details)


def register_tts_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(TTSError, _tts_error_handler)
