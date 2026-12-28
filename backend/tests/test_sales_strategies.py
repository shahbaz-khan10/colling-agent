"""One sales engine for every product: the strategy changes with the product, not the code."""

from __future__ import annotations

import pytest

from app.sales.closing import ClosingConfig, next_step, read_closing
from app.sales.playbook import Playbook, load_playbook
from app.sales.strategies import BUILT_IN, Strategies, Strategy, guidance
from tests.test_sales_api import PREFIX, Shop, shop  # noqa: F401
from tests.test_sales_closing import NOW, TODAY, ai, you

S = Strategies()

CAR = {"name": f"{PREFIX} Breeze Hatchback", "category": "Cars", "description": "A 5-seat city hatchback with an automatic gearbox.",
       "features": ["1.0 litre petrol engine", "18 km per litre in the city", "Reverse camera"], "price": "3890000", "currency": "PKR",
       "benefits": ["Low running costs for daily city driving"], "target_audience": ["Small families"]}
LAPTOP = {"name": f"{PREFIX} ProBook 14 Laptop", "category": "Laptops", "description": "A light 14-inch laptop for office work and study.",
          "features": ["Intel Core i5 processor", "16 GB RAM", "512 GB SSD", "10 hour battery"], "price": "185000", "currency": "PKR",
          "terms": ["1 year warranty"]}
SOFTWARE = {"name": f"{PREFIX} LeadDesk CRM", "category": "Software subscription",
            "description": "A cloud CRM that tracks leads, calls and follow-ups for sales teams.",
            "features": ["Lead pipeline", "Call logging", "Automatic follow-up reminders"], "price": "4500", "currency": "PKR",
            "offers": [], "benefits": ["No lead is forgotten"], "terms": ["Billed monthly per user", "Cancel any time"]}


@pytest.mark.parametrize(("category", "name", "expected"), [
    ("Cars", None, "vehicles"), ("SUVs", None, "vehicles"), ("Electric cars", None, "vehicles"),
    ("Laptops", None, "computers"), ("Mobile phones", None, "phones"), ("Software subscription", None, "software"),
    ("CRM", None, "software"), ("Apartments", None, "property"), ("Real estate", None, "property"),
    ("Online courses", None, "courses"), ("Website development", None, "services"), ("Home appliances", None, "electronics"),
    ("Audio", None, "electronics"), ("Furniture", None, "furniture"), (None, "ProBook 14 Laptop", "computers"),
    ("Gift cards", None, "general"), (None, None, "general"),
])
def test_each_product_gets_its_strategy(category: str | None, name: str | None, expected: str) -> None:
    assert S.for_product(category, name).id == expected


def test_the_category_decides_before_the_name() -> None:
    assert S.for_product("Software", "Car dealer CRM").id == "software"


def test_strategies_differ_in_questions_next_step_and_objections() -> None:
    car, laptop, soft = (S.for_product(c) for c in ("Cars", "Laptops", "Software"))
    assert (car.visit, laptop.visit, soft.visit) == ("test drive", "store visit", "demo")
    assert any("travel" in q for q in car.learn) and any("use it for" in q for q in laptop.learn)
    assert any("team size" in q for q in soft.learn) and not any("team size" in q for q in car.learn)
    assert "switching" in soft.objections and "running costs" in car.objections
    text = guidance(soft, ["timeline: next month"])
    assert "team size" in text and "never ask again: timeline: next month" in text and "not a form" in text


def test_no_built_in_strategy_is_car_specific_except_vehicles() -> None:
    for s in BUILT_IN:
        if s.id != "vehicles":
            assert "test drive" not in " ".join([*s.learn, *s.pitch, s.visit or ""]).lower()


def test_the_playbook_can_replace_and_add_strategies() -> None:
    book = Playbook(strategies=[
        Strategy(id="computers", name="Business laptops", match=["laptop"], learn=["number of employees"], visit="office demo"),
        Strategy(id="solar", name="Solar systems", match=["solar", "inverter"], learn=["monthly electricity bill"], visit="site survey"),
    ])
    s = Strategies(book.strategies)
    assert s.for_product("Laptops").visit == "office demo"
    assert s.for_product("Solar panels").learn == ["monthly electricity bill"]
    assert s.for_product("Cars").id == "vehicles"  # the built-ins stay


