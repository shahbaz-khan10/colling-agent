"""Sales campaigns: a product, an audience, a sales strategy and the leads to call.

A campaign never calls by itself: each call is started by a person and passes every check."""

from __future__ import annotations

import asyncio
import uuid

from fastapi import APIRouter, Depends, Response

from app.auth.access import Editor
from app.auth.deps import CurrentUser, current_user
from app.campaigns import service
from app.campaigns.schemas import (
    CampaignRead,
    CampaignSummary,
    CampaignUpdate,
    CampaignWrite,
    LeadIds,
    StrategyRead,
)

router = APIRouter(prefix="/campaigns", tags=["campaigns"], dependencies=[Depends(current_user)])


@router.get("/strategies", response_model=list[StrategyRead], summary="The sales strategies a campaign can use")
async def strategies() -> list[StrategyRead]:
    return [StrategyRead.model_validate(s) for s in service.all_strategies()]


@router.get("", response_model=list[CampaignSummary], summary="Campaigns of your organization")
async def list_campaigns(user: CurrentUser) -> list[CampaignSummary]:
    return [CampaignSummary.model_validate(c) for c in await asyncio.to_thread(service.list_campaigns, user)]


@router.post("", response_model=CampaignSummary, status_code=201, dependencies=[Editor], summary="Create a campaign")
async def create(body: CampaignWrite, user: CurrentUser) -> CampaignSummary:
    return CampaignSummary.model_validate(await asyncio.to_thread(service.create, user, body.model_dump()))


@router.get("/{campaign_id}", response_model=CampaignRead, summary="A campaign with its leads")
async def read(campaign_id: uuid.UUID, user: CurrentUser) -> CampaignRead:
    return CampaignRead.model_validate(await asyncio.to_thread(service.read, user, campaign_id))


@router.patch("/{campaign_id}", response_model=CampaignSummary, dependencies=[Editor], summary="Change a campaign")
async def update(campaign_id: uuid.UUID, body: CampaignUpdate, user: CurrentUser) -> CampaignSummary:
    return CampaignSummary.model_validate(
        await asyncio.to_thread(service.update, user, campaign_id, body.model_dump(exclude_unset=True))
    )


@router.delete("/{campaign_id}", status_code=204, dependencies=[Editor], summary="Delete a campaign (its leads stay)")
async def remove(campaign_id: uuid.UUID, user: CurrentUser) -> Response:
    await asyncio.to_thread(service.remove, user, campaign_id)
    return Response(status_code=204)


@router.post("/{campaign_id}/leads", response_model=CampaignRead, dependencies=[Editor], summary="Add leads to a campaign")
async def add_leads(campaign_id: uuid.UUID, body: LeadIds, user: CurrentUser) -> CampaignRead:
    return CampaignRead.model_validate(await asyncio.to_thread(service.add_leads, user, campaign_id, body.lead_ids))


@router.delete("/{campaign_id}/leads/{lead_id}", response_model=CampaignRead, dependencies=[Editor], summary="Take a lead out of a campaign")
async def remove_lead(campaign_id: uuid.UUID, lead_id: uuid.UUID, user: CurrentUser) -> CampaignRead:
    return CampaignRead.model_validate(await asyncio.to_thread(service.remove_lead, user, campaign_id, lead_id))
