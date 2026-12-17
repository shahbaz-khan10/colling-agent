"""Reports as rows, and as CSV or Excel files. They use the same figures, filters and rights
as the dashboard."""

from __future__ import annotations

import csv
import io
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.analytics.filters import AnalyticsQuery, ReportType
from app.analytics.service import Analytics
from app.core.exceptions import AppError
from app.models import Lead, OutcomeType, Product, SalesOutcome, User

MAX_ROWS = 50_000


class ReportTooLargeError(AppError):
    status_code = 422
    code = "report_too_large"


@dataclass
class Report:
    title: str
    columns: list[str]
    rows: list[list[Any]]


def _seconds(ms: float | None) -> float | None:
    return None if ms is None else round(ms / 1000, 2)


def _calls(a: Analytics, size: str, label: str) -> tuple[list[str], list[list[Any]]]:
    columns = [label, "Calls", "Incoming", "Outgoing", "Answered", "Missed", "Not reached", "Failed", "Talk time (min)", "Average length (s)"]
    rows = [
        [p.start, p.total, p.inbound, p.outbound, p.answered, p.missed, p.not_reached, p.failed, round(p.talk_seconds / 60, 1), p.average_seconds]
        for p in a.call_trend(size)  # type: ignore[arg-type]
    ]
    return columns, rows


def _daily(a: Analytics) -> tuple[list[str], list[list[Any]]]:
    return _calls(a, "day", "Day")


def _weekly(a: Analytics) -> tuple[list[str], list[list[Any]]]:
    return _calls(a, "week", "Week from")


def _monthly_sales(a: Analytics) -> tuple[list[str], list[list[Any]]]:
    points = a.sales_trend("month")
    currencies = sorted({c for p in points for c in p.revenue})
    columns = ["Month from", "New leads", "Qualified", "Converted", "Lost", "Confirmed sales", *(f"Confirmed amount ({c})" for c in currencies)]
    rows = [
        [p.start, p.new_leads, p.qualified, p.converted, p.lost, p.confirmed_sales, *(p.revenue.get(c, 0) for c in currencies)] for p in points
    ]
    return columns, rows


def _leads(a: Analytics) -> tuple[list[str], list[list[Any]]]:
    """Names, but no phone numbers or e-mail addresses: those stay in the CRM."""
    found = a.db.execute(a.lead_rows().limit(MAX_ROWS + 1)).all()
    if len(found) > MAX_ROWS:
        raise ReportTooLargeError(f"The report has more than {MAX_ROWS} rows. Choose a shorter period.")
    staff = select(User.id, User.full_name).where(User.organization_id == a.user.organization_id)
    people: dict[Any, str] = {i: name for i, name in a.db.execute(staff).all()}
    orders: dict[Any, list[str]] = {}
    bought = a._cohort(select(SalesOutcome.lead_id, SalesOutcome.reference).select_from(SalesOutcome).join(Lead, Lead.id == SalesOutcome.lead_id))
    for lead_id, reference in a.db.execute(bought.where(SalesOutcome.type == OutcomeType.PURCHASE)).all():
        orders.setdefault(lead_id, []).append(reference)
    tz = ZoneInfo(a.range.tz)

    def local(value: datetime | None) -> datetime | None:
        return value.astimezone(tz).replace(tzinfo=None, microsecond=0) if value else None

    columns = ["Customer", "Company", "Interested in", "Status", "Score", "Budget", "Currency", "Source", "Assigned to", "Added", "Last activity", "Confirmed orders"]
    rows = [
        [
            c.full_name or "Unknown name", c.company, x.product_name, x.pipeline_status.value.replace("_", " "), x.score, x.budget_amount,
            x.budget_currency, x.source, people.get(x.assigned_to), local(x.created_at), local(x.last_activity_at), ", ".join(orders.get(x.id, [])),
        ]
        for x, c in found
    ]
    return columns, rows


