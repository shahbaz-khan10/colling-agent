"""Wiring for the STT engine: startup, dependencies, error mapping, upload limit."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import Settings
from app.core.exceptions import error_response
from app.core.logging import get_logger
from app.stt.audio import AudioTooLargeError
from app.stt.providers.base import STTError, STTProvider
from app.stt.service import STTService

logger = get_logger(__name__)

# Room for multipart boundaries and form fields on top of the file itself.
_MULTIPART_OVERHEAD = 1024 * 1024


@dataclass
class STTRuntime:
    provider: STTProvider
    service: STTService
    preload_task: asyncio.Task[None] | None = None

    async def aclose(self) -> None:
        if self.preload_task and not self.preload_task.done():
            self.preload_task.cancel()
        await self.provider.aclose()


def create_stt_provider(settings: Settings) -> STTProvider:
    if settings.stt_provider == "faster_whisper":
        from app.stt.providers.faster_whisper_provider import FasterWhisperProvider

        return FasterWhisperProvider(
            model=settings.stt_model,
            model_dir=settings.stt_model_path,
            device=settings.stt_device,
            compute_type=settings.stt_compute_type,
            cpu_threads=settings.stt_cpu_threads,
            max_concurrency=settings.stt_max_concurrency,
        )
    raise ValueError(f"Unsupported STT_PROVIDER: {settings.stt_provider}")


def build_stt_runtime(settings: Settings, provider: STTProvider | None = None) -> STTRuntime:
    provider = provider or create_stt_provider(settings)
    return STTRuntime(provider=provider, service=STTService(provider, settings))


async def start_stt_runtime(app: FastAPI, settings: Settings) -> STTRuntime:
    runtime = build_stt_runtime(settings)
    app.state.stt = runtime
    if settings.stt_capture_path is not None:
        logger.warning("live speech is being RECORDED for testing (STT_CAPTURE_DIR with consent); turn it off after testing")
    elif settings.stt_capture_dir.strip():
        logger.warning("STT_CAPTURE_DIR is set but recording is OFF: STT_CAPTURE_CONSENT is not true or the folder is not allowed")
    if settings.stt_preload_model:
        runtime.preload_task = asyncio.create_task(runtime.service.preload())
    return runtime


def get_stt_service(request: Request) -> STTService:
    return request.app.state.stt.service  # type: ignore[no-any-return]


STTServiceDep = Annotated[STTService, Depends(get_stt_service)]


async def _stt_error_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, STTError)
    return error_response(exc.status_code, exc.code, exc.message, exc.details)


def register_stt_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(STTError, _stt_error_handler)


class UploadSizeLimitMiddleware:
    """Rejects oversized request bodies on STT routes before they are fully read.

    A declared Content-Length over the limit is refused immediately (413); a
    body without one is counted while it streams and aborted once too big.
    """

    def __init__(self, app: ASGIApp, *, path_prefix: str, max_body_bytes: int) -> None:
        self.app = app
        self.path_prefix = path_prefix
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(self.path_prefix):
            await self.app(scope, receive, send)
            return
        limit = self.max_body_bytes
        headers = dict(scope.get("headers") or [])
        declared = headers.get(b"content-length")
        if declared is not None and declared.isdigit() and int(declared) > limit:
            response = error_response(
                413, AudioTooLargeError.code, f"The upload is larger than the {(limit - _MULTIPART_OVERHEAD) / 1_048_576:g} MB limit."
            )
            await response(scope, receive, send)
            return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message: Any = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise AudioTooLargeError(
                        f"The upload is larger than the {(limit - _MULTIPART_OVERHEAD) / 1_048_576:g} MB limit."
                    )
            return message  # type: ignore[no-any-return]

        await self.app(scope, limited_receive, send)


def add_upload_limit(app: FastAPI, settings: Settings) -> None:
    app.add_middleware(
        UploadSizeLimitMiddleware,
        path_prefix=f"{settings.api_v1_prefix}/stt",
        max_body_bytes=int(settings.stt_max_file_mb * 1024 * 1024) + _MULTIPART_OVERHEAD,
    )
