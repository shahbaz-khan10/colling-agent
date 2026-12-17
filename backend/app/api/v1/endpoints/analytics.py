"""Dashboard figures and reports (Phase 10). Read only; every endpoint needs a signed-in user."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from app.analytics import reports
from app.analytics.filters import AnalyticsQuery, LeadsQuery, ReportQuery, TrendQuery
from app.analytics.schemas import (
    AgentAnalytics,
    CallAnalytics,
    FilterChoices,
    Funnel,
    LeadAnalytics,
    Overview,
    ReportPreview,
    SalesAnalytics,
)
from app.analytics.service import Analytics
from app.auth.deps import CurrentUser, Db, current_user
from app.core.config import Settings, get_settings
from app.core.logging import get_logger

logger = get_logger("app.analytics")


def _private(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/analytics", tags=["analytics"], dependencies=[Depends(current_user), Depends(_private)])

SettingsDep = Annotated[Settings, Depends(get_settings)]
Filters = Annotated[AnalyticsQuery, Query()]
Trend = Annotated[TrendQuery, Query()]


@router.get("/overview", response_model=Overview, summary="Key figures, compared with the previous period")
def overview(query: Filters, db: Db, user: CurrentUser, settings: SettingsDep) -> Overview:
    return Analytics(db, user, query, settings).overview()


@router.get("/calls", response_model=CallAnalytics, summary="Calls by day, week or month; outcomes and failures")
def calls(query: Trend, db: Db, user: CurrentUser, settings: SettingsDep) -> CallAnalytics:
    return Analytics(db, user, query, settings).calls(query.bucket)


@router.get("/sales", response_model=SalesAnalytics, summary="Leads, products, purchase intent and confirmed sales")
def sales(query: Trend, db: Db, user: CurrentUser, settings: SettingsDep) -> SalesAnalytics:
    return Analytics(db, user, query, settings).sales(query.bucket)


@router.get("/leads", response_model=LeadAnalytics, summary="The leads of the period, also by funnel stage")
def leads(query: Annotated[LeadsQuery, Query()], db: Db, user: CurrentUser, settings: SettingsDep) -> LeadAnalytics:
    return Analytics(db, user, query, settings).leads(query)


@router.get("/agent-performance", response_model=AgentAnalytics, summary="Measured speed and results of the AI")
def agent_performance(query: Trend, db: Db, user: CurrentUser, settings: SettingsDep) -> AgentAnalytics:
    return Analytics(db, user, query, settings).agent(query.bucket)


@router.get("/conversion-funnel", response_model=Funnel, summary="How far the new leads of the period have come")
def conversion_funnel(query: Filters, db: Db, user: CurrentUser, settings: SettingsDep) -> Funnel:
    return Analytics(db, user, query, settings).funnel()


@router.get("/filters", response_model=FilterChoices, summary="Products and call outcomes to choose from")
def filters(db: Db, user: CurrentUser, settings: SettingsDep) -> FilterChoices:
    return Analytics(db, user, AnalyticsQuery(), settings).choices()


_TYPES = {"csv": "text/csv; charset=utf-8", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}


@router.get(
    "/reports", response_model=ReportPreview, summary="A report as JSON, CSV or Excel",
    responses={200: {"content": {"text/csv": {}, _TYPES["xlsx"]: {}}}},
)
def report(
    query: Annotated[ReportQuery, Query()], db: Db, user: CurrentUser, settings: SettingsDep
) -> ReportPreview | Response:
    analytics = Analytics(db, user, query, settings)
    result = reports.build(analytics, query.type)
    if query.format == "json":
        rows = result.rows[query.offset : query.offset + query.limit]
        return ReportPreview(period=analytics.period(), columns=result.columns, rows=rows, total=len(result.rows))
    content = reports.to_csv(result) if query.format == "csv" else reports.to_xlsx(result, reports.describe(analytics, query))
    logger.info("Report exported", extra={"user_id": str(user.id), "report": query.type, "format": query.format, "rows": len(result.rows)})
    name = f"{query.type}_{analytics.range.first}_{analytics.range.last}.{query.format}"
    return Response(
        content, media_type=_TYPES[query.format],
        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )
