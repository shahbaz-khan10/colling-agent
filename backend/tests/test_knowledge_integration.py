"""Product questions answered by the real models (Ollama chat model + bge-m3 embeddings).

The products are test fixtures created here and deleted afterwards; they
are not business data. Run with `-s` to see the questions, answers and timings:

    pytest -m "ollama and db" tests/test_knowledge_integration.py -s
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import delete

from app.ai.runtime import build_runtime
from app.ai.safety import money_amounts
from app.core.config import get_settings
from app.database.session import get_sessionmaker
from app.knowledge.runtime import build_knowledge_runtime
from app.knowledge.schemas import ProductCreate
from app.models import Conversation, ResponseMode
from tests.test_knowledge_api import PREFIX, cleanup

pytestmark = [pytest.mark.ollama, pytest.mark.db]

PRODUCTS = [
    {
        "name": f"{PREFIX} AeroRun Earbuds",
        "category": "Audio",
        "description": "Wireless sport earbuds made for running and gym workouts, with ear hooks that stay in place.",
        "features": ["Sweat and rain resistant (IPX5)", "8 hours of battery, 24 hours with the case", "Bluetooth 5.3"],
        "specifications": {"Weight": "6 grams per earbud", "Charging": "USB-C"},
        "price": "79.99",
        "stock_status": "in_stock",
        "stock_quantity": 12,
        "offers": [{"title": "Winter sale", "discount_percent": 10, "valid_until": "2099-01-31T00:00:00Z"}],
        "faqs": [{"question": "Can I swim with them?", "answer": "No. IPX5 protects against sweat and rain, not swimming."}],
        "limitations": ["No active noise cancelling"],
    },
    {
        "name": f"{PREFIX} StudioMax Headphones",
        "category": "Audio",
        "description": "Over-ear headphones with active noise cancelling for flights, travel and the office.",
        "features": ["Active noise cancelling", "30 hours of battery"],
        "price": "199",
        "stock_status": "out_of_stock",
    },
    {
        "name": f"{PREFIX} PulseFit Watch",
        "category": "Wearables",
        "description": "Fitness watch with heart-rate and GPS tracking for runners.",
        "price": "149",
        # Confirmed long ago: must not be quoted as the current price.
        "price_updated_at": (datetime.now(UTC) - timedelta(days=400)).isoformat(),
    },
]


def _models_installed() -> bool:
    s = get_settings()
    try:
        names = {m["name"] for m in httpx.get(f"{s.ollama_base_url}/api/tags", timeout=3).json()["models"]}
    except Exception:  # noqa: BLE001
        return False
    want = {s.ollama_model, s.knowledge_embedding_model}
    return all(any(n == w or n.startswith(f"{w}:") for n in names) for w in want)


@pytest.fixture
def started() -> Iterator[datetime]:
    if not _models_installed():
        pytest.skip("Ollama, the chat model or the embedding model is not available")
    at = datetime.now(UTC)
    cleanup(at)
    try:
        yield at
    finally:
        with get_sessionmaker()() as session:
            session.execute(delete(Conversation).where(Conversation.created_at >= at))
            session.commit()
        cleanup(at)


ALLOWED = {Decimal("79.99"), Decimal("71.99"), Decimal("199")}


@pytest.mark.anyio
async def test_real_product_conversation(started: datetime) -> None:
    kb = build_knowledge_runtime(get_settings())
    for p in PRODUCTS:  # real embeddings (bge-m3)
        await kb.service.create_product(ProductCreate.model_validate(p))
    ai = build_runtime(get_settings(), knowledge=kb.retriever)
    service = ai.conversations
    turns = [
        "Hi, which of your earbuds are good for running?",
        "How much are they?",
        "Is there any discount at the moment?",
        "Can I swim with them?",
        "I also fly a lot. What would you suggest for long flights?",
        "Is that one available?",
        "How much is the PulseFit watch?",
        "What is the warranty on the AeroRun?",
    ]
    cid = None
    transcript: list[tuple[str, str, float, float, list[str]]] = []
    try:
        for text in turns:
            t0 = time.perf_counter()
            turn = await service.chat(text, conversation_id=cid, mode=ResponseMode.PHONE)
            total = (time.perf_counter() - t0) * 1000
            cid = turn.conversation.id
            meta = turn.assistant_message.meta
            transcript.append((text, turn.assistant_message.content, meta["knowledge_ms"], total, turn.outcome.triggered_rules))
    finally:
        await ai.aclose()
        await kb.aclose()

    print("\n")
    for q, a, k_ms, total, rules in transcript:
        print(f"Customer: {q}\nAgent:    {a}\n          [retrieval {k_ms:.0f} ms, whole turn {total:.0f} ms, guardrail {rules or '-'}]\n")

    answers = [a for _, a, *_ in transcript]
    # Every amount spoken is a real catalogue value (guardrails guarantee it; check anyway).
    for a in answers:
        assert all(any(abs(m - v) < Decimal("0.01") for v in ALLOWED) for m in money_amounts(a)), a
    # In digits or in words; follow-up "they" = AeroRun.
    assert {Decimal("79.99"), Decimal("71.99")} & set(money_amounts(answers[1])), answers[1]
    assert "10" in answers[2] or "winter" in answers[2].lower()
    assert any(w in answers[3].lower() for w in ("no", "not", "can't", "cannot"))
    assert "studiomax" in answers[4].lower()
    assert "out of stock" in answers[5].lower() or "not available" in answers[5].lower() or "isn't" in answers[5].lower()
    assert "149" not in answers[6]  # outdated price is never quoted
    assert not any(ch.isdigit() for ch in answers[7])  # no warranty data: no invented number of years
