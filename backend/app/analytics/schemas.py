from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field

from app.crm.schemas import LeadRead


class PeriodRead(BaseModel):
    first_day: date
    last_day: date
    previous_from: datetime
    previous_to: datetime
    timezone: str
    generated_at: datetime


class Metric(BaseModel):
    value: float
    previous: float | None = Field(description="null: there is no complete previous period to compare with")
    change_percent: float | None = Field(description="null: no comparison, or the previous value is 0")


class Money(BaseModel):
    currency: str
    amount: float


class Overview(BaseModel):
    period: PeriodRead
    metrics: dict[str, Metric]
    confirmed_revenue: list[Money] = Field(description="Amounts of confirmed purchases, one per currency")


class Count(BaseModel):
    key: str
    count: int


class CallPoint(BaseModel):
    start: date
    total: int = 0
    inbound: int = 0
    outbound: int = 0
    answered: int = 0
    missed: int = 0
    not_reached: int = 0
    failed: int = 0
    talk_seconds: float = 0
    average_seconds: float | None = None


class CallAnalytics(BaseModel):
    period: PeriodRead
    totals: CallPoint
    trend: list[CallPoint]
    outcomes: list[Count]
    failure_reasons: list[Count] = Field(description="Why calls failed or the customer was not reached")


class ProductRow(BaseModel):
    product_id: str | None
    name: str
    interested_leads: int = Field(description="Leads that talked about the product. Not sales.")
    confirmed_sales: int
    revenue: list[Money]


class SalesPoint(BaseModel):
    start: date
    new_leads: int = 0
    qualified: int = 0
    converted: int = 0
    lost: int = 0
    confirmed_sales: int = 0
    revenue: dict[str, float] = {}


class SalesAnalytics(BaseModel):
    period: PeriodRead
    new_leads: int
    qualified: int
    converted: int
    lost: int
    conversion_rate: float | None = Field(description="Percent of the period's new leads that are converted now")
    purchase_intent: int = Field(description="Leads that said they want to buy and have no confirmed purchase. Not sales.")
    confirmed_sales: int
    confirmed_revenue: list[Money]
    outcomes: list[Count]
    products: list[ProductRow]
    trend: list[SalesPoint]


class LeadAnalytics(BaseModel):
    period: PeriodRead
    items: list[LeadRead]
    total: int
    by_status: list[Count]
    by_source: list[Count]
    average_score: float | None


class Timing(BaseModel):
    count: int
    average_ms: float | None
    median_ms: float | None
    p95_ms: float | None


class AgentPoint(BaseModel):
    start: date
    handled: int = 0
    successful: int = 0
    failed: int = 0
    silent: int = 0
    handoffs_requested: int = 0
    handoffs_completed: int = 0
    replies: int = 0
    interrupted: int = 0
    response_ms: float | None = None
    stt_ms: float | None = None
    ollama_ms: float | None = None
    tts_ms: float | None = None


class AgentAnalytics(BaseModel):
    period: PeriodRead
    totals: AgentPoint
    handoffs_failed: int
    completion_rate: float | None
    interruption_rate: float | None
    response: Timing = Field(description="From the end of the customer's speech to the first sound of the answer")
    stt: Timing
    ollama: Timing = Field(description="Time reported by Ollama itself")
    tts: Timing = Field(description="Until the first part of the answer was spoken text")
    errors: list[Count]
    trend: list[AgentPoint]


class FunnelStage(BaseModel):
    stage: str
    count: int
    percent_of_new: float | None
    percent_of_previous: float | None


class Funnel(BaseModel):
    period: PeriodRead
    stages: list[FunnelStage]
    lost: int


class Choice(BaseModel):
    value: str
    label: str


class FilterChoices(BaseModel):
    products: list[Choice]
    call_outcomes: list[Choice]


class ReportPreview(BaseModel):
    period: PeriodRead
    columns: list[str]
    rows: list[list[Any]]
    total: int
