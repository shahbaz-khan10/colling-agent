"""Telephony readiness and the do-not-call list (Phase 8)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse

from app.realtime.status import component_status
from app.telephony.numbers import InvalidPhoneNumberError, normalize, split_list
from app.telephony.runtime import RuntimeDep, require_key
from app.telephony.schemas import DoNotCallCreate, DoNotCallList, DoNotCallRead, TelephonyHealth

router = APIRouter(prefix="/telephony", tags=["telephony"])
_KEY = [Depends(require_key)]


@router.get("/health", response_model=TelephonyHealth, summary="Whether phone calls can be made and received")
async def telephony_health(request: Request, runtime: RuntimeDep) -> JSONResponse:
    s, service = runtime.settings, runtime.service
    if service is None:
        body = TelephonyHealth(
            status="disabled", provider="none", connected=False, can_dial_numbers=False, can_hold=False,
            can_transfer=False, recording_enabled=False, handoff_configured=False, voice_engine_ready=False,
            active_calls=0, max_calls=0, open_now=False, outbound_allowed_now=False,
            messages=["Telephony is turned off (TELEPHONY_PROVIDER=none)."],
        )
        return JSONResponse(body.model_dump(mode="json"))
    provider = await service.provider.status()
    parts = await component_status(request.app)
    missing = [name for name in ("vad", "stt", "ai", "tts") if not parts[name].ready]
    messages = [provider.detail] if provider.detail else []
    if missing:
        messages.append(f"The voice engine is not ready: {', '.join(missing)}.")
    if s.telephony_api_key is None:
        messages.append("TELEPHONY_API_KEY is not set: the call endpoints are closed.")
    if not s.ai_company_name.strip():
        messages.append("AI_COMPANY_NAME is not set: outbound calls are refused.")
    if not service.handoff_targets:
        messages.append("No TELEPHONY_HANDOFF_TARGETS: customers cannot be connected to a person.")
    usable = provider.connected and not missing
    caps = service.provider.capabilities
    body = TelephonyHealth(
        status="unavailable" if not usable else ("degraded" if messages else "ok"),
        provider=service.provider.name,
        connected=provider.connected,
        can_dial_numbers=provider.can_dial_numbers,
        can_hold=caps.hold,
        can_transfer=caps.transfer,
        recording_enabled=s.telephony_recording_enabled and caps.recording,
        handoff_configured=bool(service.handoff_targets),
        voice_engine_ready=not missing,
        active_calls=len(service.calls),
        max_calls=s.conv_max_sessions,
        open_now=service.open_now(),
        outbound_allowed_now=service.outbound_allowed_now(),
        messages=messages,
    )
    return JSONResponse(body.model_dump(mode="json"), status_code=200 if usable else 503)


def _number(value: str, runtime: RuntimeDep) -> str:
    number = normalize(value, runtime.settings)
    if not number.startswith("+") and number not in split_list(runtime.settings.telephony_test_extensions):
        raise InvalidPhoneNumberError("This is not a valid phone number.")
    return number


@router.get("/do-not-call", response_model=DoNotCallList, dependencies=_KEY, summary="Numbers that are never called")
async def list_do_not_call(
    runtime: RuntimeDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DoNotCallList:
    items, total = await runtime.store.blocked(limit=limit, offset=offset)
    return DoNotCallList(items=[DoNotCallRead.model_validate(i) for i in items], total=total)


@router.post("/do-not-call", response_model=DoNotCallRead, status_code=201, dependencies=_KEY, summary="Never call this number")
async def add_do_not_call(body: DoNotCallCreate, runtime: RuntimeDep) -> DoNotCallRead:
    entry = await runtime.store.block(_number(body.phone_number, runtime), source="api", reason=body.reason)
    return DoNotCallRead.model_validate(entry)


@router.delete("/do-not-call/{phone_number}", status_code=204, dependencies=_KEY, summary="Allow calls again (the customer agreed)")
async def remove_do_not_call(phone_number: str, runtime: RuntimeDep) -> Response:
    await runtime.store.unblock(_number(phone_number, runtime))
    return Response(status_code=204)
