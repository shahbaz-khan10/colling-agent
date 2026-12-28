"""The call workspace: a signed-in salesperson calls a lead, follows the call and ends it.

The telephony endpoints need the machine key (X-API-Key), which never reaches a browser.
These do the same for a person: the session says who authorised the call, and they may only
call the leads they are allowed to see."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, update
from sqlalchemy.orm import Session

from app.auth.deps import CurrentUser, Db, current_user
from app.core.exceptions import AppError
from app.crm import service
from app.models import Call
from app.sales.playbook import Objection, Playbook, load_playbook
from app.telephony.runtime import CallServiceDep
from app.telephony.schemas import CallRead, Consent, OutboundCallRequest


def _private(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/crm", tags=["call workspace"], dependencies=[Depends(current_user), Depends(_private)])


class NoPhoneNumberError(AppError):
    status_code = 422
    code = "no_phone_number"


class CallLeadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lead_id: uuid.UUID
    consent_source: str = Field(
        min_length=3, max_length=300, description='How the customer agreed to be called, e.g. "asked for a call on the website"'
    )
    consent_obtained_at: datetime | None = Field(default=None, description="When they agreed. Needed if they once declined.")
    recording: bool = Field(default=False, description="They also agreed to be recorded.")
    purpose: str | None = Field(default=None, max_length=500, description="Why we call; the AI may tell the customer.")
    campaign_id: uuid.UUID | None = Field(default=None, description="One of your organization's active campaigns.")


class ObjectionReply(BaseModel):
    objection: Objection
    reply: str


class PlaybookView(BaseModel):
    objections: list[ObjectionReply]
    after_no: str
    next_step: str


def _link(db: Session, call_id: uuid.UUID, customer_id: uuid.UUID, organization_id: uuid.UUID) -> None:
    """We know whom we called: link it now, so the caller sees the call (and what is said) straight away."""
    db.execute(
        update(Call)
        .where(Call.id == call_id, Call.customer_id.is_(None))
        .values(customer_id=customer_id, organization_id=func.coalesce(Call.organization_id, organization_id))
    )
    db.commit()


def _playbook(request: Request) -> Playbook:
    sales = getattr(getattr(getattr(request.app.state, "ai", None), "conversations", None), "sales", None)
    return sales.playbook if sales is not None else load_playbook("")


@router.get("/playbook", response_model=PlaybookView, summary="How the agent answers each objection, and its next step")
def get_playbook(request: Request) -> PlaybookView:
    playbook = _playbook(request)
    return PlaybookView(
        objections=[ObjectionReply(objection=o, reply=playbook.objection(o)) for o in Objection],
        after_no=playbook.after_no,
        next_step=playbook.next_step,
    )


@router.post(
    "/calls",
    response_model=CallRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Let the AI agent call a lead who agreed to it",
    responses={
        403: {"description": "On the do-not-call list, outside calling hours, or a number that may not be called"},
        409: {"description": "A call to this number is already in progress"},
        422: {"description": "The customer has no phone number"},
        503: {"description": "Telephony or the voice engine is not available"},
    },
)
async def call_lead(
    body: CallLeadRequest,
    db: Db,
    user: CurrentUser,
    calls: CallServiceDep,
    response: Response,
    idempotency_key: Annotated[str | None, Header(max_length=100)] = None,
) -> CallRead:
    lead = await run_in_threadpool(service.lead_detail, db, user, body.lead_id)  # also checks they may see it
    if not lead.customer.phone_number:
        raise NoPhoneNumberError("This customer has no phone number.")
    if body.campaign_id is not None:  # only a campaign of the user's own organization
        from app.campaigns.service import for_call

        await run_in_threadpool(for_call, user.organization_id, body.campaign_id)
    request = OutboundCallRequest(
        phone_number=lead.customer.phone_number,
        authorized_by=f"{user.full_name} <{user.email}>"[:200],
        consent=Consent(
            confirmed=True, source=body.consent_source, obtained_at=body.consent_obtained_at, recording=body.recording
        ),
        purpose=body.purpose,
        lead_id=lead.id,
        campaign_id=body.campaign_id,
    )
    call, created = await calls.place_call(request, idempotency_key=idempotency_key)
    await run_in_threadpool(_link, db, call.id, lead.customer.id, user.organization_id)
    if not created:
        response.status_code = status.HTTP_200_OK
    out = CallRead.model_validate(call)
    return out


@router.post("/calls/{call_id}/hangup", status_code=status.HTTP_202_ACCEPTED, summary="End a call in progress")
async def hang_up(call_id: uuid.UUID, db: Db, user: CurrentUser, calls: CallServiceDep) -> Response:
    await run_in_threadpool(service.call_detail, db, user, call_id)  # only a call they may see
    await calls.hangup(call_id)
    return Response(status_code=status.HTTP_202_ACCEPTED)
