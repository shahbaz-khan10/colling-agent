"""What a finished phone call changes in the CRM: through the real call service with a
fake telephone system, real Phase 7 rules and a real database."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import delete, select, update

from app.core.config import get_settings
from app.crm.sync import CrmSync, enter_call
from app.database.session import get_sessionmaker
from app.models import Activity, Call, DoNotCall, HandoffStatus
from app.telephony.providers.base import CallEnded, Outcome
from tests.test_crm import Office, office, soon  # noqa: F401
from tests.test_telephony_calls import NUMBER, Install, Phones, phones  # noqa: F401

pytestmark = pytest.mark.db

Talk = Callable[..., dict[str, Any]]


@pytest.fixture
def talk(phones: Install, office: Office) -> Iterator[Talk]:  # noqa: F811
    """A finished outbound call in which the customer said this one sentence."""

    def run(said: str = "I need headphones for travel, my budget is $200", **settings: Any) -> dict[str, Any]:
        p: Phones = phones(said=said, crm_organization=office.slug, **{"sales_analyze_after_call": False, **settings})
        call_id, media = p.answered()
        p.says(media)
        if "stop calling" in said:
            p.until(call_id, result="opted_out")
        else:
            p.spoken(media, 3)
            p.emit(CallEnded(uuid.UUID(call_id), Outcome.COMPLETED))
        return entered(p, call_id)

    def entered(p: Phones, call_id: str) -> dict[str, Any]:
        def check() -> Any:
            found = [c for c in office.admin.get("/calls")["items"] if c["id"] == call_id]
            return found and found[0]["summary"] is not None and found[0]

        return p.wait(check, "the call in the CRM")  # type: ignore[no-any-return]

    with get_sessionmaker()() as db:
        db.execute(delete(DoNotCall).where(DoNotCall.phone_number == NUMBER))
        db.commit()
    yield run


def test_a_call_creates_customer_lead_and_timeline(talk: Talk, office: Office) -> None:  # noqa: F811
    call = talk()
    assert call["customer"]["phone_number"] == NUMBER and call["direction"] == "outbound" and call["status"] == "completed"
    assert call["ended_at"] and call["duration_s"] is not None and call["handoff_status"] == "none"
    assert "Budget: up to 200" in call["summary"]
    customer = office.admin.get(f"/customers/{call['customer']['id']}")
    assert customer["source"] == "Outgoing call" and customer["last_interaction_at"] and customer["full_name"] is None
    lead = office.admin.get(f"/leads/{call['lead_id']}")
    assert lead["customer"]["id"] == customer["id"] and float(lead["budget_amount"]) == 200
    assert any("headphones for travel" in r["text"] and r["source"] == "call" for r in lead["requirements"])
    assert lead["score"] > 0 and lead["score_factors"] and lead["status"] != "new"
    kinds = {a["kind"] for a in office.admin.get(f"/customers/{customer['id']}/timeline")["items"]}
    assert {"customer_created", "call", "lead_created", "lead_status"} <= kinds
    said = office.admin.get(f"/calls/{call['id']}")["transcript"]
    assert any(t["role"] == "customer" and "headphones" in t["text"] for t in said)
    assert office.stranger.get("/customers")["total"] == office.stranger.get("/calls")["total"] == 0


def test_a_call_finds_the_customer_and_keeps_what_people_entered(talk: Talk, office: Office) -> None:  # noqa: F811
    c = office.customer(phone_number="0300 1234599", email="sara@example.com", notes="VIP")
    lead = office.lead(c, budget_amount="999", budget_currency="EUR", timeline="in June", requirements=["Blue"])
    call = talk("My name is Robert. I need headphones for travel, my budget is $200")
    assert call["customer"]["id"] == c["id"] and call["lead_id"] == lead["id"]
    after = office.admin.get(f"/customers/{c['id']}")
    assert (after["full_name"], after["email"], after["notes"]) == ("Sara Khan", "sara@example.com", "VIP")
    changed = office.admin.get(f"/leads/{lead['id']}")
    assert float(changed["budget_amount"]) == 999 and changed["budget_currency"] == "EUR" and changed["timeline"] == "in June"
    texts = [r["text"] for r in changed["requirements"]]
    assert "Blue" in texts and len(texts) > 1  # added, not replaced
    assert office.admin.get("/customers")["total"] == 1


def test_a_second_call_adds_and_forgets_nothing(talk: Talk, office: Office) -> None:  # noqa: F811
    first = talk()
    before = office.admin.get(f"/leads/{first['lead_id']}")
    second = talk("Hello, how are you?")
    assert second["customer"]["id"] == first["customer"]["id"] and second["lead_id"] == first["lead_id"]
    after = office.admin.get(f"/leads/{first['lead_id']}")
    for key in ("budget_amount", "budget_currency", "requirements", "status", "timeline"):
        assert after[key] == before[key], key
    assert office.admin.get("/calls", customer_id=first["customer"]["id"])["total"] == 2


def test_an_unknown_name_is_filled_in(talk: Talk, office: Office) -> None:  # noqa: F811
    call = talk("Hi, my name is Robert and I need headphones")
    assert call["customer"]["full_name"] == "Robert"


def test_entering_a_call_twice_changes_nothing(talk: Talk, office: Office) -> None:  # noqa: F811
    call = talk()
    path = f"/customers/{call['customer']['id']}/timeline"
    before = office.admin.get(path)
    settings = get_settings().model_copy(update={"crm_organization": office.slug})
    with get_sessionmaker()() as db:
        assert enter_call(db, uuid.UUID(call["id"]), settings) is False
        # Even if the mark were lost, the unique index prevents a second entry.
    assert office.admin.get(path) == before


def test_a_declined_lead_is_lost_and_not_reopened_by_small_talk(talk: Talk, office: Office) -> None:  # noqa: F811
    call = talk("I'm not interested, thank you")
    lead = office.admin.get(f"/leads/{call['lead_id']}")
    assert lead["status"] == "lost" and lead["buying_intent"] == "declined"
    reason = office.admin.get(f"/customers/{call['customer']['id']}/timeline", kind="lead_status")["items"][0]["text"]
    assert "not interested" in reason  # the customer's own words


def test_a_persons_status_is_not_pushed_back(talk: Talk, office: Office) -> None:  # noqa: F811
    c = office.customer(phone_number=NUMBER)
    lead = office.lead(c)
    office.admin.put(f"/leads/{lead['id']}", {"status": "qualified"})
    talk("I'm not interested, thank you")
    assert office.admin.get(f"/leads/{lead['id']}")["status"] == "qualified"
    assert any("stays" in a["text"] for a in office.admin.get(f"/customers/{c['id']}/timeline")["items"])


def test_asking_for_a_person_plans_one_follow_up(talk: Talk, office: Office) -> None:  # noqa: F811
    c = office.customer(phone_number=NUMBER, assigned_to=str(office.rep.id))
    call = talk("I want to talk to a human agent please")
    talk("I want to talk to a human agent please")
    tasks = office.rep.get("/followups", customer_id=c["id"])["items"]
    assert len(tasks) == 1 and tasks[0]["automatic"] and tasks[0]["assigned_to"] == str(office.rep.id)
    lead = office.rep.get(f"/leads/{call['lead_id']}")
    assert lead["wants_person"] and lead["status"] == "follow_up"
    office.rep.put(f"/followups/{tasks[0]['id']}", {"status": "completed"})
    assert office.rep.get(f"/leads/{call['lead_id']}")["wants_person"] is False


def test_opt_out_closes_the_lead_and_cancels_planned_calls(talk: Talk, office: Office) -> None:  # noqa: F811
    c = office.customer(phone_number=NUMBER)
    task = office.admin.post("/followups", {"customer_id": c["id"], "due_at": soon()})
    call = talk("Please stop calling me")
    assert office.admin.get(f"/customers/{c['id']}")["do_not_call"] is True
    assert office.admin.get(f"/leads/{call['lead_id']}")["status"] == "lost"
    assert office.admin.get("/followups", customer_id=c["id"])["items"][0]["status"] == "cancelled"
    assert task["status"] == "pending"


def test_the_models_summary_replaces_the_plain_one(phones: Install, talk: Talk, office: Office) -> None:  # noqa: F811
    answer = json.dumps({"summary": "Wants headphones.", "needs": [], "pain_points": [], "preferences": [], "concerns": []})
    call = talk(reply=answer, sales_analyze_after_call=True)
    for _ in range(200):
        if (text := office.admin.get(f"/calls/{call['id']}")["summary"]) == "Wants headphones.":
            break
        time.sleep(0.05)
    assert text == "Wants headphones."
    entry = office.admin.get(f"/customers/{call['customer']['id']}/timeline", kind="call")["items"][0]
    assert entry["data"]["summary"] == "Wants headphones."


def test_unanswered_call_changes_no_lead(phones: Install, office: Office) -> None:  # noqa: F811
    c = office.customer(phone_number=NUMBER)
    lead = office.lead(c)
    p = phones(crm_organization=office.slug)
    call_id = p.dialed(lead_id=lead["id"])
    p.emit(CallEnded(uuid.UUID(call_id), Outcome.NO_ANSWER))
    p.wait(lambda: office.admin.get("/calls")["total"] == 1)
    assert office.admin.get(f"/leads/{lead['id']}")["status"] == "new"
    assert office.admin.get(f"/customers/{c['id']}")["last_interaction_at"] is None
    assert "not connected" in office.admin.get(f"/customers/{c['id']}/timeline", kind="call")["items"][0]["text"]


def test_hidden_numbers_are_not_mixed(phones: Install, office: Office) -> None:  # noqa: F811
    p = phones(crm_organization=office.slug)
    for _ in range(2):
        call_id = p.ring("anonymous")
        p.until(call_id, status="in_progress")
        p.emit(CallEnded(uuid.UUID(call_id), Outcome.COMPLETED))
    p.wait(lambda: office.admin.get("/calls")["total"] == 2)
    assert office.admin.get("/customers")["total"] == 0
    assert office.rep.get("/calls")["total"] == 0  # only admins see calls without a customer


def test_missed_calls_are_entered_later(phones: Install, office: Office) -> None:  # noqa: F811
    p = phones(crm_organization="no-such-company")
    call_id = p.dialed()
    p.emit(CallEnded(uuid.UUID(call_id), Outcome.BUSY))
    p.until(call_id, status="busy")
    assert office.admin.get("/calls")["total"] == 0
    with get_sessionmaker()() as db:
        ended = db.scalar(select(Call.ended_at).where(Call.id == uuid.UUID(call_id)))
        assert ended is not None
        db.execute(update(Call).where(Call.id == uuid.UUID(call_id)).values(ended_at=ended - timedelta(minutes=2)))
        db.commit()
    settings = get_settings().model_copy(update={"crm_organization": office.slug})
    sync = CrmSync(settings, lambda: get_sessionmaker()())
    assert p.run(sync.catch_up) >= 1
    assert [c["id"] for c in office.admin.get("/calls")["items"]] == [call_id]
    assert office.admin.get("/calls", direction="inbound")["total"] == 0 and office.admin.get("/calls", status="busy")["total"] == 1


def test_a_completed_hand_over_is_an_interaction(talk: Talk, office: Office) -> None:  # noqa: F811
    call = talk("I want to talk to a human agent please")
    settings = get_settings().model_copy(update={"crm_organization": office.slug})
    with get_sessionmaker()() as db:  # the same call, as if the colleague had answered
        db.execute(delete(Activity).where(Activity.call_id == uuid.UUID(call["id"])))
        db.execute(
            update(Call).where(Call.id == uuid.UUID(call["id"])).values(crm_synced_at=None, handoff_status=HandoffStatus.COMPLETED)
        )
        db.commit()
        assert enter_call(db, uuid.UUID(call["id"]), settings)
    assert office.admin.get(f"/leads/{call['lead_id']}")["wants_person"] is False
    kinds = [a["kind"] for a in office.admin.get(f"/customers/{call['customer']['id']}/timeline")["items"]]
    assert "interaction" in kinds


def test_a_callback_asked_for_on_a_call_becomes_one_follow_up(talk: Talk, office: Office) -> None:  # noqa: F811
    c = office.customer(phone_number=NUMBER, assigned_to=str(office.rep.id))
    call = talk("I'm busy right now, please call me back tomorrow at 5 pm")
    tasks = office.rep.get("/followups", customer_id=c["id"])["items"]
    assert len(tasks) == 1 and tasks[0]["kind"] == "call" and tasks[0]["automatic"]
    assert "call back tomorrow at 5 pm" in tasks[0]["notes"]
    assert tasks[0]["due_at"].endswith(("12:00:00Z", "12:00:00+00:00"))  # 17:00 in Karachi
    with get_sessionmaker()() as db:  # entering the call again adds nothing
        assert enter_call(db, uuid.UUID(call["id"]), get_settings()) is False
    assert len(office.rep.get("/followups", customer_id=c["id"])["items"]) == 1
