"""Sales closing: test drive -> day -> time -> availability -> confirmation -> booking that
really exists, callbacks, and the guardrail against invented bookings."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from app.database.session import get_sessionmaker
from app.models import Appointment
from app.sales.closing import CLAIMS_BOOKING, ClosingConfig, next_step, parse_day, parse_time, read_closing, say_when
from tests.test_sales_api import PREFIX, Shop, shop  # noqa: F401

CAR = {"name": f"{PREFIX} Breeze Hatchback", "category": "Cars", "description": "A 5-seat city hatchback.",
       "features": ["1.0 litre petrol engine", "Reverse camera"], "price": "3890000", "currency": "PKR"}

TZ = ZoneInfo("Asia/Karachi")
NOW = datetime(2026, 12, 23, 12, 0, tzinfo=TZ)  # a Wednesday
TODAY = NOW.date()
HOURS = ClosingConfig(hours="Mon-Sat 10:00-18:00", slots_per_hour=1)
UNKNOWN = ClosingConfig()


@dataclass
class Msg:
    role: str
    content: str
    meta: dict[str, Any] = field(default_factory=dict)


def ai(text: str, step: str | None = None) -> Msg:
    return Msg("assistant", text, {"sales": {"closing": {"step": step}}} if step else {})


def you(text: str) -> Msg:
    return Msg("user", text)


def step_for(messages: list[Msg], cfg: ClosingConfig = HOURS, taken: Any = lambda _: 0) -> Any:
    return next_step(read_closing(messages, TODAY), cfg, "Breeze 1.0 Hatchback", taken, NOW, visit="test drive", team="our showroom team")


# --- understanding days and times ------------------------------------------------------------


@pytest.mark.parametrize(("text", "expected"), [
    ("tomorrow", date(2026, 12, 24)), ("day after tomorrow please", date(2026, 12, 25)), ("today", TODAY),
    ("Saturday", date(2026, 12, 26)), ("on wednesday", date(2026, 12, 30)), ("28th December", date(2026, 12, 28)),
    ("January 3rd", date(2027, 1, 3)), ("on the 29th", date(2026, 12, 29)), ("I am busy", None),
])
def test_days(text: str, expected: date | None) -> None:
    assert parse_day(text, TODAY) == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("11 am", time(11)), ("at 3 pm", time(15)), ("3:30 p.m.", time(15, 30)), ("14:00", time(14)),
    ("around 4", time(16)), ("at 10 o'clock", time(10)), ("noon", time(12)), ("in the morning", "vague"),
    ("I have 2 kids", None), ("budget 30 lakh", None),
])
def test_times(text: str, expected: Any) -> None:
    assert parse_time(text) == expected


def test_times_are_said_back_plainly() -> None:
    assert say_when(date(2026, 12, 26), time(11), TODAY) == "Saturday, 26 December at 11 am"
    assert say_when(date(2026, 12, 24), time(15, 30), TODAY) == "tomorrow at 3:30 pm"


# --- the steps -------------------------------------------------------------------------------


def test_full_booking_flow_with_hours() -> None:
    m = [ai("It costs Rs 38 lakh 90 thousand. Would you like to book a test drive?"), you("Yes please")]
    assert step_for(m).step == "ask_day"
    m += [ai("Great. Which day would suit you for the test drive?", "ask_day"), you("Saturday")]
    s = step_for(m)
    assert s.step == "ask_time" and "Saturday, 26 December" in s.reply
    m += [ai(s.reply, "ask_time"), you("11 am")]
    s = step_for(m)
    assert s.step == "confirm" and s.book is None
    assert s.reply == "So that's a test drive of the Breeze 1.0 Hatchback Saturday, 26 December at 11 am. Shall I book it?"
    m += [ai(s.reply, "confirm"), you("Yes")]
    s = step_for(m)
    assert s.step == "booked" and "is booked for Saturday, 26 December at 11 am" in s.reply
    assert s.book == {"kind": "visit", "label": "test drive", "status": "booked", "starts_at": datetime(2026, 12, 26, 11, tzinfo=TZ), "when_text": "Saturday, 26 December at 11 am"}


def test_without_hours_nothing_is_promised() -> None:
    m = [ai("Would you like to book a test drive?"), you("Sure, tomorrow at 4 pm")]
    s = step_for(m, UNKNOWN)
    assert s.step == "confirm" and "pass this request to our showroom team" in s.reply
    m += [ai(s.reply, "confirm"), you("yes")]
    s = step_for(m, UNKNOWN)
    assert s.step == "requested" and "booked" not in s.reply and "call you to confirm" in s.reply
    assert s.book["status"] == "requested"


def test_closed_hours_past_times_and_full_slots_are_refused() -> None:
    base = [ai("Would you like to book a test drive?"), you("yes")]
    assert "our showroom team is available Mon-Sat 10:00-18:00" in step_for([*base, you("Sunday at 11 am")]).reply
    assert "available Mon-Sat" in step_for([*base, you("Saturday at 8 pm")]).reply
    assert "already passed" in step_for([*base, you("today at 9 am")]).reply
    full = step_for([*base, you("Saturday at 11 am")], taken=lambda start: 1 if start.hour == 11 else 0)
    assert full.step == "ask_time" and "fully booked" in full.reply and "Saturday, 26 December at 12 pm" in full.reply


def test_vague_time_asks_for_an_exact_time() -> None:
    s = step_for([ai("Would you like to book a test drive?"), you("Yes, Friday morning")])
    assert s.step == "ask_time" and s.reply.startswith("Which exact time on Friday")


def test_customer_can_change_the_details_before_confirming() -> None:
    m = [ai("Would you like to book a test drive?"), you("Yes, Saturday at 11 am")]
    m += [ai("So that's ... Shall I book it?", "confirm"), you("No, make it Monday at 2 pm")]
    s = step_for(m)
    assert s.step == "confirm" and "Monday, 28 December at 2 pm" in s.reply
    m += [ai(s.reply, "confirm"), you("No")]
    assert step_for(m).step == "ask_day"  # a plain no: start again, nothing booked


def test_declining_the_test_drive_stops_the_flow() -> None:
    assert step_for([ai("Would you like to book a test drive?"), you("No thanks")]) is None
    assert step_for([you("I don't want a test drive")]) is None
    assert step_for([you("What is the price?")]) is None


def test_asking_for_a_test_drive_directly() -> None:
    assert step_for([you("Can I book a test drive for tomorrow?")]).step == "ask_time"


def test_callback_request_is_saved_honestly() -> None:
    s = step_for([you("I'm busy, call me back tomorrow at 5 pm")])
    assert s.step == "callback_saved" and "passed your request for a call back tomorrow at 5 pm" in s.reply
    assert s.book["kind"] == "callback" and s.book["starts_at"] == datetime(2026, 12, 24, 17, tzinfo=TZ)
    assert step_for([you("Can you call me back later?")]).step == "callback_when"
    assert step_for([you("Don't call me again")]) is None


def test_already_booked_means_no_second_booking() -> None:
    c = read_closing([you("I want a test drive Saturday at 11 am")], TODAY)
    c.booked = {"status": "booked", "when": "Saturday", "product": "Breeze"}
    assert next_step(c, HOURS, "Breeze", lambda _: 0, NOW, visit="test drive") is None


@pytest.mark.parametrize(("sentence", "claims"), [
    ("Your test drive is booked for Saturday.", True), ("I've scheduled a call back for you.", True),
    ("It's all set up for tomorrow.", True), ("Would you like to book a test drive?", False),
    ("The Breeze has a reverse camera.", False),
])
def test_invented_bookings_are_recognised(sentence: str, claims: bool) -> None:
    assert bool(CLAIMS_BOOKING.search(sentence)) is claims


# --- end to end with PostgreSQL --------------------------------------------------------------


def _say(shop: Shop, text: str, reply: str = "Okay.", **changes: Any) -> str:  # noqa: F811
    shop.llm = shop.install([reply], **changes)
    body: dict[str, Any] = {"message": text, "mode": "phone"} | ({"conversation_id": shop.cid} if shop.cid else {})
    r = shop.client.post("/api/v1/ai/chat", json=body)
    assert r.status_code == 200, r.text
    shop.cid = r.json()["conversation_id"]
    return r.json()["reply"]["content"]  # type: ignore[no-any-return]


def _appointments(cid: str) -> list[Appointment]:
    with get_sessionmaker()() as db:
        return list(db.scalars(select(Appointment).where(Appointment.conversation_id == cid)).all())


@pytest.mark.db
def test_a_test_drive_is_booked_only_after_it_was_saved(shop: Shop) -> None:  # noqa: F811
    open_all_week = {"sales_visit_hours": "Mon-Sun 09:00-20:00"}
    shop.product(CAR)
    _say(shop, f"Tell me about the {PREFIX} Breeze Hatchback", "It is a 5-seat city car. Would you like to book a test drive?", **open_all_week)
    assert _say(shop, "Yes", **open_all_week).startswith("Great. Which day")
    assert shop.llm is not None and shop.llm.requests == []  # fixed reply, the model was not asked
    assert _say(shop, "Tomorrow", **open_all_week).startswith("What time on tomorrow")
    summary = _say(shop, "at 11 am", **open_all_week)
    assert "tomorrow at 11 am. Shall I book it?" in summary and _appointments(shop.cid or "") == []
    done = _say(shop, "Yes", **open_all_week)
    assert "is booked for tomorrow at 11 am" in done
    (appt,) = _appointments(shop.cid or "")
    assert appt.kind == "visit" and appt.status == "booked" and appt.when_text == "tomorrow at 11 am"
    # Later, the model may not book again, and its own booking claims are only allowed now.
    _say(shop, "Thanks", "Your test drive is booked. Anything else?", **open_all_week)
    assert "already booked for tomorrow at 11 am" in shop.prompt


@pytest.mark.db
def test_the_model_cannot_claim_a_booking_that_does_not_exist(shop: Shop) -> None:  # noqa: F811
    reply = _say(shop, "I like the car", "Great choice. Your test drive is booked for Saturday. Anything else?")
    assert "booked" not in reply and _appointments(shop.cid or "") == []
