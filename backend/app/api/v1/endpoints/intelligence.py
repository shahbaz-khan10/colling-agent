"""Product intelligence and customer targeting (Phase 7, task 01).

Signed-in users only. Nothing here contacts a company or fetches a web page: the system
works out whom to look for, and scores the companies a person found and entered."""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response

from app.ai.services.llm_service import LLMService
from app.auth.deps import CurrentUser, current_user
from app.core.config import Settings, get_settings
from app.core.exceptions import ServiceUnavailableError
from app.intelligence import service
from app.intelligence.report import markdown
from app.intelligence.discovery import DiscoveryError, supported_industries
from app.intelligence.schemas import (
    DiscoverRequest,
    DiscoverResult,
    Suggestion,
    MarketInfo,
    ProductOverview,
    ProspectCreate,
    ProspectRead,
    ReportBatchCreate,
    ReportCreate,
    ReportList,
    ReportRead,
    ReportSummary,
)


def _private(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/intelligence", tags=["product intelligence"], dependencies=[Depends(current_user), Depends(_private)])
SettingsDep = Annotated[Settings, Depends(get_settings)]


def _llm(request: Request) -> LLMService | None:
    ai = getattr(request.app.state, "ai", None)
    return getattr(ai, "llm", None)


LLM = Annotated[LLMService | None, Depends(_llm)]


@router.get("/products", response_model=list[ProductOverview], summary="Products with how complete their information is")
async def list_products(user: CurrentUser) -> list[ProductOverview]:
    return await asyncio.to_thread(service.products, user)


@router.put("/products/{product_id}/market", response_model=ProductOverview, summary="Save the seller's market information")
async def save_market(product_id: uuid.UUID, body: MarketInfo, user: CurrentUser) -> ProductOverview:
    return await asyncio.to_thread(service.save_market, user, product_id, body)


@router.post("/reports", response_model=ReportRead, status_code=201, summary="Analyse one product for one country")
async def create_report(body: ReportCreate, user: CurrentUser, llm: LLM) -> ReportRead:
    report_id = await service.create_report(user, body, llm)
    return ReportRead.model_validate(await asyncio.to_thread(service.read_report, user, report_id))


@router.post("/reports/batch", response_model=list[ReportSummary], status_code=201, summary="Analyse several products, one after another")
async def create_reports(body: ReportBatchCreate, user: CurrentUser, llm: LLM) -> list[ReportSummary]:
    ids = []
    for product_id in dict.fromkeys(body.product_ids):  # one at a time: one model on the GPU
        one = ReportCreate(product_id=product_id, country=body.country, industries=body.industries, use_ai=body.use_ai)
        ids.append(await service.create_report(user, one, llm))
    items, _ = await asyncio.to_thread(service.list_reports, user, None, 200, 0)
    return [ReportSummary.model_validate(i) for i in items if i["id"] in ids]


@router.get("/reports", response_model=ReportList, summary="Saved reports, newest first")
async def list_reports(
    user: CurrentUser,
    product_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ReportList:
    items, total = await asyncio.to_thread(service.list_reports, user, product_id, limit, offset)
    return ReportList(items=[ReportSummary.model_validate(i) for i in items], total=total)


@router.get("/reports/{report_id}", response_model=ReportRead, summary="One report with its scored prospects")
async def get_report(report_id: uuid.UUID, user: CurrentUser) -> ReportRead:
    return ReportRead.model_validate(await asyncio.to_thread(service.read_report, user, report_id))


@router.post("/reports/{report_id}/prospects", response_model=ProspectRead, status_code=201, summary="Score a company found in public sources")
async def add_prospect(report_id: uuid.UUID, body: ProspectCreate, user: CurrentUser, settings: SettingsDep) -> ProspectRead:
    return ProspectRead.model_validate(await asyncio.to_thread(service.add_prospect, user, report_id, body, settings))


class DiscoveryFailedError(ServiceUnavailableError):
    code = "discovery_failed"


@router.get("/discovery/industries", response_model=list[str], summary="Industries that automatic discovery can search")
async def discovery_industries() -> list[str]:
    return supported_industries()


@router.get("/discovery/suggest", response_model=Suggestion, summary="Business buyers worth searching for a product or search term")
async def discovery_suggest(user: CurrentUser, q: str = "", product_id: uuid.UUID | None = None) -> Suggestion:
    return Suggestion.model_validate(await service.suggest(user, q, product_id))


@router.post("/reports/{report_id}/discover", response_model=DiscoverResult, summary="Find companies on OpenStreetMap (free public data)")
async def discover(report_id: uuid.UUID, body: DiscoverRequest, user: CurrentUser, settings: SettingsDep) -> DiscoverResult:
    try:
        return DiscoverResult.model_validate(await service.discover(user, report_id, body.city, body.industry, settings))
    except DiscoveryError as exc:
        raise DiscoveryFailedError(str(exc)) from exc


@router.post("/reports/{report_id}/prospects/{prospect_id}/verify", response_model=ProspectRead, summary="Check the company website (respects robots.txt)")
async def verify_prospect(report_id: uuid.UUID, prospect_id: uuid.UUID, user: CurrentUser) -> ProspectRead:
    return ProspectRead.model_validate(await service.verify(user, report_id, prospect_id))


@router.get("/reports/{report_id}/export", summary="Download the report as Markdown or JSON")
async def export_report(report_id: uuid.UUID, user: CurrentUser, format: Literal["markdown", "json"] = "markdown") -> Response:
    report = await asyncio.to_thread(service.read_report, user, report_id)
    name = re.sub(r"[^A-Za-z0-9]+", "-", f"{report['product_name']}-{report['country']}").strip("-").lower()[:80] or "report"
    if format == "json":
        body, kind, ext = json.dumps(report, indent=2, ensure_ascii=False), "application/json", "json"
    else:
        body, kind, ext = markdown(report), "text/markdown; charset=utf-8", "md"
    return Response(body, media_type=kind, headers={"Content-Disposition": f'attachment; filename="targeting-{name}.{ext}"'})
