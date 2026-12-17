"""Dashboard figures and reports, counted from real rows (needs PostgreSQL)."""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from openpyxl import load_workbook
from pydantic import ValidationError
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.analytics.filters import AnalyticsQuery, buckets, resolve
from app.database.session import get_sessionmaker
from app.main import app
from app.models import (
    Activity,
    ActivityKind,
    Call,
    CallDirection,
    CallStatus,
    Conversation,
    ConversationChannel,
    ConversationEvent,
    ConversationMessage,
    Customer,
    HandoffStatus,
    Lead,
    LeadAssessment,
    LeadStatus,
    MessageRole,
    OutcomeType,
    PipelineStatus,
    Product,
    SalesOutcome,
)
from tests.test_crm import Office, Person, number, office  # noqa: F401  (fixture)

pytestmark = pytest.mark.db

API = "/api/v1/analytics"
TZ = ZoneInfo("Asia/Karachi")
P = PipelineStatus
MARCH = {"period": "custom", "date_from": "2026-03-01", "date_to": "2026-03-31"}
PATHS = ("overview", "calls", "sales", "leads", "agent-performance", "conversion-funnel", "filters", "reports")


def at(day: int, hour: int = 12, month: int = 3) -> datetime:
    return datetime(2026, month, day, hour, tzinfo=TZ)


@dataclass
class Seed:
    """Writes rows the way the CRM, the telephone and the voice engine do."""

    db: Session
    office: Office

    def customer(self, when: datetime, name: str = "Sara Khan", owner: uuid.UUID | None = None) -> Customer:
        c = Customer(
            id=uuid.uuid4(), organization_id=self.office.org, full_name=name, phone_number=number(), assigned_to=owner, created_at=when
        )
        self.db.add(c)
        self.db.flush()
        return c

    def lead(self, customer: Customer, when: datetime, *path: PipelineStatus, **values: Any) -> Lead:
        lead = Lead(
            id=uuid.uuid4(), organization_id=self.office.org, customer_id=customer.id, status=LeadStatus.NEW,
            pipeline_status=path[-1] if path else P.NEW, created_at=when, last_activity_at=when, **{"score": 0, **values},
        )
        self.db.add(lead)
        self.db.flush()
        before = P.NEW
        for step, status in enumerate(path, 1):
            self.activity(lead, ActivityKind.LEAD_STATUS, when + timedelta(hours=step), {"from": before.value, "to": status.value})
            before = status
        return lead

    def activity(self, lead: Lead, kind: ActivityKind, when: datetime, data: dict[str, Any]) -> None:
        self.db.add(Activity(
            organization_id=self.office.org, customer_id=lead.customer_id, lead_id=lead.id, kind=kind, text="x", data=data, occurred_at=when
        ))
        self.db.flush()

    def call(
        self, when: datetime, *, customer: Customer | None = None, lead: Lead | None = None, out: bool = False, answered: bool = True,
        status: CallStatus = CallStatus.COMPLETED, result: str = "customer_hung_up", seconds: float = 60, said: int = 1, **values: Any,
    ) -> Call:
        talk = None
        if answered:
            talk = Conversation(id=uuid.uuid4(), channel=ConversationChannel.PHONE)
            self.db.add(talk)
            self.db.flush()
            for i in range(said):
                self.db.add(ConversationMessage(conversation_id=talk.id, sequence=2 * i + 1, role=MessageRole.USER, content="Hi"))
                self.db.add(ConversationMessage(
                    conversation_id=talk.id, sequence=2 * i + 2, role=MessageRole.ASSISTANT, content="Hello",
                    meta={"provider_timings_ms": {"total": 800.0 + 200 * i}},
                ))
        call = Call(
            id=uuid.uuid4(), organization_id=self.office.org, provider="fake",
            direction=CallDirection.OUTBOUND if out else CallDirection.INBOUND, status=status, result=result,
            phone_number=customer.phone_number if customer else "anonymous", customer_id=customer.id if customer else None,
            lead_id=lead.id if lead else None, conversation_id=talk.id if talk else None, started_at=when,
            answered_at=when if answered else None, ended_at=when + timedelta(seconds=seconds), duration_s=seconds if answered else 0, **values,
        )
        self.db.add(call)
        self.db.flush()
        return call

    def event(self, call: Call, event_type: str, ms: float | None = None, /, **data: Any) -> None:
        self.db.add(ConversationEvent(session_id=uuid.uuid4(), conversation_id=call.conversation_id, event_type=event_type, duration_ms=ms, data=data))
        self.db.flush()

    def sale(self, lead: Lead, when: datetime, amount: str | None = "100", currency: str | None = "USD", **values: Any) -> SalesOutcome:
        s = SalesOutcome(
            id=uuid.uuid4(), lead_id=lead.id, reported_by="Test", occurred_at=when,
            amount=Decimal(amount) if amount else None, currency=currency, **{"type": OutcomeType.PURCHASE, "reference": f"T-{uuid.uuid4().hex[:12]}", **values},
        )
        self.db.add(s)
        self.db.flush()
        return s

    def product(self, name: str) -> Product:
        p = Product(id=uuid.uuid4(), name=name, name_key=f"{name} {uuid.uuid4()}".lower())
        self.db.add(p)
        self.db.flush()
        self.products.append(p.id)
        return p

    def __post_init__(self) -> None:
        self.products: list[uuid.UUID] = []


