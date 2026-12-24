"""The call workspace: a signed-in salesperson lets the AI call a lead and ends the call."""

from __future__ import annotations

from tests.test_crm import Office, office  # noqa: F401  (fixture)
from tests.test_telephony_calls import NUMBER, Install, phones  # noqa: F401  (fixture)


def test_a_salesperson_calls_a_lead_follows_it_and_hangs_up(office: Office, phones: Install) -> None:  # noqa: F811
    p = phones()
    customer = office.customer(phone_number=NUMBER)
    lead = office.lead(customer)
    office.admin.put(f"/leads/{lead['id']}", {"assigned_to": str(office.rep.id)})

    body = {"lead_id": lead["id"], "consent_source": "asked for a call on the website", "purpose": "Your enquiry"}
    call = office.rep.post("/calls", body, 202)
    assert call["phone_number"] == NUMBER and call["lead_id"] == lead["id"] and call["direction"] == "outbound"
    stored = p.until(call["id"], status="dialing")
    assert stored["authorized_by"].startswith("Rep <rep-") and stored["consent"]["source"] == body["consent_source"]
    assert p.provider.dialed[-1][0] == NUMBER

    # The call shows up for them with its transcript, and they can end it.
    assert office.rep.get(f"/calls/{call['id']}")["transcript"] == []
    office.rep.ask("POST", f"/calls/{call['id']}/hangup", 202)
    p.until(call["id"], status="completed", result="ended_by_us")


def test_only_leads_they_may_see_and_only_with_consent(office: Office, phones: Install) -> None:  # noqa: F811
    phones()
    customer = office.customer(phone_number=NUMBER)
    office.admin.put(f"/customers/{customer['id']}", {"assigned_to": str(office.admin.id)})  # hidden from other reps
    lead = office.lead(customer)
    body = {"lead_id": lead["id"], "consent_source": "website"}
    office.stranger.post("/calls", body, 404)
    office.rep2.post("/calls", body, 404)
    office.admin.post("/calls", {"lead_id": lead["id"]}, 422)
    no_phone = office.lead(office.customer(email="nophone@example.com"))
    assert office.admin.post("/calls", {**body, "lead_id": no_phone["id"]}, 422)["error"]["code"] == "no_phone_number"


def test_the_playbook_answers_are_shown(office: Office) -> None:  # noqa: F811
    view = office.rep.get("/playbook")
    assert {o["objection"] for o in view["objections"]} >= {"too_expensive", "needs_time", "not_interested"}
    assert all(o["reply"] for o in view["objections"]) and view["next_step"]