def test_the_shipped_playbook_is_not_about_cars() -> None:
    book = load_playbook("config/sales_playbook.json")
    text = " ".join([book.next_step, book.after_no, *(c.goal or "" for c in book.stages.values())]).lower()
    assert "car" not in text.split() and "test drive" not in text and "showroom" not in text
    assert "{next_step}" in book.next_step


@pytest.mark.parametrize(("category", "offer", "answer", "label"), [
    ("Cars", "Would you like to book a test drive?", "Yes, Saturday at 11 am", "test drive"),
    ("Software", "Shall I set up a demo for your team?", "Sure, Monday at 3 pm", "demo"),
    ("Apartments", "Would you like to arrange a property viewing?", "Yes please, Monday at 2 pm", "property viewing"),
    ("Online courses", "Would you like to book a free trial class?", "Yes, Monday at 4 pm", "free trial class"),
])
def test_the_closing_uses_each_products_own_next_step(category: str, offer: str, answer: str, label: str) -> None:
    st = S.for_product(category)
    c = read_closing([ai(offer), you(answer)], TODAY)
    step = next_step(c, ClosingConfig(), "X", lambda _: 0, NOW, visit=st.visit, team=st.team)
    assert step is not None and step.step == "confirm" and f"a {label} " in step.reply and st.team in step.reply


def test_products_without_a_visit_only_offer_a_callback() -> None:
    st = S.for_product("Audio")
    c = read_closing([you("I want a demo on Saturday at 11 am")], TODAY)
    assert next_step(c, ClosingConfig(), "X", lambda _: 0, NOW, visit=st.visit, team=st.team) is None
    c = read_closing([you("Please call me back tomorrow at 5 pm")], TODAY)
    assert next_step(c, ClosingConfig(), "X", lambda _: 0, NOW, visit=st.visit, team=st.team).step == "callback_saved"


# --- the acceptance test: the same John, three products -------------------------------------


def _turn(shop: Shop, text: str) -> str:  # noqa: F811
    shop.say(text)
    return shop.prompt


@pytest.mark.db
def test_john_sells_a_car_a_laptop_and_software_with_one_engine(shop: Shop) -> None:  # noqa: F811
    shop.product(CAR, LAPTOP, SOFTWARE)
    seen: dict[str, str] = {}
    for key, question in (("car", f"Tell me about the {PREFIX} Breeze Hatchback"),
                          ("laptop", f"Tell me about the {PREFIX} ProBook 14 Laptop"),
                          ("software", f"Tell me about {PREFIX} LeadDesk CRM")):
        shop.cid = None
        seen[key] = _turn(shop, question)
        assert shop.assessment()["stage"] is not None

    car, laptop, soft = seen["car"], seen["laptop"], seen["software"]
    # Different questions.
    assert "how many people usually travel" in car and "how many people usually travel" not in soft
    assert "what they will use it for (study, office work" in laptop
    assert "team size or number of users" in soft and "team size" not in car
    # Different next steps.
    assert "test drive" in car and "test drive" not in laptop and "test drive" not in soft
    assert "demo" in soft
    # Each product's own knowledge, including the new fields.
    assert "Low running costs for daily city driving" in car and "Meant for: Small families" in car
    assert "1 year warranty" in laptop
    assert "Billed monthly per user" in soft and "No lead is forgotten" in soft
    # The identity is the configured one, not hardcoded per product.
    for prompt in seen.values():
        assert "Sales approach for" in prompt


@pytest.mark.db
def test_a_greeting_does_not_pick_the_strategy_but_the_calls_product_does(shop: Shop) -> None:  # noqa: F811
    from app.sales.service import SalesService

    shop.product(CAR, LAPTOP, SOFTWARE)
    shop.say("Hello.")
    sales: SalesService = shop.client.app.state.ai.conversations.sales  # type: ignore[attr-defined]
    import asyncio

    async def plan(text: str, focus: str | None) -> str:
        p = await sales.plan(text, [], [], focus=focus)
        return str(p.meta["strategy"])

    assert asyncio.run(plan("Hello.", None)) == "general"
    assert asyncio.run(plan("Hello.", f"- Reason for the call: to tell them about the {PREFIX} Breeze Hatchback")) == "vehicles"
    assert asyncio.run(plan(f"What about the {PREFIX} LeadDesk CRM?", None)) == "software"