@pytest.fixture
def seed(office: Office) -> Iterator[Seed]:  # noqa: F811
    with get_sessionmaker()() as db:
        s = Seed(db, office)
        yield s
        db.rollback()
        db.execute(delete(SalesOutcome).where(SalesOutcome.organization_id == office.org))
        db.execute(delete(Product).where(Product.id.in_(s.products)))
        db.commit()


def ask(person: Person, path: str, code: int = 200, /, **params: Any) -> Any:
    return person.get(f"{API}/{path}", code, **{k: str(v) for k, v in params.items()})


def values(overview: dict[str, Any]) -> dict[str, float]:
    return {k: m["value"] for k, m in overview["metrics"].items()}


# --- periods -----------------------------------------------------------------------------------


def test_periods_use_the_business_time_zone_and_the_same_length_before() -> None:
    now = datetime(2026, 3, 10, 20, 30, tzinfo=UTC)  # 01:30 on the 11th in Karachi
    r = resolve(AnalyticsQuery(period="today"), "Asia/Karachi", now)
    assert (r.first, r.now.start, r.now.end) == (date(2026, 3, 11), datetime(2026, 3, 10, 19, tzinfo=UTC), now)
    assert (r.before.start, r.before.end) == (datetime(2026, 3, 9, 19, tzinfo=UTC), datetime(2026, 3, 9, 20, 30, tzinfo=UTC))
    r = resolve(AnalyticsQuery(period="7d"), "Asia/Karachi", now)
    assert (r.first, r.last) == (date(2026, 3, 5), date(2026, 3, 11)) and r.now.end - r.now.start == r.before.end - r.before.start
    r = resolve(AnalyticsQuery(period="month"), "Asia/Karachi", now)
    assert r.first == date(2026, 3, 1) and r.before.start == datetime(2026, 1, 31, 19, tzinfo=UTC)
    r = resolve(AnalyticsQuery(period="custom", date_from=date(2026, 2, 1), date_to=date(2026, 2, 10)), "Asia/Karachi", now)
    assert r.before.end == r.now.start and r.now.end - r.now.start == timedelta(days=10) == r.before.end - r.before.start
    # The previous month is shorter: the comparison never runs into the current period.
    r = resolve(AnalyticsQuery(period="month"), "Asia/Karachi", datetime(2026, 3, 31, 12, tzinfo=UTC))
    assert r.before.end == r.now.start


def test_buckets_have_no_gaps() -> None:
    assert buckets(date(2026, 2, 27), date(2026, 3, 1), "day") == [date(2026, 2, 27), date(2026, 2, 28), date(2026, 3, 1)]
    assert buckets(date(2026, 3, 4), date(2026, 3, 10), "week") == [date(2026, 3, 2), date(2026, 3, 9)]
    assert buckets(date(2025, 12, 31), date(2026, 2, 1), "month") == [date(2025, 12, 1), date(2026, 1, 1), date(2026, 2, 1)]


