"""The filters of the dashboard, and the time they stand for.

Days are days in the business time zone (`TELEPHONY_TIMEZONE`)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.exceptions import AppError
from app.models import PipelineStatus

MAX_DAYS = 731

Period = Literal["today", "7d", "30d", "month", "custom"]
Bucket = Literal["day", "week", "month"]
Stage = Literal["new", "contacted", "interested", "qualified", "converted"]
ReportType = Literal["daily_calls", "weekly_calls", "monthly_sales", "lead_performance", "agent_performance"]


class InvalidPeriodError(AppError):
    status_code = 422
    code = "invalid_period"


class AnalyticsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period: Period = "30d"
    date_from: date | None = Field(default=None, description="With `period=custom`: the first day")
    date_to: date | None = Field(default=None, description="With `period=custom`: the last day, included")
    product_id: uuid.UUID | None = Field(default=None, description="Leads interested in this product, and their calls")
    lead_status: PipelineStatus | None = Field(default=None, description="The status the lead has now")
    call_outcome: str | None = Field(default=None, pattern=r"^[a-z_]{1,40}$", description="For example customer_hung_up")

    @model_validator(mode="after")
    def _dates(self) -> AnalyticsQuery:
        if self.period != "custom":
            if self.date_from or self.date_to:
                raise ValueError("`date_from` and `date_to` need `period=custom`")
            return self
        if self.date_from is None or self.date_to is None:
            raise ValueError("`period=custom` needs `date_from` and `date_to`")
        if self.date_from > self.date_to:
            raise ValueError("`date_from` is after `date_to`")
        if (self.date_to - self.date_from).days >= MAX_DAYS:
            raise ValueError(f"the period can have at most {MAX_DAYS} days")
        return self


class TrendQuery(AnalyticsQuery):
    bucket: Bucket = "day"


class LeadsQuery(AnalyticsQuery):
    stage: Stage | None = Field(default=None, description="Only leads that reached this stage of the funnel")
    q: str | None = Field(default=None, max_length=200)
    limit: int = Field(default=25, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=1_000_000)


class ReportQuery(AnalyticsQuery):
    type: ReportType
    format: Literal["json", "csv", "xlsx"] = "json"
    limit: int = Field(default=25, ge=1, le=100, description="Rows of the JSON preview; files hold all rows")
    offset: int = Field(default=0, ge=0, le=1_000_000)


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime  # not included


@dataclass(frozen=True)
class Range:
    first: date
    last: date
    now: Window
    before: Window  # the same length, one period earlier
    tz: str


def resolve(query: AnalyticsQuery, tz_name: str, now: datetime | None = None) -> Range:
    """While a period is still running it is compared with the same part of the previous
    one: today until 14:00 with yesterday until 14:00."""
    tz = ZoneInfo(tz_name)
    now = (now or datetime.now(UTC)).astimezone(tz)
    today = now.date()
    last = today
    if query.period == "today":
        first = today
    elif query.period == "7d":
        first = today - timedelta(days=6)
    elif query.period == "30d":
        first = today - timedelta(days=29)
    elif query.period == "month":
        first = today.replace(day=1)
    else:
        assert query.date_from is not None and query.date_to is not None
        first, last = query.date_from, query.date_to
        if first > today:
            raise InvalidPeriodError("The period is in the future.")
    previous = (first - timedelta(days=1)).replace(day=1) if query.period == "month" else first - ((last - first) + timedelta(days=1))

    def midnight(day: date) -> datetime:
        return datetime.combine(day, time(), tz).astimezone(UTC)

    start, end = midnight(first), min(midnight(last + timedelta(days=1)), now.astimezone(UTC))
    before = midnight(previous)
    return Range(first, min(last, today), Window(start, end), Window(before, min(before + (end - start), start)), tz_name)


def buckets(first: date, last: date, size: Bucket) -> list[date]:
    """The first day of every day, week (from Monday) or month in the period, also the empty ones."""
    day = first
    if size == "week":
        day = first - timedelta(days=first.weekday())
    elif size == "month":
        day = first.replace(day=1)
    out = []
    while day <= last:
        out.append(day)
        if size == "month":
            day = (day + timedelta(days=32)).replace(day=1)
        else:
            day += timedelta(days=7 if size == "week" else 1)
    return out
