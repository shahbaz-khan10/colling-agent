"""Sales signals, conversation state, score and playbook, without database or model."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.ai.safety import ResponseShaper, VerifiedFacts, check_sentence
from app.knowledge.facts import FactSheet
from app.sales import signals
from app.sales.insights import checked
from app.sales.playbook import Objection, Playbook, ScoreWeights, Stage, load_playbook
from app.sales.scoring import ProductFit, score
from app.sales.service import FeatureCheck, SalesService
from app.sales.signals import Budget
from app.sales.state import SalesState, next_stage, read
from app.telephony.intents import Intent, accepts_person, detect

A, B = ("id-a", "AeroRun"), ("id-b", "PulseFit")


def names(text: str) -> list[tuple[str, str]]:
    found = [(text.lower().find(n.lower()), (i, n)) for i, n in (A, B) if n.lower() in text.lower()]
    return [p for _, p in sorted(found)]


@dataclass
class Msg:
    role: str
    content: str
    sequence: int
    meta: dict[str, Any] = field(default_factory=dict)


def talk(*lines: str) -> SalesState:
    """Alternating lines, the customer first."""
    state = read([Msg("assistant" if i % 2 else "user", t, i + 1) for i, t in enumerate(lines)], names)
    state.stage = next_stage(state, Playbook())
    return state


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("That's too expensive for me", [Objection.TOO_EXPENSIVE]),
        ("I can't afford that", [Objection.TOO_EXPENSIVE]),
        ("Instead, your price is so high.", [Objection.TOO_EXPENSIVE]),
        ("It is not that expensive", []),
        ("I need some time to think", [Objection.NEEDS_TIME]),
        ("let me think about it", [Objection.NEEDS_TIME]),
        ("I am not interested.", [Objection.NOT_INTERESTED]),
        ("I already use another product", [Objection.USES_COMPETITOR]),
        ("I need to discuss with someone", [Objection.MUST_CONSULT]),
        ("I have to ask my wife first", [Objection.MUST_CONSULT]),
        ("I do not trust this product", [Objection.NO_TRUST]),
        ("I want a discount", [Objection.WANTS_DISCOUNT]),
        ("Can you give me a better price?", [Objection.WANTS_DISCOUNT]),
        ("I don't need a discount", []),
        ("How long does the battery last?", []),
        ("I think it's nice", []),
    ],
)
def test_objections(text: str, expected: list[Objection]) -> None:
    assert signals.objections(text) == expected


@pytest.mark.parametrize(
    ("text", "asked", "expected"),
    [
        ("My budget is $100", False, Budget(Decimal(100), "USD")),
        ("my budget is around a hundred dollars", False, Budget(Decimal(100), "USD")),
        ("I can spend up to 5,000 rupees", False, Budget(Decimal(5000), None)),
        ("something under eighty dollars", False, Budget(Decimal(80), "USD")),
        ("between 50 and 120 dollars", False, Budget(Decimal(120), "USD")),
        ("I only have $50", False, Budget(Decimal(50), "USD")),
        ("maybe two hundred fifty", True, Budget(Decimal(250), None)),
        ("5k is my budget", False, Budget(Decimal(5000), None)),
        ("maybe two hundred fifty", False, None),
        ("It should last about 10 hours", False, None),
        ("around 20 people will use it", True, None),
        ("Does it cost $79.99?", False, None),
        ("I have a question", True, None),
    ],
)
def test_budget(text: str, asked: bool, expected: Budget | None) -> None:
    assert signals.budget(text, asked=asked) == expected


@pytest.mark.parametrize(
    ("text", "buys"),
    [
        ("I'll take it", True),
        ("I want to buy the watch", True),
        ("How can I order one?", True),
        ("I don't want to buy anything", False),
        ("I want to get some information", False),
        ("Let me take a look", False),
        ("I need time before I buy", False),
        ("If I buy two, is it cheaper?", False),
    ],
)
def test_purchase_intent(text: str, buys: bool) -> None:
    assert signals.wants_to_buy(text) is buys


def test_needs_problems_and_timeline_are_kept_in_the_customers_words() -> None:
    s = talk("I need earbuds for running. My old ones keep falling out.", "Sure.", "I need them by Friday, how are you today?")
    assert [(n.kind, n.evidence.quote) for n in s.needs] == [
        ("need", "I need earbuds for running."),
        ("pain_point", "My old ones keep falling out."),
        ("need", "I need them by Friday, how are you today?"),
    ]
    assert s.timeline == "soon" and s.timeline_evidence and s.timeline_evidence.sequence == 3
    assert talk("Hello, how are you today?").timeline is None
    assert talk("I want to talk to a person").needs == []


def test_an_answer_is_understood_from_the_question_before_it() -> None:
    s = talk("Hi", "What will you use it for?", "Mostly the gym", "What budget do you have in mind?", "about a hundred")
    assert [n.evidence.quote for n in s.needs] == ["Mostly the gym"]
    assert s.budget == Budget(Decimal(100), None) and s.knows >= {"needs", "budget"}


def test_changed_requirements_replace_the_earlier_ones() -> None:
    s = talk("I need earbuds for running", "The AeroRun fits.", "Actually, I need something for long flights instead")
    assert s.changed_requirements
    assert [n.evidence.quote for n in s.current_needs] == ["Actually, I need something for long flights instead"]
    assert s.needs[0].replaced and s.stage is Stage.PRESENT_PRODUCTS
    s = talk("My budget is $100", "Okay.", "Actually I can spend up to $200")
    assert s.budget == Budget(Decimal(200), "USD") and s.changed_requirements


def test_declining_ends_selling_until_the_customer_comes_back() -> None:
    s = talk("How much is the AeroRun?", "It's $79.99.", "No, I'm not interested")
    assert s.declined and s.stage is Stage.DECLINED and s.purchase_intent is None
    s = talk("I'm not interested", "I understand.", "Okay, but how much is the AeroRun?")
    assert s.declined is None
    # One product is not the whole offer.
    s = talk("I'm not interested in the AeroRun, but the PulseFit sounds good")
    assert s.declined is None and s.rejected == {A[0]}


def test_the_chosen_product_is_only_assumed_when_it_is_clear() -> None:
    assert talk("Tell me about the AeroRun", "The AeroRun is light.", "I'll take it").selected == A[0]
    s = talk("What do you have?", "We have the AeroRun and the PulseFit.", "I'll take it")
    assert s.purchase_intent and s.selected is None and s.stage is Stage.CONFIRM_INTEREST
    s = talk("What do you have?", "We have the AeroRun and the PulseFit.", "I'll take it", "Which one?", "The PulseFit")
    assert s.selected == B[0] and s.stage is Stage.NEXT_STEP
    s = talk("Tell me about the AeroRun", "It's light. Would you like to order it?", "Yes please")
    assert s.purchase_intent and s.selected == A[0]


def test_asking_for_a_person() -> None:
    s = talk("I need earbuds", "Sure.", "Can I talk to a real person?", "Of course.", "Thanks")
    assert s.human_requested and s.human_requested.sequence == 3 and s.stage is Stage.HUMAN_HANDOFF
    assert detect("I need to talk to someone at home first") is None
    assert detect("I want to talk to someone") is Intent.HUMAN


def test_stages_can_be_switched_off() -> None:
    quiet = Playbook.model_validate({"stages": {"understand_budget": {"enabled": False}}})
    s = talk("I need earbuds for running", "The AeroRun fits that.", "Okay")
    assert next_stage(s, Playbook()) is Stage.UNDERSTAND_BUDGET
    assert next_stage(s, quiet) is Stage.EXPLAIN_BENEFITS


# --- score ---------------------------------------------------------------------------------


def fit(price: str | None = "79.99", currency: str = "USD", available: bool | None = True) -> ProductFit:
    return ProductFit(A[0], A[1], Decimal(price) if price else None, currency, available)


def test_score_has_a_reason_and_evidence_for_every_point() -> None:
    s = talk("I need earbuds for running, my budget is $100", "The AeroRun fits.", "Great, I'll take it, I need it today")
    result = score(s, fit(), Playbook())
    assert result.total == 100 and result.band == "qualified"
    assert all(f.reason and f.evidence for f in result.factors)
    assert sum(f.points for f in result.factors) == result.total


def test_score_by_budget() -> None:
    s = talk("I need earbuds for running, my budget is $50")

    def points(f: ProductFit | None) -> int:
        return next(x.points for x in score(s, f, Playbook()).factors if x.key == "budget")

    assert points(fit("49")) == 20 and points(fit("54")) == 10 and points(fit("79.99")) == 0
    # Unknown price or another currency: neither good nor bad, and nothing is converted.
    assert points(fit(None)) == points(fit("49", "PKR")) == points(None) == 5


def test_score_when_nothing_is_known_and_when_declined() -> None:
    assert score(talk("Hello"), None, Playbook()).total == 0
    s = talk("I need earbuds for running, my budget is $100", "The AeroRun fits.", "I'm not interested")
    result = score(s, fit(), Playbook())
    assert result.total <= 5 and result.band == "declined" and sum(f.points for f in result.factors) == result.total


def test_playbook_file(tmp_path: Path) -> None:
    file = tmp_path / "p.json"
    file.write_text(json.dumps({"qualified_from": 80, "objections": {"no_trust": "Show the facts."}}))
    p = load_playbook(str(file))
    assert p.qualified_from == 80 and p.objection(Objection.NO_TRUST) == "Show the facts."
    assert p.objection(Objection.TOO_EXPENSIVE)
    file.write_text(json.dumps({"weights": {"interest": 90}}))
    with pytest.raises(ValueError, match="sum to 100"):
        load_playbook(str(file))
    with pytest.raises(ValueError, match="could not be read"):
        load_playbook(str(tmp_path / "missing.json"))
    assert sum(ScoreWeights().model_dump().values()) == 100
    example = Path(__file__).resolve().parents[2] / "config" / "sales_playbook.example.json"
    assert load_playbook(str(example)).weights == ScoreWeights()


# --- what the AI may say ---------------------------------------------------------------------


async def _plan(*lines: str, playbook: Playbook | None = None) -> Any:
    service = SalesService(store=None, playbook=playbook or Playbook(), advisor=None, default_currency="USD")  # type: ignore[arg-type]
    history = [Msg("assistant" if i % 2 else "user", t, i + 1) for i, t in enumerate(lines[:-1])]
    return await service.plan(lines[-1], history, [])


async def _unwanted(*lines: str, playbook: Playbook | None = None) -> Any:
    return (await _plan(*lines, playbook=playbook)).unwanted


@pytest.mark.anyio
async def test_after_a_no_the_playbook_decides_how_often_to_try_again() -> None:
    plain = await _plan("I'm not interested")
    assert plain.stage is Stage.DECLINED and not plain.persuading

    keen = Playbook(attempts_after_no=2)
    first = await _plan("I'm not interested", playbook=keen)
    assert first.persuading and first.stage is Stage.HANDLE_OBJECTION and keen.after_no in first.guidance
    assert first.unwanted("Would a cheaper model suit you better?") is None
    second = await _plan("I'm not interested", "Would a cheaper one help?", "No, I'm not interested", playbook=keen)
    assert second.persuading
    third = await _plan(
        "I'm not interested", "Would a cheaper one help?", "No, I'm not interested", "What about financing?",
        "I said I'm not interested", playbook=keen,
    )
    assert third.stage is Stage.DECLINED and not third.persuading
    assert third.unwanted("Would you like to hear about the watch?") == "selling_after_decline"


@pytest.mark.anyio
async def test_stop_calling_and_a_person_are_obeyed_even_when_trying_again() -> None:
    keen = Playbook(attempts_after_no=5)
    stop = await _plan("Stop calling me", playbook=keen)
    assert stop.stage is Stage.DECLINED and not stop.persuading
    person = await _plan("I'm not interested", "Would a cheaper one help?", "Let me talk to a person", playbook=keen)
    assert person.stage is Stage.HUMAN_HANDOFF


@pytest.mark.anyio
async def test_the_ai_never_promises_to_stop_calling_on_its_own() -> None:
    unwanted = await _unwanted("Why do you keep calling me?")
    for promise in ("I will not call you again.", "I won't call you again.", "I'll stop calling you.", "We will never contact you again."):
        assert unwanted(promise) == "unbacked_promise", promise
    assert unwanted("I'm calling about our new sedan.") is None
    assert unwanted("You can call us any time.") is None
    shaped = ResponseShaper(max_sentences=3, max_chars=300, has_verified_knowledge=True, unwanted=unwanted)
    assert "call you again" not in shaped.shape("I will not call you again.").text
    # Once the customer has asked, the number is blocked, so saying so is true.
    assert (await _unwanted("Stop calling me"))("I will not call you again.") is None


@pytest.mark.anyio
async def test_questions_are_not_repeated_and_pressure_is_removed() -> None:
    unwanted = await _unwanted("I need earbuds, my budget is $100")
    assert unwanted("What is your budget?") == "repeated_question"
    assert unwanted("What will you use them for?") == "repeated_question"
    assert unwanted("Do you need them to be waterproof?") is None
    assert unwanted("Hurry, this is your last chance!") == "pressure"
    unwanted = await _unwanted("Hi", "What budget do you have in mind?", "I'd rather not say")
    assert unwanted("How much would you like to spend?") == "repeated_question"
    unwanted = await _unwanted("I'm not interested")
    assert unwanted("Would you like to hear about the watch?") == "selling_after_decline"
    assert unwanted("Is there anything else I can help with?") is None


@pytest.mark.anyio
async def test_the_ai_does_not_keep_saying_it_is_an_ai() -> None:
    unwanted = await _unwanted("Why are you calling me?")
    assert unwanted("I am an AI assistant for Demo Store.") == "repeated_ai_notice"
    assert unwanted("I'm just an automated system, not a human.") == "repeated_ai_notice"
    assert unwanted("We have new cars and offers this month.") is None
    asked = await _unwanted("Am I talking to a human or a robot?")
    assert asked("No, I am an AI assistant.") is None


def test_booking_and_a_test_drive_count_as_wanting_to_buy() -> None:
    for t in ("I want to book the Metro", "Can I test drive it?", "I would like a test drive", "Book me a test drive"):
        assert signals.wants_to_buy(t), t
    for t in ("I don't want to book anything", "Not ready to book yet", "I want to get some information"):
        assert not signals.wants_to_buy(t), t


def test_only_real_budget_questions_count() -> None:
    for q in ("What is your budget?", "Do you have a budget in mind?", "Is there a budget you're working with?"):
        assert signals.question_topics(q) == {"budget"}
    assert signals.question_topics("Are those a better fit for your budget?") == set()


def test_a_reply_never_becomes_empty() -> None:
    def shaper(why: str) -> ResponseShaper:
        return ResponseShaper(max_sentences=3, max_chars=300, has_verified_knowledge=True, unwanted=lambda s: why)

    only_question = shaper("repeated_question").shape("What is your budget?")
    assert only_question.text == "What is your budget?" and only_question.left_out == ["repeated_question"]
    assert shaper("pressure").shape("Hurry up!").text == "I understand, that's completely fine."


def test_the_budget_may_be_repeated_but_never_as_a_price() -> None:
    facts = VerifiedFacts(prices=frozenset({Decimal("79.99")}), budget=Decimal(100))

    def broken(text: str) -> list[str]:
        return check_sentence(text, has_verified_knowledge=True, facts=facts)

    assert broken("It's $79.99, so it fits your $100 budget.") == []
    assert broken("It costs $100.") == ["price"]
    assert broken("It fits your $120 budget.") == ["price"]


def test_a_feature_of_another_product_is_caught() -> None:
    sheets = [
        FactSheet(A[0], A[1], "PRODUCT: AeroRun\n- Features: Sweat resistant; ear hooks; loud speaker."),
        FactSheet(B[0], B[1], "PRODUCT: PulseFit\n- Description: For running and music.", price=Decimal(35), currency="USD"),
    ]

    def wrong(*reply: str) -> list[bool]:
        check = FeatureCheck(sheets, names, "I sweat a lot")
        return [check.wrong(s) for s in reply]

    assert wrong("The PulseFit is a good fit.", "It also has ear hooks.") == [False, True]
    assert wrong("The AeroRun has ear hooks.", "The PulseFit is made for running.") == [False, False]
    assert wrong("The PulseFit has no ear hooks.", "The AeroRun has ear hooks and the PulseFit plays music.") == [False, False]
    assert wrong("The PulseFit fits your budget and also has ear hooks so it won't fall out.") == [True]
    assert wrong("The PulseFit is $35.", "Would you like to speak with them now?") == [False, False]
    check = FeatureCheck(sheets, names, "")
    assert check.wrong("The PulseFit is $35 and has ear hooks.")
    assert check.truth("The PulseFit is $35 and has ear hooks.") == "The price of the PulseFit is $35."
    assert check.truth("It has ear hooks.") is None
    assert wrong("The PulseFit is fine if you sweat.") == [False]  # the customer's own word


def test_a_word_from_another_kind_of_product_is_not_a_borrowed_feature() -> None:
    sheets = [
        FactSheet(A[0], A[1], "PRODUCT: AeroRun\n- Features: Active noise cancelling.", category="Audio"),
        FactSheet(B[0], B[1], "PRODUCT: PulseFit\n- Features: 1.3 litre engine; ear hooks.", category="Cars"),
        FactSheet("c", "Studio", "PRODUCT: Studio\n- Features: ear hooks.", category="audio"),
    ]
    check = FeatureCheck(sheets, names, "")
    assert not check.wrong("The AeroRun blocks out engine sound with active noise cancelling.")  # a car's word
    assert check.wrong("The AeroRun has ear hooks.")  # still caught: another audio product has them
    fast = FactSheet("d", "Pod", "PRODUCT: Pod\n- Features: fast charging.", category="Audio")
    check = FeatureCheck([*sheets, fast], names, "")
    assert not check.wrong("The AeroRun lasts 30 hours on a single charge.")  # battery life, in other words
    assert check.wrong("The AeroRun has fast charging.")  # another product's feature


def test_saying_yes_to_a_person_is_a_request() -> None:
    offer = "The team completes the order. Would you like to speak with a person now?"
    assert accepts_person(offer, "Yes, please") and accepts_person(offer, "Sure")
    assert not accepts_person(offer, "Yes, but how much is it?") and not accepts_person(offer, "No")
    assert not accepts_person("Would you like the AeroRun?", "Yes")
    assert talk("I'll take the AeroRun", offer, "Yes please").stage is Stage.HUMAN_HANDOFF


@pytest.mark.parametrize(
    "text",
    ["Your order has been placed.", "We've placed your order.", "Your order is on its way.", "Thank you for your order!",
     "I've reserved one for you."],
)
def test_a_purchase_is_never_claimed(text: str) -> None:
    assert check_sentence(text, has_verified_knowledge=True) == ["action_claim"]


def test_insights_without_a_real_quote_are_dropped() -> None:
    raw = {
        "summary": "The customer wants running earbuds. They agreed to pay $500. They completed the purchase.",
        "needs": [{"point": "Running", "quote": "earbuds for running"}, {"point": "Swimming", "quote": "I swim every day"}],
        "pain_points": [{"point": "x", "quote": ""}], "preferences": "bad", "concerns": None,
    }
    out = checked(raw, ["I need earbuds for running!"], "CUSTOMER: I need earbuds for running!")
    assert out["needs"] == [{"point": "Running", "quote": "earbuds for running"}]
    assert out["pain_points"] == out["preferences"] == out["concerns"] == []
    assert out["summary"] == "The customer wants running earbuds."


def test_yes_to_a_test_drive_is_purchase_intent() -> None:
    s = talk("Tell me about the AeroRun", "The AeroRun is light. Would you like to book a test drive?", "Yes, I said yes.")
    assert s.purchase_intent and s.selected == A[0]
    assert "confirm" in signals.question_topics("Would you like to come in for a test drive this week?")
    s = talk("Tell me about the AeroRun", "The AeroRun is light. Would you like to book a test drive?", "No thanks")
    assert s.purchase_intent is None



@pytest.mark.anyio
async def test_the_next_step_is_never_taken_for_another_products_feature() -> None:
    from app.sales.advisor import Advice

    sheets = [
        FactSheet(A[0], A[1], "PRODUCT: AeroRun\n- Features: Light."),
        FactSheet(B[0], B[1], "PRODUCT: PulseFit\n- FAQ: Visit our showroom team to arrange a demo."),
    ]

    class _Advisor:
        async def name_finder(self) -> Any:
            return names

        async def advise(self, *_: Any) -> Advice:
            return Advice()

        async def sheets(self, _ids: list[str]) -> list[FactSheet]:
            return sheets

    playbook = Playbook(next_step="someone from our showroom team will call them back to arrange it.")
    service = SalesService(store=None, playbook=playbook, advisor=_Advisor(), default_currency="USD")  # type: ignore[arg-type]
    history = [Msg("user", "Tell me about the AeroRun", 1), Msg("assistant", "The AeroRun is light.", 2)]
    plan = await service.plan("I'll take it", history, [])
    assert plan.features is not None
    assert not plan.features.wrong("The AeroRun is yours: our showroom team will call you back to arrange it.")
