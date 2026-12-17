"""Leads, sales assessments and analytics (Phase 7).

These are personal data about customers, so they need the same X-API-Key as calls."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response
from fastapi import status as http

from app.ai.runtime import ConversationServiceDep, LLMServiceDep
from app.core.exceptions import ServiceUnavailableError
from app.models import ConversationChannel, LeadStatus
from app.sales.insights import analyze
from app.sales.schemas import (
    AnalyticsRead,
    AssessmentRead,
    LeadDetail,
    LeadList,
    LeadRead,
    LeadUpdate,
    OutcomeCreate,
    OutcomeRead,
)
from app.sales.service import SalesService
from app.telephony.numbers import normalize
from app.telephony.runtime import RuntimeDep, require_key

router = APIRouter(prefix="/sales", tags=["sales"], dependencies=[Depends(require_key)])


class SalesDisabledError(ServiceUnavailableError):
    code = "sales_disabled"


def _service(conversations: ConversationServiceDep) -> SalesService:
    if conversations.sales is None:
        raise SalesDisabledError("Sales intelligence is turned off (SALES_ENABLED=false).")
    return conversations.sales


SalesDep = Annotated[SalesService, Depends(_service)]


@router.get("/leads", response_model=LeadList, summary="Leads: follow-ups first, then by score")
async def list_leads(
    sales: SalesDep,
    runtime: RuntimeDep,
    status: LeadStatus | None = None,
    min_score: Annotated[int | None, Query(ge=0, le=100)] = None,
    follow_up: bool | None = None,
    phone_number: Annotated[str | None, Query(max_length=30)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> LeadList:
    items, total = await sales.store.find(
        status=status,
        min_score=min_score,
        follow_up=follow_up,
        phone_number=normalize(phone_number, runtime.settings) if phone_number else None,
        limit=limit,
        offset=offset,
    )
    return LeadList(items=[LeadRead.model_validate(x) for x in items], total=total)


@router.get("/leads/{lead_id}", response_model=LeadDetail, summary="One lead with its conversations, scores and reasons")
async def get_lead(lead_id: uuid.UUID, sales: SalesDep) -> LeadDetail:
    lead, assessments, outcomes = await sales.store.detail(lead_id)
    return LeadDetail(
        **LeadRead.model_validate(lead).model_dump(),
        assessments=[AssessmentRead.model_validate(a) for a in assessments],
        outcomes=[OutcomeRead.model_validate(o) for o in outcomes],
    )


@router.patch("/leads/{lead_id}", response_model=LeadRead, summary="Add a name or notes, or close the follow-up")
async def update_lead(lead_id: uuid.UUID, body: LeadUpdate, sales: SalesDep) -> LeadRead:
    return LeadRead.model_validate(await sales.store.update(lead_id, body.model_dump(exclude_unset=True)))


@router.delete(
    "/leads/{lead_id}", status_code=204, summary="Delete a lead and its assessments (not its conversations)"
)
async def delete_lead(lead_id: uuid.UUID, sales: SalesDep) -> Response:
    await sales.store.delete(lead_id)
    return Response(status_code=204)


@router.post(
    "/leads/{lead_id}/outcomes",
    response_model=OutcomeRead,
    status_code=http.HTTP_201_CREATED,
    summary="Report a confirmed purchase or another real outcome",
)
async def add_outcome(lead_id: uuid.UUID, body: OutcomeCreate, sales: SalesDep) -> OutcomeRead:
    return OutcomeRead.model_validate(await sales.store.add_outcome(lead_id, body.model_dump()))


@router.get(
    "/conversations/{conversation_id}", response_model=AssessmentRead, summary="The assessment of one conversation"
)
async def get_assessment(conversation_id: uuid.UUID, sales: SalesDep) -> AssessmentRead:
    return AssessmentRead.model_validate(await sales.store.assessment(conversation_id))


@router.post(
    "/conversations/{conversation_id}/analyze",
    response_model=AssessmentRead,
    summary="Let the language model summarise the conversation (takes a few seconds)",
)
async def analyze_conversation(conversation_id: uuid.UUID, sales: SalesDep, llm: LLMServiceDep) -> AssessmentRead:
    return AssessmentRead.model_validate(await analyze(conversation_id, llm=llm, store=sales.store))


@router.get("/analytics", response_model=AnalyticsRead, summary="Sales figures, counted from stored facts")
async def analytics(
    sales: SalesDep,
    since: datetime | None = None,
    until: datetime | None = None,
    include_playground: Annotated[bool, Query(description="Also count test chats from the playground.")] = False,
) -> AnalyticsRead:
    channels = [c for c in ConversationChannel if include_playground or c is not ConversationChannel.PLAYGROUND]
    p = sales.playbook
    return AnalyticsRead.model_validate(
        await sales.store.analytics(since, until, channels, p.interested_from, p.qualified_from)
    )


@router.get("/playbook", summary="The stages, guidance and score weights in use")
async def playbook(sales: SalesDep) -> dict[str, Any]:
    return sales.playbook.model_dump(mode="json")
