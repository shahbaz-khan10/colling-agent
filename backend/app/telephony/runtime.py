"""Wiring for telephony: startup, dependencies and access control."""

from __future__ import annotations

import hmac
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, FastAPI, Header, Request

from app.core.config import Settings
from app.core.exceptions import AppError, ServiceUnavailableError
from app.crm.sync import CrmSync
from app.database.session import get_sessionmaker
from app.realtime.status import component_status
from app.telephony.providers import build_provider
from app.telephony.providers.base import TelephonyProvider
from app.telephony.service import CallService, Engine
from app.telephony.store import CallStore


class TelephonyDisabledError(ServiceUnavailableError):
    code = "telephony_disabled"


class UnauthorizedError(AppError):
    status_code = 401
    code = "unauthorized"


@dataclass
class TelephonyRuntime:
    settings: Settings
    store: CallStore  # call history stays readable when telephony is off
    service: CallService | None = None

    async def aclose(self) -> None:
        if self.service is not None:
            await self.service.stop()


def build_telephony_runtime(
    app: FastAPI, settings: Settings, *, provider: TelephonyProvider | None = None
) -> TelephonyRuntime:
    store = CallStore(lambda: get_sessionmaker()())
    provider = provider or build_provider(settings)
    if provider is None:
        return TelephonyRuntime(settings, store)

    def engine() -> Engine:
        return Engine(
            conversations=app.state.ai.conversations,
            stt=app.state.stt.service,
            tts=app.state.tts.service,
            tts_urdu=app.state.tts.urdu,
            realtime=app.state.realtime,
            components=lambda: component_status(app),
        )

    crm = CrmSync(settings, lambda: get_sessionmaker()())
    service = CallService(settings=settings, provider=provider, store=store, engine=engine, crm=crm)
    return TelephonyRuntime(settings, store, service)


async def start_telephony_runtime(app: FastAPI, settings: Settings) -> TelephonyRuntime:
    runtime = build_telephony_runtime(app, settings)
    app.state.telephony = runtime
    if runtime.service is not None:
        await runtime.service.start()
    return runtime


def get_runtime(request: Request) -> TelephonyRuntime:
    return request.app.state.telephony  # type: ignore[no-any-return]


RuntimeDep = Annotated[TelephonyRuntime, Depends(get_runtime)]


def require_key(runtime: RuntimeDep, x_api_key: Annotated[str | None, Header()] = None) -> None:
    """Calls cost money and reach real people: every endpoint needs the key."""
    expected = runtime.settings.telephony_api_key
    if expected is None:
        raise TelephonyDisabledError("Set TELEPHONY_API_KEY to use the call endpoints.")
    if not hmac.compare_digest((x_api_key or "").encode(), expected.get_secret_value().encode()):
        raise UnauthorizedError("A valid X-API-Key header is required.")


def get_call_service(runtime: RuntimeDep) -> CallService:
    if runtime.service is None:
        raise TelephonyDisabledError("Telephony is turned off (TELEPHONY_PROVIDER=none).")
    return runtime.service


CallServiceDep = Annotated[CallService, Depends(get_call_service)]