@pytest.mark.parametrize("bad", [
    {"period": "custom"}, {"period": "custom", "date_from": "2026-03-02", "date_to": "2026-03-01"}, {"period": "7d", "date_from": "2026-03-02"},
    {"period": "custom", "date_from": "2020-01-01", "date_to": "2026-01-01"}, {"period": "year"}, {"call_outcome": "x'; DROP TABLE calls"},
    {"product_id": "1"}, {"lead_status": "happy"}, {"unknown": "1"},
])
def test_wrong_filters_are_refused(bad: dict[str, str], office: Office) -> None:  # noqa: F811
    with pytest.raises(ValidationError):
        AnalyticsQuery(**bad)  # type: ignore[arg-type]
    for path in ("overview", "calls", "sales", "leads", "agent-performance", "conversion-funnel"):
        ask(office.owner, path, 422, **bad)
    ask(office.owner, "reports", 422, type="daily_calls", **bad)


def test_other_wrong_parameters_are_refused(office: Office) -> None:  # noqa: F811
    ask(office.owner, "calls", 422, bucket="hour")
    ask(office.owner, "leads", 422, stage="lost")
    ask(office.owner, "leads", 422, limit=1000)
    ask(office.owner, "reports", 422)
    ask(office.owner, "reports", 422, type="daily_calls", format="pdf")
    ahead = (datetime.now(TZ) + timedelta(days=3)).date()
    assert ask(office.owner, "overview", 422, period="custom", date_from=ahead, date_to=ahead)["error"]["code"] == "invalid_period"


# --- overview and calls --------------------------------------------------------------------------


def test_overview_counts_real_rows_and_compares_with_the_period_before(seed: Seed) -> None:
    old = seed.customer(at(1, month=1))
    new = seed.customer(at(5))
    seed.call(at(10, month=2), customer=old, seconds=100)
    seed.call(at(5), customer=new, seconds=90)
    seed.call(at(6), customer=new, out=True, seconds=30)
    seed.call(at(6), customer=old, answered=False, status=CallStatus.NO_ANSWER, result="no_answer")  # missed
    seed.call(at(7), customer=old, answered=False, status=CallStatus.BUSY, result="busy", out=True)  # not reached
    seed.call(at(8), customer=old, answered=False, status=CallStatus.FAILED, result="failed", out=True, failure_reason="SIP 503")
    seed.lead(old, at(10, month=2))
    a = seed.lead(new, at(5), P.INTERESTED)
    b = seed.lead(new, at(5), P.INTERESTED, P.QUALIFIED, P.CONVERTED)
    seed.lead(old, at(9))
    seed.sale(b, at(9), "250.50")
    seed.db.commit()
    result = ask(seed.office.owner, "overview", **MARCH)
    assert values(result) == {
        "total_calls": 5, "answered_calls": 2, "missed_calls": 1, "not_reached_calls": 1, "failed_calls": 1, "talk_seconds": 120,
        "total_customers": 2, "new_leads": 3, "interested_leads": 2, "qualified_leads": 1, "converted_leads": 1, "confirmed_sales": 1,
    }
    m = result["metrics"]
    assert m["total_calls"] == {"value": 5, "previous": 1, "change_percent": 400}
    assert m["total_customers"]["change_percent"] == 100
    assert m["converted_leads"] == {"value": 1, "previous": 0, "change_percent": None}  # from 0 there is no percentage
    assert result["confirmed_revenue"] == [{"currency": "USD", "amount": 250.5}]
    assert a.pipeline_status is P.INTERESTED


def test_no_comparison_when_recording_started_too_late(seed: Seed) -> None:
    c = seed.customer(at(5))
    seed.call(at(5), customer=c)
    seed.db.commit()
    assert all(m["previous"] is None and m["change_percent"] is None for m in ask(seed.office.owner, "overview", **MARCH)["metrics"].values())


