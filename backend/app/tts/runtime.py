"""Wiring for the TTS engine: startup, dependencies, error mapping."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from app.core.config import _REPO_ROOT, Settings
from app.core.exceptions import error_response
from app.tts.providers.base import TTSError, TTSProvider
from app.tts.service import TTSService


@dataclass
class TTSRuntime:
    provider: TTSProvider
    service: TTSService
    preload_task: asyncio.Task[None] | None = None
    urdu: TTSService | None = None  # the voice for calls in Roman Urdu, when installed

    async def aclose(self) -> None:
        if self.preload_task and not self.preload_task.done():
            self.preload_task.cancel()
        await self.provider.aclose()
        if self.urdu is not None:
            await self.urdu.provider.aclose()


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


def create_urdu_tts(settings: Settings) -> TTSService | None:
    """The voice for Roman Urdu calls; None when switched off, or (with "auto") nothing is set up."""
    choice = settings.tts_urdu_provider
    if choice == "none":
        return None
    from app.tts.providers.azure_provider import AzureUrduProvider
    from app.tts.providers.kokoro_provider import KokoroUrduProvider

    key = settings.azure_speech_key.get_secret_value() if settings.azure_speech_key else None
    azure = AzureUrduProvider(key=key, region=settings.azure_speech_region)
    base = Path(settings.tts_urdu_model_dir)
    kokoro = KokoroUrduProvider(
        model_dir=base if base.is_absolute() else _REPO_ROOT / base, cpu_threads=settings.tts_cpu_threads
    )
    from app.tts.providers.edge_provider import EdgeUrduProvider, FallbackProvider

    edge = EdgeUrduProvider()
    if choice == "kokoro":
        return TTSService(kokoro, settings)
    if choice == "omnivoice":
        from app.tts.providers.omnivoice_provider import OmniVoiceUrduProvider

        omni = OmniVoiceUrduProvider(url=settings.tts_omnivoice_url, timeout_s=settings.tts_omnivoice_timeout_s)
        # Local Kokoro says a sentence the OmniVoice server cannot (stopped, busy): never a silent call.
        return TTSService(FallbackProvider(omni, kokoro) if kokoro.available() else omni, settings)
    if choice == "azure":
        primary: TTSProvider | None = azure
    elif choice == "edge":
        primary = edge
    else:
        primary = azure if azure.available() else edge if edge.available() else None
    if primary is None:
        return TTSService(kokoro, settings) if kokoro.available() else None
    # A cloud voice can fail mid-call: Kokoro (local) then says that sentence.
    return TTSService(FallbackProvider(primary, kokoro) if kokoro.available() else primary, settings)


def build_tts_runtime(settings: Settings, provider: TTSProvider | None = None) -> TTSRuntime:
    provider = provider or create_tts_provider(settings)
    return TTSRuntime(provider=provider, service=TTSService(provider, settings), urdu=create_urdu_tts(settings))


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
