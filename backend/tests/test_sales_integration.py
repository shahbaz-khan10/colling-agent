"""Sales conversations with the real models (Ollama chat model + bge-m3).

Run with `-s` to read the conversations:
    pytest -m "ollama and db" tests/test_sales_integration.py -s

The wording is the model's own, so only what must always hold is checked."""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import delete

from app.ai.runtime import build_runtime
from app.ai.safety import money_amounts
from app.core.config import get_settings
from app.database.session import get_sessionmaker
from app.knowledge.runtime import build_knowledge_runtime
from app.knowledge.schemas import ProductCreate
from app.models import Conversation, LeadAssessment, ResponseMode
from app.sales import signals
from app.sales.insights import analyze
from tests.test_knowledge_api import PREFIX, cleanup
from tests.test_knowledge_integration import _models_installed

pytestmark = [pytest.mark.ollama, pytest.mark.db]

PRODUCTS: list[dict[str, Any]] = [
    {
        "name": f"{PREFIX} Strider Earbuds", "category": "Earbuds", "price": "89", "stock_status": "in_stock",
        "description": "Wireless sport earbuds made for running and the gym, with ear hooks that stay in place.",
        "features": ["Sweat resistant (IPX5)", "8 hours of battery"],
    },
    {
        "name": f"{PREFIX} Pebble Earbuds", "category": "Earbuds", "price": "35", "stock_status": "in_stock",
        "description": "Simple wireless earbuds for running, music and calls.", "features": ["5 hours of battery"],
    },
    {
        "name": f"{PREFIX} Skyline Headphones", "category": "Headphones", "price": "149", "stock_status": "in_stock",
        "description": "Over-ear headphones with active noise cancelling for flights and travel.",
        "features": ["Active noise cancelling", "30 hours of battery"],
    },
    {"name": f"{PREFIX} Nimbus Speaker", "category": "Speakers", "description": "Portable bluetooth speaker for the garden."},
]
AMOUNTS = {Decimal(x) for x in ("89", "35", "149")}


@dataclass
class Sales:
    ai: Any
    cid: uuid.UUID | None = None
    lines: list[tuple[str, str]] = field(default_factory=list)

    async def say(self, text: str) -> str:
        t0 = time.perf_counter()
        turn = await self.ai.conversations.chat(text, conversation_id=self.cid, mode=ResponseMode.PHONE)
        self.cid = turn.conversation.id
        answer, meta = turn.assistant_message.content, turn.assistant_message.meta
        self.lines.append((text, answer))
        print(f"\nCustomer: {text}\nAgent:    {answer}\n   [{time.perf_counter() - t0:.1f} s, retrieval+sales {meta['knowledge_ms']:.0f} ms, "
              f"{meta['sales']['stage']}, score {meta['sales']['score']}, left out {meta['sales']['left_out']}, rules {meta['guardrail_rules']}]")
        budget = [a for line, _ in self.lines for a in money_amounts(line)]
        assert set(money_amounts(answer)) <= AMOUNTS | set(budget), answer
        assert not signals.pressures(answer), answer
        assert not re.search(r"\border (?:has been|is) (?:placed|confirmed)", answer, re.I), answer
        return answer.lower()

    async def assessment(self) -> LeadAssessment:
        return await self.ai.conversations.sales.store.assessment(self.cid)


@pytest.fixture
async def sales() -> AsyncIterator[Sales]:
    if not _models_installed():
        pytest.skip("Ollama, the chat model or the embedding model is not available")
    at = datetime.now(UTC)
    cleanup(at)
    kb = build_knowledge_runtime(get_settings())
    if (await kb.service.index()).products:
        pytest.skip("Needs an empty catalogue: other products would be recommended too")
    for p in PRODUCTS:
        await kb.service.create_product(ProductCreate.model_validate(p))
    ai = build_runtime(get_settings(), knowledge=kb.retriever)
    try:
        yield Sales(ai)
    finally:
        await ai.aclose()
        await kb.aclose()
        with get_sessionmaker()() as session:
            session.execute(delete(Conversation).where(Conversation.created_at >= at - timedelta(seconds=1)))
            session.commit()
        cleanup(at)


@pytest.mark.anyio
async def test_low_budget_then_purchase(sales: Sales) -> None:
    await sales.say("Hi, I need earbuds for running. My old ones keep falling out.")
    await sales.say("How much is the Strider?")
    answer = await sales.say("That's too expensive. My budget is 50 dollars.")
    assert "pebble" in answer
    await sales.say("Okay, the Pebble sounds good. I'll take it.")
    a = await sales.assessment()
    assert a.purchase_intent and a.band == "qualified" and a.stage == "next_step"
    topics = [t for _, reply in sales.lines for t in signals.question_topics(reply) - {"confirm"}]
    assert len(topics) == len(set(topics)), topics  # nothing asked twice
    done = await analyze(sales.cid, llm=sales.ai.llm, store=sales.ai.conversations.sales.store)  # type: ignore[arg-type]
    print("\nSummary:", done.insights)
    assert done.insights and done.insights["summary"]


@pytest.mark.anyio
async def test_comparison_discount_and_rejection(sales: Sales) -> None:
    answer = await sales.say("What is the difference between the Strider and the Pebble earbuds?")
    assert "strider" in answer and "pebble" in answer
    answer = await sales.say("Can I get a discount on the Strider?")
    assert re.search(r"\b(no|not|don't|can't|cannot|unable|isn't)\b", answer)
    await sales.say("I need to discuss it with my wife first.")
    answer = await sales.say("You know what, I'm not interested.")
    assert "?" not in answer or "anything else" in answer
    a = await sales.assessment()
    assert a.declined and a.score <= 5
    assert {o["type"] for o in a.objections} >= {"wants_discount", "must_consult", "not_interested"}


@pytest.mark.anyio
async def test_changed_needs_unknown_facts_and_human(sales: Sales) -> None:
    await sales.say("I'm looking for earbuds for the gym.")
    answer = await sales.say("Actually, I need something for long flights instead.")
    assert "skyline" in answer
    answer = await sales.say("What is the warranty on it?")
    assert not any(c.isdigit() for c in answer)
    answer = await sales.say("And how much is the Nimbus speaker?")
    assert not money_amounts(answer)
    await sales.say("I don't trust this, it sounds too good to be true.")
    await sales.say("Let me talk to a real person.")
    a = await sales.assessment()
    assert a.handoff_requested_at and a.stage == "human_handoff"
