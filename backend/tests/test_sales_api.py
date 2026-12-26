"""Sales intelligence in real conversations: scripted model, real PostgreSQL.

Covers the nine situations of the Phase 7 brief. What the real model makes of them
is in test_sales_integration.py."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import delete

from app.ai.prompts import VERIFICATION_RESPONSE
from app.ai.runtime import build_runtime
from app.core.config import get_settings
from app.database.session import get_sessionmaker
from app.knowledge.runtime import build_knowledge_runtime
from app.main import app
from app.models import Conversation
from app.sales.service import HUMAN_REPLY
from app.telephony.providers.base import CallEnded, Outcome, TransferAnswered
from app.telephony.runtime import TelephonyRuntime
from app.telephony.store import CallStore
from tests.fakes import FAKE_MODEL, FakeProvider
from tests.knowledge_fakes import HashEmbedder
from tests.test_knowledge_api import PREFIX, cleanup
from tests.test_telephony_calls import HEADERS, KEY, NUMBER, Install, phones  # noqa: F401

pytestmark = pytest.mark.db

SPORT = {
    "name": f"{PREFIX} AeroRun Earbuds", "category": "Audio", "description": "Wireless earbuds made for running.",
    "price": "79.99", "stock_status": "in_stock",
}
BASIC = {
    "name": f"{PREFIX} Budgie Earbuds", "category": "Audio", "description": "Simple wired earbuds for running and music.",
    "price": "29", "stock_status": "in_stock",
}
STUDIO = {
    "name": f"{PREFIX} StudioMax Headphones", "category": "Audio",
    "description": "Headphones with noise cancelling for travel.", "price": "199", "stock_status": "out_of_stock",
}
TRAVEL = {
    "name": f"{PREFIX} Quietfly Headphones", "category": "Audio",
    "description": "Headphones with noise cancelling for travel.", "price": "149", "stock_status": "in_stock",
}


@dataclass
class Shop:
    client: TestClient
    install: Callable[..., FakeProvider]
    llm: FakeProvider | None = None
    cid: str | None = None

    def product(self, *bodies: dict[str, Any]) -> list[str]:
        out = []
        for body in bodies:
            r = self.client.post("/api/v1/products", json=body)
            assert r.status_code == 201, r.text
            out.append(r.json()["id"])
        return out

    def say(self, text: str, reply: str = "Okay.") -> str:
        self.llm = self.install([reply])
        body: dict[str, Any] = {"message": text, "mode": "phone"} | ({"conversation_id": self.cid} if self.cid else {})
        r = self.client.post("/api/v1/ai/chat", json=body)
        assert r.status_code == 200, r.text
        self.cid = r.json()["conversation_id"]
        return r.json()["reply"]["content"]  # type: ignore[no-any-return]

    @property
    def prompt(self) -> str:
        assert self.llm is not None
        # The fixed rules and this turn's knowledge (sent after the history) together.
        return "\n\n".join(m.content for m in self.llm.requests[-1] if m.role == "system")

    def get(self, path: str, status: int = 200) -> dict[str, Any]:
        r = self.client.get(f"/api/v1/sales{path}", headers=HEADERS)
        assert r.status_code == status, r.text
        return r.json()  # type: ignore[no-any-return]

    def assessment(self) -> dict[str, Any]:
        return self.get(f"/conversations/{self.cid}")

    def lead(self) -> dict[str, Any]:
        return self.get(f"/leads/{self.assessment()['lead_id']}")


@pytest.fixture
def shop() -> Iterator[Shop]:
    started = datetime.now(UTC)
    with TestClient(app) as client:
        saved = {n: getattr(app.state, n) for n in ("ai", "knowledge", "telephony")}
        settings = get_settings().model_copy(
            update={"ollama_model": FAKE_MODEL, "knowledge_min_score": 0.2, "telephony_api_key": SecretStr(KEY)}
        )
        app.state.telephony = TelephonyRuntime(settings, CallStore(lambda: get_sessionmaker()()))
        app.state.knowledge = knowledge = build_knowledge_runtime(settings, embedder=HashEmbedder())

        def install(replies: list[str] | None = None, **changes: Any) -> FakeProvider:
            provider = FakeProvider(replies)
            app.state.ai = build_runtime(
                settings.model_copy(update=changes), provider=provider, knowledge=knowledge.retriever
            )
            return provider

        install()
        try:
            yield Shop(client, install)
        finally:
            for name, value in saved.items():
                setattr(app.state, name, value)
            with get_sessionmaker()() as session:
                session.execute(delete(Conversation).where(Conversation.created_at >= started))
                session.commit()
            cleanup(started)


# --- the situations of the brief -----------------------------------------------------------------


def test_customer_with_a_low_budget(shop: Shop) -> None:
    sport, basic = shop.product(SPORT, BASIC)
    shop.say(f"How much is the {PREFIX} AeroRun for running?", "It's $79.99.")
    reply = shop.say("That's too expensive, my budget is $40", f"The {PREFIX} Budgie is $29, which fits your $40 budget.")
    assert f"PRODUCT: {PREFIX} Budgie Earbuds" in shop.prompt and "- Price: $29" in shop.prompt
    assert f"above the customer's budget. Say so, and suggest this alternative if it fits their needs: {PREFIX} Budgie" in shop.prompt
    assert "Their budget: up to $40" in shop.prompt and "Do not ask again about" in shop.prompt
    assert reply == f"The {PREFIX} Budgie is $29, which fits your $40 budget."
    a = shop.assessment()
    assert a["objections"][0]["type"] == "too_expensive" and a["profile"]["budget"]["amount"] == "40"
    assert [p["product_id"] for p in a["profile"]["products_discussed"]] == [sport, basic]


def test_no_product_within_the_budget_is_said_honestly(shop: Shop) -> None:
    shop.product(SPORT)
    shop.say("I need earbuds for running, my budget is $20")
    note = shop.prompt[shop.prompt.index("NOTES:") :]
    assert "above the customer's budget, and the catalogue has no suitable cheaper alternative" in note or (
        "No matching product is within the customer's budget of $20" in note
    ), note
    assert "do not push" in note


def test_customer_comparing_two_products(shop: Shop) -> None:
    shop.product(SPORT, TRAVEL)
    shop.say(f"Tell me about the {PREFIX} AeroRun", "It is made for running.")
    shop.say(f"And the {PREFIX} Quietfly?", "It has noise cancelling.")
    shop.say("What is the difference between them?", "One is $79.99 and the other is $149.")
    assert f"The customer is comparing {PREFIX} AeroRun Earbuds and {PREFIX} Quietfly Headphones" in shop.prompt
    assert "- Price: $79.99" in shop.prompt and "- Price: $149" in shop.prompt


def test_customer_asking_for_a_discount(shop: Shop) -> None:
    shop.product(SPORT)
    shop.say(f"How much is the {PREFIX} AeroRun?", "It's $79.99.")
    reply = shop.say("Can you give me a discount?", "Sure, I can give you a discount of 20% off.")
    assert "wants discount" in shop.prompt and "Otherwise say plainly that there is no discount" in shop.prompt
    assert reply == VERIFICATION_RESPONSE
    assert shop.assessment()["objections"][0]["type"] == "wants_discount"


def test_customer_rejecting_an_offer(shop: Shop) -> None:
    shop.product(SPORT)
    shop.say(f"What does the {PREFIX} AeroRun cost?", "It's $79.99.")
    reply = shop.say(
        "No, I'm not interested", "That's fine, thank you. Would you like to hear about our headphones? This is your last chance!"
    )
    assert reply == "That's fine, thank you."  # no second attempt, no pressure
    assert "stop selling" in shop.prompt
    lead = shop.lead()
    assert lead["status"] == "declined" and lead["score"] <= 5 and lead["declined_at"]


def test_customer_showing_purchase_interest(shop: Shop) -> None:
    (sport,) = shop.product(SPORT)
    shop.say(f"I need earbuds for running, my budget is $100. How is the {PREFIX} AeroRun?", "It's $79.99 and made for running.")
    reply = shop.say("Great, I'll take it. I need it this week", "Your order has been placed!")
    assert reply == VERIFICATION_RESPONSE  # no order system, so no order
    assert f"The product is {PREFIX} AeroRun Earbuds." in shop.prompt and "Never say that an order was placed" in shop.prompt
    a = shop.assessment()
    assert a["stage"] == "next_step" and a["purchase_intent"] and a["profile"]["selected_product"] == sport
    assert a["score"] == 100 and a["band"] == "qualified" and "not a prediction" in a["score_note"]
    quotes = [e["quote"] for f in a["factors"] for e in f["evidence"]]
    assert "Great, I'll take it. I need it this week" in quotes
    lead = shop.lead()
    assert lead["status"] == "qualified"  # not "converted": nobody confirmed a purchase
    # The AI says the team completes the purchase, so a call back is planned.
    assert lead["follow_up_required"] and "wants to buy" in lead["follow_up_reason"]


def test_customer_asking_for_a_human(shop: Shop) -> None:
    shop.say("I need earbuds for running")
    reply = shop.say("Can I talk to a real person please?", "I can help you better myself!")
    assert reply == HUMAN_REPLY and shop.llm is not None and shop.llm.requests == []
    lead = shop.lead()
    assert lead["follow_up_required"] and "Can I talk to a real person please?" in lead["follow_up_reason"]
    assert lead["assessments"][0]["message_count"] == 4  # everything said before is still there
    # Later questions are answered, but nothing is sold any more.
    shop.say("What time is it there?")
    assert "Stop selling" in shop.prompt and shop.lead()["follow_up_required"]
    # A person took care of it; saying more does not reopen it.
    r = shop.client.patch(f"/api/v1/sales/leads/{lead['id']}", json={"follow_up_done": True, "name": "Sana"}, headers=HEADERS)
    assert r.status_code == 200 and r.json()["follow_up_required"] is False and r.json()["name"] == "Sana"
    shop.say("Thanks")
    assert shop.lead()["follow_up_required"] is False


def test_human_request_in_a_streamed_chat(shop: Shop) -> None:
    r = shop.client.post("/api/v1/ai/chat", json={"message": "I want to speak to a human", "stream": True})
    assert r.status_code == 200 and json.dumps(HUMAN_REPLY)[1:-1] in r.text and "event: done" in r.text


def test_customer_changing_requirements(shop: Shop) -> None:
    shop.product(SPORT, TRAVEL)
    shop.say("I need earbuds for running", f"The {PREFIX} AeroRun is made for running.")
    shop.say("Actually, I need headphones for travel instead")
    assert "changed what they want" in shop.prompt and f"PRODUCT: {PREFIX} Quietfly" in shop.prompt
    assert 'They need (their words): "Actually, I need headphones for travel instead"' in shop.prompt
    assert [n["replaced"] for n in shop.assessment()["profile"]["needs"]] == [True, False]


def test_unknown_product_information(shop: Shop) -> None:
    shop.product(SPORT)
    reply = shop.say(f"What warranty does the {PREFIX} AeroRun have?", "It has a 2 year warranty.")
    assert reply == VERIFICATION_RESPONSE


def test_missing_and_outdated_prices(shop: Shop) -> None:
    old = (datetime.now(UTC) - timedelta(days=400)).isoformat()
    shop.product({**SPORT, "price": None}, {**BASIC, "price_updated_at": old})
    reply = shop.say("I need earbuds for running, my budget is $50", f"The {PREFIX} Budgie is $29.")
    assert "$29" not in shop.prompt and "price must be confirmed" in shop.prompt
    assert "within their budget" not in shop.prompt
    assert reply == VERIFICATION_RESPONSE


def test_unavailable_product_gets_an_alternative(shop: Shop) -> None:
    shop.product(STUDIO, TRAVEL)
    shop.say(f"I want the {PREFIX} StudioMax for travel")
    assert f"StudioMax Headphones is not available. Say so, and suggest this alternative if it fits their needs: {PREFIX} Quietfly" in shop.prompt


def test_answered_question_is_not_asked_again(shop: Shop) -> None:
    reply = shop.say("I need earbuds for running, my budget is $50", "Nice. What is your budget?")
    assert reply == "Nice."


# --- leads, outcomes, analytics ---------------------------------------------------------------------


def test_small_talk_is_not_a_lead_and_cleanup_removes_it(shop: Shop) -> None:
    shop.say("Hello")
    shop.get(f"/conversations/{shop.cid}", 404)
    shop.say("I need earbuds for running")
    lead_id = shop.assessment()["lead_id"]
    shop.client.post(f"/api/v1/ai/conversations/{shop.cid}/reset")
    shop.get(f"/leads/{lead_id}", 404)


def test_a_purchase_counts_only_when_it_was_confirmed(shop: Shop) -> None:
    since = datetime.now(UTC).isoformat()
    shop.say("I want to buy earbuds. Is there a discount?")
    figures = shop.client.get("/api/v1/sales/analytics", params={"since": since}, headers=HEADERS).json()
    assert figures["purchase_intents"] == 1 and figures["purchases"] == 0 and figures["objections"] == {"wants_discount": 1}
    url = f"/api/v1/sales/leads/{shop.assessment()['lead_id']}/outcomes"
    body = {"type": "purchase", "amount": "79.99", "currency": "USD", "reported_by": "Test Manager"}
    assert shop.client.post(url, json=body, headers=HEADERS).status_code == 422  # no order number
    body["reference"] = f"T-{uuid.uuid4()}"
    assert shop.client.post(url, json=body, headers=HEADERS).status_code == 201
    r = shop.client.post(url, json=body, headers=HEADERS)
    assert r.status_code == 409 and r.json()["error"]["code"] == "outcome_exists"
    assert shop.lead()["status"] == "converted"
    figures = shop.client.get("/api/v1/sales/analytics", params={"since": since}, headers=HEADERS).json()
    assert figures["purchases"] == 1 and figures["revenue"] == {"USD": 79.99}


def test_insights_are_stored_with_checked_quotes(shop: Shop) -> None:
    shop.say("I need earbuds for running")
    answer = {"summary": "Wants running earbuds.", "needs": [{"point": "Running", "quote": "earbuds for running"},
              {"point": "Invented", "quote": "I love swimming"}], "pain_points": [], "preferences": [], "concerns": []}
    shop.install([json.dumps(answer)])
    r = shop.client.post(f"/api/v1/sales/conversations/{shop.cid}/analyze", headers=HEADERS)
    assert r.status_code == 200, r.text
    assert [n["point"] for n in r.json()["insights"]["needs"]] == ["Running"]
    shop.install(["not json"])
    assert shop.client.post(f"/api/v1/sales/conversations/{shop.cid}/analyze", headers=HEADERS).status_code == 502


def test_key_is_required_and_the_module_can_be_off(shop: Shop) -> None:
    for method, path in (("get", "/leads"), ("get", "/analytics"), ("get", f"/leads/{uuid.uuid4()}"), ("get", "/playbook")):
        assert shop.client.request(method, f"/api/v1/sales{path}").status_code == 401
    shop.install(["Hello."], sales_enabled=False)
    assert shop.get("/leads", 503)["error"]["code"] == "sales_disabled"
    r = shop.client.post("/api/v1/ai/chat", json={"message": "I want to speak to a human"})
    assert r.status_code == 200 and r.json()["reply"]["content"] == "Hello."


def test_an_error_in_sales_never_breaks_the_conversation(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("no")

    llm = shop.install(["Still here."])
    for name in ("plan", "sync"):
        monkeypatch.setattr(app.state.ai.conversations.sales, name, broken)
    r = shop.client.post("/api/v1/ai/chat", json={"message": "I need earbuds"})
    assert r.status_code == 200 and r.json()["reply"]["content"] == "Still here." and len(llm.requests) == 1


# --- phone calls -----------------------------------------------------------------------------------------


def _leads(p: Any) -> list[dict[str, Any]]:
    r = p.client.get("/api/v1/sales/leads", params={"phone_number": NUMBER}, headers=HEADERS)
    return r.json()["items"]  # type: ignore[no-any-return]


def test_two_calls_from_one_number_are_one_lead(phones: Install) -> None:  # noqa: F811
    p = phones(said="I need headphones for travel")
    ids = []
    for n in range(2):
        call_id = p.ring()
        media = p.media(call_id)
        p.spoken(media, 2)
        p.listening(call_id)
        p.says(media)
        p.spoken(media, 3)
        p.emit(CallEnded(uuid.UUID(call_id), Outcome.COMPLETED))
        ids.append(p.until(call_id, status="completed")["lead_id"])
        assert len(_leads(p)) == 1, n
    assert ids == [_leads(p)[0]["id"]] * 2
    detail = p.client.get(f"/api/v1/sales/leads/{ids[0]}", headers=HEADERS).json()
    assert len(detail["assessments"]) == 2 and detail["phone_number"] == NUMBER


def test_hand_off_on_a_call_marks_the_lead(phones: Install) -> None:  # noqa: F811
    since = datetime.now(UTC).isoformat()
    p = phones(said="I want to talk to a person")
    call_id, media = p.answered()
    p.says(media)
    p.until(call_id, status="transferring")
    assert _leads(p)[0]["follow_up_required"] is True
    p.emit(TransferAnswered(uuid.UUID(call_id)))
    p.until(call_id, handoff_status="completed")
    figures = p.client.get("/api/v1/sales/analytics", params={"since": since}, headers=HEADERS).json()
    assert figures["handoffs_requested"] == figures["handoffs_successful"] == 1 and figures["total_calls"] == 1


def test_customer_who_declined_is_not_called_again(phones: Install) -> None:  # noqa: F811
    p = phones(said="No, I am not interested", reply="That's fine, thank you.")
    call_id, media = p.answered()
    p.says(media)
    p.spoken(media, 3)
    p.emit(CallEnded(uuid.UUID(call_id), Outcome.COMPLETED))
    p.until(call_id, status="completed")
    assert _leads(p)[0]["status"] == "declined"
    r = p.dial()
    assert r.status_code == 403 and "declined" in r.json()["error"]["message"]
    old = {"confirmed": True, "source": "web form", "obtained_at": (datetime.now(UTC) - timedelta(days=1)).isoformat()}
    assert p.dial(consent=old).status_code == 403
    assert p.dial(consent={**old, "obtained_at": datetime.now(UTC).isoformat()}).status_code == 202


def test_stop_calling_marks_the_lead(phones: Install) -> None:  # noqa: F811
    p = phones(said="Please stop calling me")
    call_id, media = p.answered()
    p.says(media)
    p.until(call_id, result="opted_out")
    assert _leads(p)[0]["status"] == "do_not_contact"


def test_a_finished_call_is_summarised(phones: Install) -> None:  # noqa: F811
    answer = json.dumps({"summary": "Wants headphones.", "needs": [], "pain_points": [], "preferences": [], "concerns": []})
    p = phones(said="I need headphones for travel", reply=answer, sales_analyze_after_call=True)
    call_id, media = p.answered()
    p.says(media)
    p.spoken(media, 3)
    p.emit(CallEnded(uuid.UUID(call_id), Outcome.COMPLETED))
    cid = p.until(call_id, status="completed")["conversation_id"]

    def summary() -> Any:
        return p.client.get(f"/api/v1/sales/conversations/{cid}", headers=HEADERS).json()["insights"]

    assert p.wait(summary)["summary"] == "Wants headphones."