def test_call_analytics_by_day_week_and_month(seed: Seed) -> None:
    c = seed.customer(at(1))
    seed.call(at(2, 1), customer=c, seconds=40)  # still the 1st in UTC
    seed.call(at(2, 23), customer=c, seconds=80, out=True, result="ended_by_us")
    seed.call(at(20), customer=c, answered=False, status=CallStatus.BUSY, result="busy", out=True)
    seed.call(at(21), customer=c, answered=False, status=CallStatus.FAILED, result="failed", failure_reason="SIP 503", out=True)
    seed.db.add(Call(provider="fake", organization_id=seed.office.org, direction=CallDirection.INBOUND, status=CallStatus.IN_PROGRESS, phone_number="1", started_at=at(3)))
    seed.db.commit()
    r = ask(seed.office.owner, "calls", **MARCH)
    assert len(r["trend"]) == 31
    day = r["trend"][1]
    assert (day["start"], day["total"], day["inbound"], day["outbound"], day["average_seconds"]) == ("2026-03-02", 2, 1, 1, 60)
    t = r["totals"]
    assert (t["total"], t["answered"], t["missed"], t["not_reached"], t["failed"], t["talk_seconds"]) == (4, 2, 0, 1, 1, 120)  # a running call is not counted
    assert t["answered"] + t["missed"] + t["not_reached"] + t["failed"] == t["total"]
    assert {o["key"]: o["count"] for o in r["outcomes"]} == {"customer_hung_up": 1, "ended_by_us": 1, "busy": 1, "failed": 1}
    assert {o["key"]: o["count"] for o in r["failure_reasons"]} == {"SIP 503": 1, "busy": 1}
    weeks = ask(seed.office.owner, "calls", bucket="week", **MARCH)["trend"]
    assert [w["total"] for w in weeks] == [0, 2, 0, 2, 0, 0] and weeks[1]["start"] == "2026-03-02"
    months = ask(seed.office.owner, "calls", bucket="month", period="custom", date_from="2026-02-10", date_to="2026-03-31")["trend"]
    assert [(m["start"], m["total"]) for m in months] == [("2026-02-01", 0), ("2026-03-01", 4)]


def test_date_filter_includes_both_days_and_nothing_else(seed: Seed) -> None:
    c = seed.customer(at(1))
    for when in (at(9, 23), at(10, 0), at(11, 23), at(12, 0)):
        seed.call(when, customer=c)
        seed.lead(c, when)
    seed.db.commit()
    v = values(ask(seed.office.owner, "overview", period="custom", date_from="2026-03-10", date_to="2026-03-11"))
    assert v["total_calls"] == 2 and v["new_leads"] == 2


# --- sales, products, funnel -------------------------------------------------------------------------


def assessment(seed: Seed, lead: Lead, when: datetime, **values: Any) -> None:
    call = seed.call(when, lead=lead, customer=seed.db.get(Customer, lead.customer_id))
    seed.db.add(LeadAssessment(
        lead_id=lead.id, conversation_id=call.conversation_id, score=60, band="warm", stage="closing", message_count=2, last_message_at=when, **values
    ))
    seed.db.flush()


def test_purchase_intent_is_never_a_sale(seed: Seed) -> None:
    c = seed.customer(at(1))
    wants = seed.lead(c, at(3), P.INTERESTED, P.QUALIFIED, buying_intent="wants_to_buy")
    assessment(seed, wants, at(3), purchase_intent=True)
    bought = seed.lead(c, at(4), P.QUALIFIED, P.CONVERTED)
    assessment(seed, bought, at(4), purchase_intent=True)
    seed.sale(bought, at(5), "80", "PKR")
    seed.sale(bought, at(6), None, None, type=OutcomeType.APPOINTMENT, reference=None)
    gone = seed.lead(c, at(4), P.LOST)
    assessment(seed, gone, at(4), purchase_intent=True, declined=True)
    seed.db.commit()
    r = ask(seed.office.owner, "sales", **MARCH)
    assert (r["purchase_intent"], r["confirmed_sales"], r["converted"], r["lost"], r["qualified"]) == (1, 1, 1, 1, 2)
    assert r["conversion_rate"] == 33.3 and r["confirmed_revenue"] == [{"currency": "PKR", "amount": 80}]
    assert {o["key"]: o["count"] for o in r["outcomes"]} == {"purchase": 1, "appointment": 1}
    days = {p["start"]: p for p in r["trend"]}
    assert days["2026-03-05"]["confirmed_sales"] == 1 and days["2026-03-05"]["revenue"] == {"PKR": 80}
    assert days["2026-03-04"]["new_leads"] == 2 and days["2026-03-04"]["converted"] == 1


