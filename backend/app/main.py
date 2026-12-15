"""FastAPI application factory and ASGI entry point (`app.main:app`)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.ai.runtime import register_ai_exception_handlers, start_runtime
from app.stt.runtime import add_upload_limit, register_stt_exception_handlers, start_stt_runtime
from app.api.v1.endpoints.health import health as health_endpoint
from app.api.v1.router import api_router
from app.core.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.core.middleware import REQUEST_ID_HEADER, RequestContextMiddleware
from app.database.session import dispose_engine
from app.schemas.health import HealthResponse

logger = get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        logger.info(
            "Application starting",
            extra={
                "environment": settings.app_env,
                "version": settings.app_version,
                "ai_provider": settings.ai_provider,
                "ai_model": settings.ollama_model,
            },
        )
        ai_runtime = await start_runtime(app, settings)
        stt_runtime = await start_stt_runtime(app, settings)
        try:
            yield
        finally:
            await stt_runtime.aclose()
            await ai_runtime.aclose()
            dispose_engine()
            logger.info("Application stopped")

    docs_enabled = not settings.is_production
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=[REQUEST_ID_HEADER],
    )
    add_upload_limit(app, settings)
    # Added last so it is the outermost middleware and wraps everything.
    app.add_middleware(RequestContextMiddleware)

    register_exception_handlers(app)
    register_ai_exception_handlers(app)
    register_stt_exception_handlers(app)

    # Unversioned probe for orchestrators; same payload as /api/v1/health.
    app.add_api_route(
        "/health",
        health_endpoint,
        methods=["GET"],
        response_model=HealthResponse,
        tags=["health"],
        summary="Application and database health (unversioned)",
    )
    app.include_router(api_router, prefix=settings.api_v1_prefix)
    return app


app = create_app()
