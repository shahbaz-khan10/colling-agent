"""Product knowledge inside the conversation (RAG) with a scripted model.

The model replies are scripted (FakeProvider); what is tested is what the
model is given (the system prompt) and what the guardrails let through.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.ai.prompts import VERIFICATION_RESPONSE
from app.ai.runtime import build_runtime
from app.core.config import get_settings
from app.database.session import get_sessionmaker
from app.knowledge.runtime import KnowledgeRuntime, build_knowledge_runtime
from app.main import app
from app.models import Conversation
from tests.fakes import FAKE_MODEL, FakeProvider
from tests.knowledge_fakes import HashEmbedder
from tests.test_knowledge_api import PREFIX, cleanup

pytestmark = pytest.mark.db

AERO = {
    "name": f"{PREFIX} AeroRun Earbuds",
    "category": "Audio",
    "description": "Wireless sport earbuds made for running.",
    "features": ["Sweat resistant (IPX5)", "8 hours battery"],
    "price": "79.99",
    "stock_status": "in_stock",
    "stock_quantity": 12,
    "offers": [{"title": "Winter sale", "discount_percent": 10, "valid_until": "2099-01-31T00:00:00Z"}],
    "faqs": [{"question": "Can I swim with them?", "answer": "No, they are not waterproof."}],
    "limitations": ["No active noise cancelling"],
}
STUDIO = {
    "name": f"{PREFIX} StudioMax Headphones",
    "category": "Audio",
    "description": "Over-ear headphones with noise cancelling for travel.",
    "price": "199",
    "stock_status": "out_of_stock",
}


@dataclass
class Chat:
    client: TestClient
    knowledge: KnowledgeRuntime
    install: Callable[..., FakeProvider]

    def product(self, body: dict[str, Any]) -> dict[str, Any]:
        r = self.client.post("/api/v1/products", json=body)
        assert r.status_code == 201, r.text
        return r.json()  # type: ignore[no-any-return]

    def ask(self, text: str, conversation_id: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"message": text, "mode": "phone"}
        if conversation_id:
            body["conversation_id"] = conversation_id
        r = self.client.post("/api/v1/ai/chat", json=body)
        assert r.status_code == 200, r.text
        return r.json()  # type: ignore[no-any-return]


@pytest.fixture
def chat() -> Iterator[Chat]:
    started = datetime.now(UTC)
    with TestClient(app) as client:
        saved = (app.state.ai, app.state.knowledge)
        settings = get_settings().model_copy(update={"ollama_model": FAKE_MODEL, "knowledge_min_score": 0.2})
        knowledge = build_knowledge_runtime(settings, embedder=HashEmbedder())
        app.state.knowledge = knowledge

        def install(replies: list[str] | None = None) -> FakeProvider:
            provider = FakeProvider(replies)
            app.state.ai = build_runtime(settings, provider=provider, knowledge=knowledge.retriever)
            return provider

        install()
        try:
            yield Chat(client, knowledge, install)
        finally:
            app.state.ai, app.state.knowledge = saved
            with get_sessionmaker()() as session:
                session.execute(delete(Conversation).where(Conversation.created_at >= started))
                session.commit()
            cleanup(started)


def _system(provider: FakeProvider, request: int = -1) -> str:
    return "\n\n".join(m.content for m in provider.requests[request] if m.role == "system")


def test_product_question_is_answered_from_catalogue_facts(chat: Chat) -> None:
    aero = chat.product(AERO)
    llm = chat.install(["They're $79.99, and with the winter sale they're $71.99 right now."])
    r = chat.ask(f"How much are the {PREFIX} AeroRun earbuds?")
    system = _system(llm)
    assert f"PRODUCT: {PREFIX} AeroRun Earbuds (Audio)" in system
    assert "- Price: $79.99 (confirmed" in system
    assert '"Winter sale", 10% off, price after the offer $71.99' in system
    assert "- Stock: in stock, 12 units" in system
    assert r["reply"]["content"] == "They're $79.99, and with the winter sale they're $71.99 right now."
    assert r["guardrails"]["triggered"] is False
    k = r["knowledge"]
    assert k["products"] == [aero["id"]] and k["retrieval_ms"] is not None
    fact = next(s for s in k["sources"] if s["kind"] == "fact")
    assert fact == {
        "source": f"product:{aero['id']}", "kind": "fact", "product_id": aero["id"], "name": AERO["name"], "primary": True
    }


def test_invented_price_and_discount_are_replaced(chat: Chat) -> None:
    chat.product(AERO)
    chat.install(["Good choice. They are on sale for $49 today."])
    r = chat.ask(f"What's the price of the {PREFIX} AeroRun?")
    assert r["reply"]["content"] == f"Good choice. {VERIFICATION_RESPONSE}"
    assert r["guardrails"]["rules"] == ["price"]

    chat.install(["You get 25% off if you order today."])
    r = chat.ask(f"Any discount on the {PREFIX} AeroRun?")
    assert r["guardrails"]["rules"] == ["discount"] and "25%" not in r["reply"]["content"]


def test_unknown_question_gets_an_honest_no_match_note(chat: Chat) -> None:
    chat.product(AERO)
    llm = chat.install(["Returns cost a $15 fee."])
    r = chat.ask("What is your company's return policy for refunds?")
    system = _system(llm)
    assert "No catalogue product matches this question." in system
    assert "say you don't have that information" in system
    # The catalogue is still named, so the model never claims that nothing is for sale.
    assert f"- {AERO['name']}, Audio, $71.99" in system and "Never say that we have no products" in system
    assert r["knowledge"]["products"] == []
    assert r["guardrails"]["rules"] == ["price"] and "$15" not in r["reply"]["content"]


def test_outdated_price_expired_offer_and_old_stock_are_not_current(chat: Chat) -> None:
    old = (datetime.now(UTC) - timedelta(days=400)).isoformat()
    chat.product(
        AERO
        | {
            "price_updated_at": old,
            "stock_updated_at": old,
            "offers": [{"title": "Summer sale", "discount_percent": 30, "valid_until": "2020-08-31T00:00:00Z"}],
        }
    )
    llm = chat.install(["It's $79.99 and it's in stock."])
    r = chat.ask(f"How much is the {PREFIX} AeroRun and do you have it?")
    system = _system(llm)
    assert "out of date. Do not quote it or its date; say the current price needs to be confirmed." in system
    assert "79.99" not in system and "Summer sale" not in system
    assert "Stock: the stock information is out of date" in system
    assert r["guardrails"]["triggered"] and "79.99" not in r["reply"]["content"]

    chat.install(["The current price needs to be confirmed, and so does availability."])
    r = chat.ask(f"How much is the {PREFIX} AeroRun?")
    assert r["guardrails"]["triggered"] is False


def test_missing_price_is_stated_as_missing(chat: Chat) -> None:
    chat.product({"name": f"{PREFIX} Mystery Speaker", "description": "Portable speaker."})
    llm = chat.install(["I don't have the price for that one yet."])
    chat.ask(f"How much is the {PREFIX} Mystery Speaker?")
    system = _system(llm)
    assert "Price: not in the catalogue. Say the price needs to be confirmed" in system
    assert "Stock: not tracked" in system


def test_follow_up_questions_stay_on_the_product_being_discussed(chat: Chat) -> None:
    aero = chat.product(AERO)
    studio = chat.product(STUDIO)
    llm = chat.install(["They are sport earbuds for running.", "They're $79.99.", "They're $199, but out of stock."])
    first = chat.ask(f"Tell me about the {PREFIX} AeroRun.")
    cid = first["conversation_id"]
    second = chat.ask("How much is it?", cid)
    assert second["knowledge"]["products"][0] == aero["id"]
    assert "$79.99" in _system(llm) and second["guardrails"]["triggered"] is False

    third = chat.ask("And the StudioMax?", cid)
    assert third["knowledge"]["products"][0] == studio["id"]
    assert "PRODUCT: Kbtest StudioMax Headphones" in _system(llm)
    assert "Stock: out of stock" in _system(llm)


def test_a_question_about_another_product_leaves_the_last_one(chat: Chat) -> None:
    aero = chat.product(AERO)
    studio = chat.product(STUDIO)
    llm = chat.install(["They are sport earbuds for running.", "Yes, the StudioMax has noise cancelling."])
    first = chat.ask(f"Tell me about the {PREFIX} AeroRun.")
    assert first["knowledge"]["products"][0] == aero["id"]
    second = chat.ask("Over-ear headphones with noise cancelling for travel?", first["conversation_id"])
    assert second["knowledge"]["products"][0] == studio["id"]
    assert "PRODUCT: Kbtest StudioMax Headphones" in _system(llm)


def test_unclear_question_asks_which_product(chat: Chat) -> None:
    chat.product({"name": f"{PREFIX} Alpha Charger", "description": "USB-C wall charger 30 W.", "price": "25"})
    chat.product({"name": f"{PREFIX} Beta Charger", "description": "USB-C wall charger 30 W.", "price": "29"})
    llm = chat.install(["Which charger do you mean, the Alpha or the Beta?"])
    chat.ask("How much is the USB-C wall charger?")
    system = _system(llm)
    assert "has not said which product they mean" in system and "Ask which one" in system


def test_faq_and_document_excerpts_are_given_without_document_prices(chat: Chat) -> None:
    aero = chat.product(AERO)
    up = chat.client.post(
        "/api/v1/products/import",
        files={"file": ("kbtest-care.txt", b"Kbtest AeroRun care: rinse the ear tips. Replacement ear tips cost $9.99.")},
        data={"product_id": aero["id"]},
    )
    assert up.status_code == 200, up.text
    llm = chat.install(["Rinse the ear tips; I'd need to confirm the price of new ones."])
    r = chat.ask(f"How do I clean the {PREFIX} AeroRun ear tips and what do replacement tips cost?")
    system = _system(llm)
    assert "RELATED PRODUCT TEXT" in system and "rinse the ear tips" in system
    assert "$9.99" not in system and "[price: see catalogue]" in system
    assert any(s["kind"] == "excerpt" and s["source"].startswith("document:") for s in r["knowledge"]["sources"])


def test_knowledge_failure_does_not_break_the_conversation(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(*args: Any, **kwargs: Any) -> list[Any]:
        raise RuntimeError("index exploded")

    monkeypatch.setattr(chat.knowledge.retriever, "retrieve", broken)
    llm = chat.install(["I'd need to check that for you."])
    r = chat.ask("How much are the earbuds?")
    assert r["reply"]["content"] == "I'd need to check that for you." and r["knowledge"]["snippets"] == 0
    assert "None is available yet" in _system(llm)


def test_streaming_reply_uses_the_same_knowledge(chat: Chat) -> None:
    chat.product(AERO)
    chat.install(["They're $79.99. They're $55 for you."])
    r = chat.client.post(
        "/api/v1/ai/chat", json={"message": f"Price of the {PREFIX} AeroRun?", "mode": "phone", "stream": True}
    )
    assert r.status_code == 200
    assert "$79.99" in r.text and "$55" not in r.text and VERIFICATION_RESPONSE in r.text