def test_a_corrected_status_no_longer_counts(seed: Seed) -> None:
    seed.lead(seed.customer(at(1)), at(3), P.QUALIFIED, P.CONVERTED, P.CONTACTED)
    seed.db.commit()
    r = ask(seed.office.owner, "sales", **MARCH)
    assert (r["qualified"], r["converted"], r["conversion_rate"]) == (0, 0, 0)
    assert [s["count"] for s in ask(seed.office.owner, "conversion-funnel", **MARCH)["stages"]] == [1, 1, 0, 0, 0]


def test_products_and_the_product_filter(seed: Seed) -> None:
    buds, watch = seed.product("Test Buds"), seed.product("Test Watch")
    c, other = seed.customer(at(1)), seed.customer(at(1))
    first = seed.lead(c, at(3), P.CONVERTED, product_id=buds.id, product_name="Test Buds")
    seed.activity(first, ActivityKind.PRODUCT_INTEREST, at(3), {"product_id": str(watch.id), "wanted": False})
    seed.activity(first, ActivityKind.PRODUCT_INTEREST, at(3), {"product_id": str(buds.id), "wanted": True})  # counted once
    second = seed.lead(other, at(4), product_id=watch.id, product_name="Test Watch")
    seed.sale(first, at(5), "40", product_id=buds.id)
    seed.sale(first, at(6), "60")  # the product of the lead
    seed.call(at(3), customer=c, lead=first)
    seed.call(at(4), customer=other, lead=second)
    seed.call(at(4), customer=other, lead=second)
    seed.db.commit()
    rows = {p["name"]: p for p in ask(seed.office.owner, "sales", **MARCH)["products"]}
    assert (rows["Test Buds"]["interested_leads"], rows["Test Buds"]["confirmed_sales"], rows["Test Buds"]["revenue"][0]["amount"]) == (1, 2, 100)
    assert (rows["Test Watch"]["interested_leads"], rows["Test Watch"]["confirmed_sales"]) == (2, 0)
    only = {**MARCH, "product_id": buds.id}
    v = values(ask(seed.office.owner, "overview", **only))
    assert (v["total_calls"], v["new_leads"], v["confirmed_sales"], v["total_customers"]) == (1, 1, 2, 1)
    assert [p["name"] for p in ask(seed.office.owner, "sales", **only)["products"]] == ["Test Buds"]
    assert ask(seed.office.owner, "leads", **only)["total"] == 1
    assert ask(seed.office.owner, "agent-performance", **only)["totals"]["handled"] == 1
    assert ask(seed.office.owner, "conversion-funnel", **only)["stages"][0]["count"] == 1
    assert ask(seed.office.owner, "leads", **{**MARCH, "product_id": watch.id})["total"] == 2  # talked about also counts


def test_status_and_outcome_filters_apply_everywhere(seed: Seed) -> None:
    c, d = seed.customer(at(1)), seed.customer(at(1))
    a, b = seed.lead(c, at(3), P.QUALIFIED), seed.lead(d, at(3), P.LOST)
    seed.call(at(3), customer=c, lead=a, result="ended_by_us")
    seed.call(at(4), customer=d, lead=b)
    seed.db.commit()
    for extra in ({"lead_status": "qualified"}, {"call_outcome": "ended_by_us"}):
        v = values(ask(seed.office.owner, "overview", **MARCH, **extra))
        assert (v["total_calls"], v["new_leads"], v["qualified_leads"], v["total_customers"]) == (1, 1, 1, 1), extra
        assert ask(seed.office.owner, "calls", **MARCH, **extra)["totals"]["total"] == 1
        assert ask(seed.office.owner, "sales", **MARCH, **extra)["lost"] == 0
        assert ask(seed.office.owner, "conversion-funnel", **MARCH, **extra)["stages"][0]["count"] == 1
        assert ask(seed.office.owner, "agent-performance", **MARCH, **extra)["totals"]["handled"] == 1
        assert ask(seed.office.owner, "leads", **MARCH, **extra)["items"][0]["id"] == str(a.id)
        assert ask(seed.office.owner, "reports", type="lead_performance", **MARCH, **extra)["total"] == 1