def _agent(a: Analytics) -> tuple[list[str], list[list[Any]]]:
    columns = [
        "Day", "AI calls", "Successful", "Customer silent", "Failed", "Hand-overs asked", "Hand-overs done", "Answers", "Interrupted",
        "Response time (s)", "Speech recognition (s)", "Ollama (s)", "Speech generation (s)",
    ]
    rows = [
        [
            p.start, p.handled, p.successful, p.silent, p.failed, p.handoffs_requested, p.handoffs_completed, p.replies, p.interrupted,
            _seconds(p.response_ms), _seconds(p.stt_ms), _seconds(p.ollama_ms), _seconds(p.tts_ms),
        ]
        for p in a.agent_trend("day")
    ]
    return columns, rows


_BUILD: dict[str, tuple[str, Callable[[Analytics], tuple[list[str], list[list[Any]]]]]] = {
    "daily_calls": ("Daily calling report", _daily),
    "weekly_calls": ("Weekly calling report", _weekly),
    "monthly_sales": ("Monthly sales report", _monthly_sales),
    "lead_performance": ("Lead performance report", _leads),
    "agent_performance": ("AI agent performance report", _agent),
}


def build(a: Analytics, kind: ReportType) -> Report:
    title, make = _BUILD[kind]
    return Report(title, *make(a))


def describe(a: Analytics, query: AnalyticsQuery) -> list[tuple[str, str]]:
    """What the figures in a file stand for."""
    product = a.db.scalar(select(Product.name).where(Product.id == query.product_id)) if query.product_id else None
    return [
        ("Period", f"{a.range.first} to {a.range.last} ({a.range.tz})"),
        ("Product", (product or "Unknown product") if query.product_id else "All"),
        ("Lead status", query.lead_status.value.replace("_", " ") if query.lead_status else "All"),
        ("Call outcome", query.call_outcome.replace("_", " ") if query.call_outcome else "All"),
        ("Created by", a.user.full_name),
    ]


def _safe(value: Any) -> Any:
    """Names come from callers: a spreadsheet must not run one that looks like a formula."""
    if isinstance(value, str) and (value.lstrip()[:1] in ("=", "+", "-", "@") or value[:1] in ("\t", "\r")):
        return "'" + value
    return value


def to_csv(report: Report) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(report.columns)
    for row in report.rows:
        writer.writerow(["" if v is None else v.isoformat(" ") if isinstance(v, datetime) else _safe(v) for v in row])
    return out.getvalue().encode("utf-8-sig")  # Excel needs the mark to read the names


def to_xlsx(report: Report, about: list[tuple[str, str]]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    book = Workbook(write_only=True)
    sheet, notes = book.create_sheet("Report"), book.create_sheet("About")

    def cell(target: Any, value: Any, bold: bool = False) -> Any:
        c = WriteOnlyCell(target, value=float(value) if isinstance(value, Decimal) else value)
        if isinstance(value, str):
            c.data_type = "s"  # text, also when it begins with "="
        elif isinstance(value, datetime):
            c.number_format = "yyyy-mm-dd hh:mm"
        elif isinstance(value, date):
            c.number_format = "yyyy-mm-dd"
        if bold:
            c.font = Font(bold=True)
        return c

    sheet.freeze_panes = "A2"
    for i, name in enumerate(report.columns, 1):
        longest = max((len(str(r[i - 1])) for r in report.rows[:200] if r[i - 1] is not None), default=0)
        sheet.column_dimensions[get_column_letter(i)].width = min(40, max(len(name), longest) + 2)
    sheet.append([cell(sheet, c, bold=True) for c in report.columns])
    for row in report.rows:
        sheet.append([cell(sheet, v) for v in row])
    notes.column_dimensions["A"].width, notes.column_dimensions["B"].width = 18, 60
    for name, value in [("Report", report.title), *about]:
        notes.append([cell(notes, name, bold=True), cell(notes, value)])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()