def test_funnel_stages_and_the_leads_behind_them(seed: Seed) -> None:
    c = seed.customer(at(1), "Funnel Person")
    seed.lead(c, at(2))
    called = seed.lead(c, at(2), P.LOST)
    seed.call(at(2), customer=c, lead=called)  # lost, but was spoken to
    seed.lead(c, at(3), P.CONTACTED)
    seed.lead(c, at(3), P.INTERESTED)
    seed.lead(c, at(3), P.QUALIFIED, P.LOST)
    seed.lead(c, at(3), P.CONTACTED, P.INTERESTED, P.QUALIFIED, P.CONVERTED)
    seed.lead(c, at(3, month=2), P.CONVERTED)  # another month
    seed.db.commit()
    r = ask(seed.office.owner, "conversion-funnel", **MARCH)
    assert [(s["stage"], s["count"]) for s in r["stages"]] == [("new", 6), ("contacted", 5), ("interested", 3), ("qualified", 2), ("converted", 1)]
    assert r["lost"] == 2 and r["stages"][4]["percent_of_new"] == 16.7 and r["stages"][4]["percent_of_previous"] == 50
    for s in r["stages"]:
        assert ask(seed.office.owner, "leads", stage=s["stage"], **MARCH)["total"] == s["count"]
    page = ask(seed.office.owner, "leads", limit=2, offset=4, **MARCH)
    assert len(page["items"]) == 2 and page["total"] == 6
    assert ask(seed.office.owner, "leads", q="nobody", **MARCH)["total"] == 0
    assert ask(seed.office.owner, "leads", q="funnel per", **MARCH)["total"] == 6
    assert {s["key"]: s["count"] for s in page["by_status"]}["lost"] == 2


# --- the AI agent ----------------------------------------------------------------------------------------


def test_agent_figures_come_from_measurements(seed: Seed) -> None:
    c = seed.customer(at(1))
    good = seed.call(at(3), customer=c, said=2, handoff_status=HandoffStatus.COMPLETED, result="transferred")
    for response, tts, stt in ((2000, 700, 200), (4000, 900, 400)):
        seed.event(good, "stt_completed", stt)
        seed.event(good, "tts_started", tts, kind="reply", response_ms=response)
    seed.event(good, "tts_started", 5, kind="prompt", response_ms=1)  # a fixed sentence is not an AI answer
    seed.event(good, "ai_interrupted", kind="reply")
    seed.event(good, "ai_interrupted", kind="prompt")
    seed.event(good, "error", code="tts_failed")
    seed.call(at(4), customer=c, said=0, result="customer_silent")
    seed.call(at(4), customer=c, result="audio_failed", handoff_status=HandoffStatus.FAILED)
    seed.call(at(4), customer=c, answered=False, status=CallStatus.NO_ANSWER, result="no_answer")
    seed.db.commit()
    r = ask(seed.office.owner, "agent-performance", **MARCH)
    t = r["totals"]
    assert (t["handled"], t["successful"], t["silent"], t["failed"]) == (3, 1, 1, 1) and r["completion_rate"] == 33.3
    assert (t["handoffs_requested"], t["handoffs_completed"], r["handoffs_failed"]) == (2, 1, 1)
    assert (t["replies"], t["interrupted"], r["interruption_rate"]) == (2, 1, 50)
    assert r["response"] == {"count": 2, "average_ms": 3000, "median_ms": 3000, "p95_ms": 3900}
    assert (r["stt"]["average_ms"], r["tts"]["average_ms"]) == (300, 800)
    assert r["ollama"]["count"] == 3 and r["ollama"]["average_ms"] == 866.7  # 800, 1000, 800
    assert r["errors"] == [{"key": "tts_failed", "count": 1}]
    days = {p["start"]: p for p in r["trend"]}
    assert days["2026-03-03"]["response_ms"] == 3000 and days["2026-03-04"]["response_ms"] is None and days["2026-03-05"]["handled"] == 0


# --- empty data, rights ----------------------------------------------------------------------------------------


def test_empty_data_gives_zeros_and_no_invented_rates(office: Office) -> None:  # noqa: F811
    me = office.owner
    r = ask(me, "overview")
    assert set(values(r).values()) == {0} and r["confirmed_revenue"] == []
    assert all(m["change_percent"] is None for m in r["metrics"].values())
    calls = ask(me, "calls")
    assert calls["totals"]["average_seconds"] is None and calls["outcomes"] == [] and len(calls["trend"]) == 30
    sales = ask(me, "sales")
    assert sales["conversion_rate"] is None and sales["products"] == []
    agent = ask(me, "agent-performance")
    assert agent["completion_rate"] is None and agent["response"] == {"count": 0, "average_ms": None, "median_ms": None, "p95_ms": None}
    assert all(s["count"] == 0 and s["percent_of_new"] is None for s in ask(me, "conversion-funnel")["stages"])
    assert ask(me, "leads")["items"] == []
    for kind in ("daily_calls", "weekly_calls", "monthly_sales", "lead_performance", "agent_performance"):
        for file in ("csv", "xlsx"):
            assert download(me, type=kind, format=file).content


def test_every_endpoint_needs_a_login(office: Office) -> None:  # noqa: F811
    declared = {p.removeprefix(API + "/"): ops for p, ops in app.openapi()["paths"].items() if p.startswith(API + "/")}
    assert set(declared) == set(PATHS) and all(set(ops) == {"get"} for ops in declared.values())
    for path in PATHS:
        for headers in ({}, {"Authorization": "Bearer wrong"}):
            r = office.client.get(f"{API}/{path}", headers=headers, params={"type": "daily_calls", "format": "csv"} if path == "reports" else {})
            assert r.status_code == 401, path


def test_users_see_only_the_customers_they_may_see(seed: Seed) -> None:
    o = seed.office
    mine, other, free = seed.customer(at(1), "Mine", o.rep.id), seed.customer(at(1), "Secret", o.rep2.id), seed.customer(at(1), "Free")
    for c in (mine, other, free):
        lead = seed.lead(c, at(3), P.CONVERTED)
        seed.sale(lead, at(4))
        seed.event(seed.call(at(3), customer=c, lead=lead), "stt_completed", 100)
    seed.call(at(3))  # hidden number: no customer
    seed.db.commit()

    def seen(p: Person) -> tuple[float, ...]:
        v = values(ask(p, "overview", **MARCH))
        return v["total_calls"], v["new_leads"], v["confirmed_sales"], v["total_customers"]

    assert seen(o.owner) == seen(o.admin) == (4, 3, 3, 3)
    assert seen(o.rep) == (2, 2, 2, 2) and seen(o.stranger) == (0, 0, 0, 0)
    assert ask(o.rep, "agent-performance", **MARCH)["stt"]["count"] == 2
    assert ask(o.rep, "conversion-funnel", **MARCH)["stages"][4]["count"] == 2
    assert ask(o.rep, "sales", **MARCH)["confirmed_sales"] == 2
    for p, hidden in ((o.rep, True), (o.admin, False)):
        text = download(p, type="lead_performance", format="csv", **MARCH).content.decode("utf-8-sig")
        assert ("Secret" not in text) is hidden and "Mine" in text
    assert "Mine" not in download(o.stranger, type="lead_performance", format="csv", **MARCH).text
    assert ask(o.stranger, "filters")["call_outcomes"] == []


def test_a_sale_still_counts_after_the_customer_was_erased(seed: Seed) -> None:
    c = seed.customer(at(1))
    sale = seed.sale(seed.lead(c, at(3), P.CONVERTED), at(4))
    seed.db.commit()
    seed.office.admin.ask("DELETE", f"/customers/{c.id}", 204)
    assert values(ask(seed.office.owner, "overview", **MARCH))["confirmed_sales"] == 1
    assert values(ask(seed.office.rep, "overview", **MARCH))["confirmed_sales"] == 0
    assert values(ask(seed.office.stranger, "overview", **MARCH))["confirmed_sales"] == 0
    seed.db.refresh(sale)
    assert sale.lead_id is None


# --- reports -------------------------------------------------------------------------------------------------------


def download(person: Person, **params: Any) -> Any:
    r = person.client.get(f"{API}/reports", params={k: str(v) for k, v in params.items()}, headers={"Authorization": f"Bearer {person.token}"})
    assert r.status_code == 200, r.text
    assert r.headers["content-disposition"].startswith(f'attachment; filename="{params["type"]}_')
    assert r.headers["cache-control"] == "no-store"
    return r


def test_csv_export(seed: Seed) -> None:
    c = seed.customer(at(1), '=HYPERLINK("http://evil.example")')
    lead = seed.lead(c, at(3), P.INTERESTED, score=40, source="Straße, web")
    sale = seed.sale(lead, at(4))
    seed.call(at(3), customer=c, lead=lead)
    seed.db.commit()
    content = download(seed.office.owner, type="lead_performance", format="csv", **MARCH).content
    assert content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))
    assert len(rows) == 1
    assert rows[0]["Customer"].startswith("'=") and rows[0]["Source"] == "Straße, web"
    assert (rows[0]["Status"], rows[0]["Score"], rows[0]["Added"]) == ("interested", "40", "2026-03-03 12:00:00")
    assert rows[0]["Confirmed orders"] == sale.reference
    assert c.phone_number not in content.decode("utf-8-sig")
    days = list(csv.DictReader(io.StringIO(download(seed.office.owner, type="daily_calls", format="csv", **MARCH).content.decode("utf-8-sig"))))
    assert len(days) == 31 and days[2] == {
        "Day": "2026-03-03", "Calls": "1", "Incoming": "1", "Outgoing": "0", "Answered": "1", "Missed": "0", "Not reached": "0", "Failed": "0",
        "Talk time (min)": "1.0", "Average length (s)": "60.0",
    }


def test_excel_export(seed: Seed) -> None:
    c = seed.customer(at(1), "=1+1")
    lead = seed.lead(c, at(3), P.CONVERTED)
    seed.sale(lead, at(4), "70", "PKR")
    seed.sale(lead, at(5), "20", "USD")
    seed.db.commit()
    r = download(seed.office.owner, type="lead_performance", format="xlsx", **MARCH, lead_status="converted")
    book = load_workbook(io.BytesIO(r.content))
    sheet = book["Report"]
    assert sheet.max_row == 2 and sheet["A2"].value == "=1+1" and sheet["A2"].data_type == "s"  # text, not a formula
    about = {row[0].value: row[1].value for row in book["About"].iter_rows()}
    assert about["Period"] == "2026-03-01 to 2026-03-31 (Asia/Karachi)" and about["Lead status"] == "converted"
    sales = load_workbook(io.BytesIO(download(seed.office.owner, type="monthly_sales", format="xlsx", **MARCH).content))["Report"]
    head, row = ([x.value for x in r] for r in sales.iter_rows())
    figures = dict(zip(head, row, strict=True))
    assert figures["Month from"] == datetime(2026, 3, 1)
    assert (figures["Confirmed sales"], figures["Confirmed amount (PKR)"], figures["Confirmed amount (USD)"]) == (2, 70, 20)


def test_report_preview_has_pages(seed: Seed) -> None:
    seed.call(at(30), customer=seed.customer(at(1)))
    seed.db.commit()
    r = ask(seed.office.owner, "reports", type="daily_calls", limit=10, offset=25, **MARCH)
    assert r["total"] == 31 and len(r["rows"]) == 6 and r["rows"][4][:2] == ["2026-03-30", 1]
    weekly = ask(seed.office.owner, "reports", type="weekly_calls", **MARCH)
    assert weekly["total"] == 6 and weekly["columns"][0] == "Week from"
    assert ask(seed.office.owner, "reports", type="agent_performance", limit=100, **MARCH)["rows"][29][1] == 1
