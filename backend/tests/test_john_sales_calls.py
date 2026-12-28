"""John on an outbound sales call: the fixed opening, the refusal limit, the closing, moods,
the customer's name, the review after the call (tasks 1 and 2).

Without the database, except where marked."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest

from app.ai.knowledge import KnowledgeSnippet
from app.ai.safety import ResponseShaper
from app.knowledge.facts import FactSheet
from app.realtime.ports import BrainReply
from app.sales.closing import ClosingConfig, next_step, read_closing, two_days
from app.sales.mood import Mood, detect
from app.sales.playbook import Playbook, Stage
from app.sales.review import review_call
from app.sales.service import GOODBYE, OFFER_RULE, FeatureCheck, SalesService, without_name
from app.telephony.opening import (
    CallerProfile,
    CallOpening,
    OpeningTexts,
    as_mentioned,
    profile_context,
    source_kind,
)
from app.telephony.session import CallBrain
from tests.realtime_fakes import FakeBrain, FakeTranscriber, Harness, engine_config, silence, speech

TEXTS = OpeningTexts(assistant="John", company="SK Company", business="car dealership in Lahore")
ALI = CallerProfile(name="Ali Raza", source="inquiry", product="Breeze 1.0", topic="cars", lead_id=uuid.uuid4())


def opening(profile: CallerProfile = ALI, texts: OpeningTexts = TEXTS) -> CallOpening:
    return CallOpening(profile, texts)


# --- the opening ----------------------------------------------------------------------------------


def test_with_a_name_john_first_asks_for_the_person() -> None:
    o = opening()
    assert o.first_line() == "Hello, am I speaking with Ali Raza?"
    step = o.handle("Yes, speaking.")
    assert step is not None and step.step == "intro" and step.action is None
    assert step.reply.startswith("Hi Ali, this is John, an AI assistant from SK Company. We're a car dealership in Lahore.")
    assert "You recently asked us about cars." in step.reply and step.reply.endswith("Is this a good time to talk?")
    assert "just tell me" in step.reply  # the opt-out notice stays
    assert o.name_confirmed


def test_without_a_name_john_introduces_himself_and_never_claims_interest() -> None:
    o = opening(CallerProfile(source="unknown", topic="cars", lead_id=uuid.uuid4()))
    line = o.first_line()
    assert line.startswith("Hello, this is John, an AI assistant from SK Company.")
    assert "I'm calling to ask if you're interested in cars." in line and "asked" not in line
    lines = profile_context(o.profile, o)
    assert any("Ask for it once" in x for x in lines) and any("Never say that they asked" in x for x in lines)


@pytest.mark.parametrize(("source", "said"), [
    ("Website inquiry", "You recently asked us about cars."),
    ("facebook form", "You recently asked us about cars."),
    ("existing customer", "You've visited us before."),
    ("walk-in", "You've visited us before."),
    (None, "I'm calling to ask if you're interested in cars."),
    ("bought list", "I'm calling to ask if you're interested in cars."),  # "bought list" is not a purchase record
    ("cold list", "I'm calling to ask if you're interested in cars."),
])
def test_the_reason_for_the_call_comes_from_the_leads_real_source(source: str | None, said: str) -> None:
    kind = source_kind(source) if source != "bought list" else source_kind("cold list")
    o = opening(CallerProfile(name="Ali Raza", source=kind, topic="cars"))
    assert o.contact_reason() == said


def test_a_recorded_purchase_makes_a_returning_customer() -> None:
    assert source_kind(None, bought=True) == "returning" and source_kind("existing customer") == "returning"


def test_a_wrong_person_hears_an_apology_and_nothing_about_the_lead() -> None:
    o = opening()
    step = o.handle("No, there's no Ali here. You have the wrong number.")
    assert step is not None and step.action == "wrong_person" and step.step == "wrong_person"
    assert "sorry" in step.reply.lower()
    for secret in ("Breeze", "cars", "asked", "Ali"):
        assert secret not in step.reply
    assert o.done


def test_who_is_calling_gets_who_we_are_but_not_the_reason() -> None:
    o = opening()
    step = o.handle("Who is this?")
    assert step is not None and step.step == "ask_name"
    assert "AI assistant from SK Company" in step.reply and "cars" not in step.reply


def test_a_busy_customer_is_asked_for_a_better_time_and_told_it_is_an_ai() -> None:
    o = opening()
    step = o.handle("Yes, but I'm in a meeting right now.")
    assert step is not None and step.step == "busy"
    assert "AI assistant" in step.reply and "better time" in step.reply and "Breeze" not in step.reply
    later = opening()
    later.handle("Yes.")
    assert (busy := later.handle("Not now, I'm driving.")) is not None and busy.step == "busy"


def test_a_customer_in_a_hurry_gets_two_short_sentences() -> None:
    step = opening().handle("Yes, but quickly please, I'm in a hurry.")
    assert step is not None and step.step == "intro_quick"
    assert "AI assistant" in step.reply and "call back later" in step.reply and step.reply.count("?") == 1


def test_a_returning_customer_is_reminded_only_of_what_the_records_say() -> None:
    back = CallerProfile(name="Zainab Ali", source="returning", needs=["I need a family car for seven people"], lead_id=uuid.uuid4())
    o = opening(back)
    o.handle("Yes.")
    step = o.handle("Yes, go ahead.")
    assert step is not None and step.reply == "Great. Last time you mentioned a family car for seven people. Are you still looking?"
    assert as_mentioned("We are looking for a laptop.") == "a laptop"
    fresh = opening()
    fresh.handle("Yes.")
    assert fresh.handle("Sure, go ahead.") is None  # no record: the sales conversation starts


def test_an_unclear_answer_is_asked_once_then_john_introduces_himself() -> None:
    o = opening()
    assert (first := o.handle("Hello?")) is not None and first.step == "ask_name"
    assert (second := o.handle("Hmm?")) is not None and second.step == "intro" and not o.name_confirmed
    talking = opening()
    step = talking.handle("I need a small car for the city")
    assert step is not None and step.step == "intro" and not step.reply.startswith("Hi Ali")


def test_the_call_context_says_only_what_the_crm_knows() -> None:
    back = CallerProfile(name="Zainab Ali", source="returning", needs=["a family car"], budget="Rs 65 lakh",
                         follow_up="Send the MPV brochure")
    lines = "\n".join(profile_context(back, opening(back)))
    assert "Zainab" in lines and "at most two more times" in lines and "existing customer" in lines
    assert '"a family car"' in lines and "Rs 65 lakh" in lines and "not the price" in lines and "brochure" in lines
    assert profile_context(None, None) == []


# --- the opening inside a call --------------------------------------------------------------------


@dataclass
class Saved:
    id: uuid.UUID = field(default_factory=uuid.uuid4)


class Store:
    def __init__(self) -> None:
        self.saved: list[tuple[str, str, Any]] = []

    async def append_exchange(self, conversation_id: uuid.UUID, text: str, reply: Any) -> tuple[Any, Saved, Saved]:
        self.saved.append((text, reply.content, reply.meta))
        return None, Saved(), Saved()


class Brain:
    def __init__(self) -> None:
        self.heard: list[str] = []

    async def reply(self, text: str, conversation_id: Any, before_commit: Any) -> BrainReply:
        self.heard.append(text)
        return BrainReply(conversation_id, uuid.uuid4(), uuid.uuid4(), "The Breeze costs Rs 38 lakh 90 thousand.")

    async def discard(self, *_: Any) -> None:
        return None


def _call(profile: CallerProfile = ALI) -> tuple[CallBrain, Store, Brain, list[str]]:
    store, brain, noted = Store(), Brain(), []

    async def wrong() -> None:
        noted.append("wrong person")

    async def nothing(*_: Any) -> None:
        return None

    call = CallBrain(brain, store, can_transfer=False, on_opt_out=nothing, on_human_unavailable=nothing,  # type: ignore[arg-type]
                     opening=CallOpening(profile, TEXTS), on_wrong_person=wrong)
    return call, store, brain, noted


@pytest.mark.anyio
async def test_the_opening_is_said_without_the_model_and_saved_with_the_call() -> None:
    call, store, brain, _ = _call()
    cid = uuid.uuid4()
    intro = await call.reply("Yes, speaking.", cid, lambda: True)
    assert intro.text.startswith("Hi Ali, this is John") and brain.heard == []
    assert store.saved[0][2] == {"opening": "intro"}
    answer = await call.reply("How much is it?", cid, lambda: True)
    assert answer.text.startswith("The Breeze costs") and brain.heard == ["How much is it?"]


@pytest.mark.anyio
async def test_a_wrong_person_is_noted_and_the_call_ends() -> None:
    call, store, brain, noted = _call()
    said = await call.reply("Wrong number, sorry.", uuid.uuid4(), lambda: True)
    assert "sorry" in said.text.lower() and call.action == "wrong_person" and noted == ["wrong person"]
    assert brain.heard == []


@pytest.mark.anyio
async def test_do_not_call_wins_over_the_opening() -> None:
    call, store, brain, _ = _call()
    said = await call.reply("Don't call me again.", uuid.uuid4(), lambda: True)
    assert call.action == "opted_out" and "Breeze" not in said.text


@pytest.mark.anyio
async def test_a_withdrawn_turn_lets_the_opening_hear_it_again() -> None:
    call, store, _, _ = _call()
    cid = uuid.uuid4()
    said = await call.reply("Yes.", cid, lambda: True)
    assert call.opening is not None and call.opening.state == "good_time"
    await call.discard(cid, said.user_message_id, said.assistant_message_id)
    assert call.opening.state == "confirm_name"


# --- the sales conversation ------------------------------------------------------------------------


@dataclass
class Msg:
    role: str
    content: str
    sequence: int = 0
    meta: dict[str, Any] = field(default_factory=dict)


ONE_MORE_TRY = Playbook(attempts_after_no=1)


async def _plan(*lines: str, playbook: Playbook | None = None, focus: str | None = None, snippets: list[Any] | None = None) -> Any:
    service = SalesService(store=None, playbook=playbook or ONE_MORE_TRY, advisor=None, default_currency="PKR")  # type: ignore[arg-type]
    history = [Msg("assistant" if i % 2 else "user", t, i + 1) for i, t in enumerate(lines[:-1])]
    return await service.plan(lines[-1], history, snippets or [], focus=focus)


@pytest.mark.anyio
async def test_the_code_names_the_call_stage_and_gives_at_most_five_rules() -> None:
    p = await _plan("Hello, I want a car")
    assert p.guidance.startswith("Call stage: ") and p.meta["call_stage"] in ("opening", "discovery", "offer")
    rules = p.guidance.split("Do now:\n", 1)[1].splitlines()
    assert 1 <= len(rules) <= 5 and rules[0].startswith("- First answer exactly what the customer")


@pytest.mark.anyio
async def test_one_refusal_gets_one_gentle_alternative_and_the_second_ends_the_call() -> None:
    first = await _plan("I'm not interested")
    assert first.persuading and first.stage is Stage.HANDLE_OBJECTION and "end_call" not in first.meta
    second = await _plan("I'm not interested", "Would a cheaper model suit you?", "No, really, I'm not interested.")
    assert second.stage is Stage.DECLINED and not second.persuading
    assert second.meta["end_call"] is True and second.meta["call_stage"] == "goodbye"
    assert GOODBYE in second.guidance and "Thank you for your time" in GOODBYE
    assert second.unwanted("Would you like to hear about the SUV?") == "selling_after_decline"


@pytest.mark.anyio
async def test_do_not_call_is_no_refusal_to_argue_with() -> None:
    stop = await _plan("Stop calling me", playbook=Playbook(attempts_after_no=5))
    assert stop.stage is Stage.DECLINED and not stop.persuading and "end_call" not in stop.meta


@pytest.mark.anyio
async def test_too_expensive_asks_the_budget_or_offers_a_cheaper_product() -> None:
    p = await _plan("Tell me about the sedan", "It costs Rs 84 lakh 50 thousand.", "That's too expensive for me.")
    assert p.stage is Stage.HANDLE_OBJECTION and "what budget" in p.guidance and "cheaper" in p.guidance


@pytest.mark.anyio
async def test_thinking_about_it_gets_a_question_about_a_call_back_time() -> None:
    p = await _plan("Tell me about the sedan", "It costs Rs 84 lakh 50 thousand.", "I need some time to think about it.")
    assert "good time to call them back" in p.guidance


@pytest.mark.anyio
async def test_offers_only_from_the_catalogue() -> None:
    p = await _plan("Tell me about the sedan", "It costs Rs 84 lakh 50 thousand.", "Can you give me a discount?")
    assert OFFER_RULE in p.guidance and "check with the team" in OFFER_RULE


@pytest.mark.anyio
async def test_the_same_sentence_is_never_said_twice() -> None:
    p = await _plan("Hi", "What kind of driving will you mainly do with it?", "Yes, I have a few minutes.")
    assert p.unwanted("What kind of driving will you mainly do with it?") == "repeated_sentence"


@pytest.mark.anyio
async def test_the_customers_name_is_used_a_few_times_not_in_every_reply() -> None:
    focus = "- The customer's name is Ali. Use it at most two more times."
    p = await _plan("Yes", "Hi Ali, this is John.", "Okay", "Great, Ali.", "Tell me more", focus=focus)
    assert p.name == "Ali" and p.name_uses == 2
    assert p.unwanted("That's a good choice, Ali.") is None  # the third time is allowed
    assert p.unwanted("I understand, Ali.") == "name_overuse"
    assert p.instead("I understand, Ali.", "name_overuse") == "I understand."
    assert without_name("Ali, it has a big boot.", "Ali") == "It has a big boot."
    shaper = ResponseShaper(max_sentences=3, max_chars=300, has_verified_knowledge=True, unwanted=p.unwanted, instead=p.instead)
    shaper.feed("Sure, Ali. It has five seats.\n")
    _, outcome = shaper.finish()
    assert outcome.text == "Sure. It has five seats."


@pytest.mark.anyio
async def test_an_upset_customer_is_not_sold_to() -> None:
    p = await _plan("Why do you keep calling me? This is so annoying.", "I'm sorry.", "Fine, whatever.")
    assert p.meta["mood"] == "angry" and "apologise" in p.guidance and p.upset
    assert p.unwanted("The Breeze is available for Rs 38 lakh 90 thousand.") == "selling_when_upset"
    assert p.unwanted("I'm sorry for the trouble.") is None


def test_moods() -> None:
    assert detect("Sounds good, can I come and see it?") is Mood.INTERESTED
    assert detect("I don't understand, what does hybrid mean?") is Mood.CONFUSED
    assert detect("Make it quick please") is Mood.HURRIED
    assert detect("This is ridiculous") is Mood.ANGRY
    assert detect("Okay.", ["Stop bothering me"]) is Mood.ANGRY  # anger lasts
    assert detect("Okay, tell me more", ["Stop bothering me"]) is Mood.INTERESTED
    assert detect("Okay.") is Mood.NEUTRAL


def test_a_wrong_number_of_seats_is_caught() -> None:
    sheet = FactSheet(product_id="g", name="Grand 1.8 Sedan", text="Grand 1.8 Sedan\n- Seats: 5\n- Boot space: 470 litres")
    check = FeatureCheck([sheet], lambda text: [("g", "Grand")] if "Grand" in text else [], "")
    assert check.wrong("The Grand 1.8 Sedan has seven seats for your family.")
    assert not check.wrong("The Grand 1.8 Sedan has five seats.")
    assert not check.wrong("The Grand 1.8 Sedan seats 5 people comfortably.")


# --- closing ---------------------------------------------------------------------------------------


@dataclass
class M:
    role: str
    content: str
    meta: dict[str, Any] = field(default_factory=dict)


TODAY = date(2026, 12, 23)  # a Wednesday


def test_the_day_question_gives_two_options() -> None:
    assert two_days(ClosingConfig(hours="Mon-Sat 10:00-18:00"), TODAY) == ("tomorrow", "Friday")
    assert two_days(ClosingConfig(hours="Sat 10:00-14:00, Mon 10:00-18:00"), TODAY) == ("Saturday", "Monday")
    assert two_days(ClosingConfig(), date(2026, 12, 26)) == ("Monday", "Tuesday")  # no hours: never a Sunday
    msgs = [M("assistant", "Would you like to book a test drive?"), M("user", "Yes please")]
    step = next_step(read_closing(msgs, TODAY), ClosingConfig(hours="Mon-Sat 10:00-18:00"), "Breeze", lambda _: 0, visit="test drive")
    assert step is not None and step.reply.startswith("Great. Which day suits you better for the test drive, ")


def test_a_busy_customer_mid_call_is_asked_when_to_call_back() -> None:
    msgs = [M("assistant", "The Breeze is a city car."), M("user", "Sorry, I'm busy right now.")]
    step = next_step(read_closing(msgs, TODAY), ClosingConfig(), "Breeze", lambda _: 0, visit="test drive")
    assert step is not None and step.step == "callback_when" and "better time" in step.reply


def test_the_answer_to_when_to_call_back_is_saved_as_a_callback() -> None:
    msgs = [M("assistant", "I'm sorry to catch you at a busy time. When would be a better time?", {"opening": "busy"}),
            M("user", "Tomorrow at 5 pm.")]
    c = read_closing(msgs, TODAY)
    assert c.callback and c.callback_day == date(2026, 12, 24)
    step = next_step(c, ClosingConfig(), "Breeze", lambda _: 0, visit="test drive")
    assert step is not None and step.step == "callback_saved" and step.book is not None and step.book["kind"] == "callback"


# --- after the call --------------------------------------------------------------------------------


def test_the_review_scores_the_call_and_shows_weak_replies() -> None:
    msgs = [
        M("assistant", "Hi Ali, this is John, an AI assistant from SK Company. Is this a good time to talk?"),
        M("user", "Yes"),
        M("assistant", "Thank you. What will you use the car for? And what is your budget?"),
        M("user", "City driving"),
        M("assistant", "The Breeze fits city driving.", {"sales": {"left_out": ["unsupported_feature"]}}),
        M("user", "Nice"),
        M("assistant", "Would you like to book a test drive?"),
    ]
    r = review_call(msgs, customer_name="Ali Raza", outcome="completed", need=["city driving"], budget="Rs 40 lakh",
                    objections=["too expensive"], next_step="test drive tomorrow at 11 am (requested)")
    assert r is not None
    assert r.checks == {"name_use": True, "correct_facts": False, "one_question": False, "closing_attempt": True, "polite": True}
    assert r.score == 60 and [w.reasons for w in r.weak_replies] == [["more than one question"], ["a wrong product detail was left out"]]
    assert r.need == ["city driving"] and r.next_step and r.budget == "Rs 40 lakh"
    assert review_call([M("user", "Hello?")], customer_name=None, outcome=None) is None


# --- silence and an unclear line (phone settings) --------------------------------------------------


@pytest.mark.anyio
async def test_a_silent_customer_is_asked_once_then_told_goodbye() -> None:
    h = Harness(config=engine_config(silence_goodbye_text="It seems now isn't a good time. Goodbye."))
    await h.start()
    await h.feed(silence(1100))
    await h.wait_for("state", state="listening", previous="ai_speaking")
    await h.feed(silence(1100))
    ended = await h.wait_for("ended")
    assert ended["reason"] == "customer_silent"
    assert h.speaker.spoken == ["Sorry, are you still there?", "It seems now isn't a good time.", "Goodbye."]


@pytest.mark.anyio
async def test_still_unclear_after_one_repeat_offers_a_call_back() -> None:
    from app.realtime.ports import Transcript

    unsure = Transcript("Stop following me.", unclear=True)
    brain = FakeBrain(lambda text, history: "Sorry?")
    h = Harness(transcriber=FakeTranscriber([unsure, unsure, "A car please."]), brain=brain,
                config=engine_config(clarify_unclear=True, unclear_again_text="The line isn't clear. Just say call me back."))
    await h.start()
    await h.feed(speech(600) + silence(400))
    await h.wait_for("state", state="listening", previous="ai_speaking")
    await h.feed(speech(600, seed=4) + silence(400))
    await h.wait_for("state", state="listening", previous="ai_speaking")
    assert brain.calls == [] and "Just say call me back." in h.speaker.spoken
    await h.feed(speech(600, seed=5) + silence(400))
    await h.wait_for("ai_reply")
    assert brain.calls[0][0] == "A car please."


# --- the database ----------------------------------------------------------------------------------


@pytest.mark.db
def test_the_profile_is_read_from_the_crm_and_a_wrong_person_is_noted() -> None:
    from sqlalchemy import delete, select

    from app.database.session import get_sessionmaker
    from app.models import Organization
    from app.models.crm import Customer
    from app.models.sales import Lead
    from app.telephony.opening import load_profile, note_wrong_person

    number = f"+9230099{uuid.uuid4().int % 100000:05d}"
    with get_sessionmaker()() as db:
        org = db.scalars(select(Organization).limit(1)).first()
        if org is None:
            pytest.skip("no organization in the test database")
        customer = Customer(organization_id=org.id, full_name="Zainab Ali", phone_number=number, source="Website inquiry")
        db.add(customer)
        db.flush()
        lead = Lead(organization_id=org.id, phone_number=number, name="Zainab Ali", customer_id=customer.id, source="Website inquiry",
                    product_name="Family 7-Seater MPV", requirements=[{"kind": "need", "text": "a family car for seven people"}],
                    budget_amount=6500000, budget_currency="PKR")
        db.add(lead)
        db.commit()
        lead_id, customer_id = lead.id, customer.id
    try:
        p = load_profile(lead_id=lead_id)
        assert (p.name, p.source, p.product, p.needs) == ("Zainab Ali", "inquiry", "Family 7-Seater MPV", ["a family car for seven people"])
        assert p.budget and "65" in p.budget and p.lead_id == lead_id
        assert load_profile(lead_id=uuid.uuid4()) == CallerProfile()
        note_wrong_person(lead_id)
        with get_sessionmaker()() as db:
            notes = db.get(Lead, lead_id).notes  # type: ignore[union-attr]
        assert notes and notes.startswith("Wrong person:")
    finally:
        with get_sessionmaker()() as db:
            db.execute(delete(Lead).where(Lead.id == lead_id))
            db.execute(delete(Customer).where(Customer.id == customer_id))
            db.commit()


_ = (SimpleNamespace, KnowledgeSnippet)


# --- booking: said only after it was saved ---------------------------------------------------------


class BookingStore:
    def __init__(self, fail: bool) -> None:
        self.fail = fail
        self.booked: list[dict[str, Any]] = []

    async def active_visit(self, conversation_id: uuid.UUID) -> None:
        return None

    async def visit_times(self, start: Any, end: Any) -> list[Any]:
        return []

    async def book(self, conversation_id: uuid.UUID, values: dict[str, Any]) -> None:
        if self.fail:
            raise RuntimeError("database down")
        self.booked.append(values)


async def _confirm(fail: bool) -> tuple[Any, BookingStore]:
    from app.sales.closing import FAILED as _  # noqa: F401

    store = BookingStore(fail)
    service = SalesService(store=store, playbook=ONE_MORE_TRY, advisor=None, default_currency="PKR",  # type: ignore[arg-type]
                           closing=ClosingConfig(label="test drive", hours="Mon-Sun 09:00-20:00"))
    lines = [("user", "Can I come and see it?"), ("assistant", "Great. Which day suits you better?", "ask_day"),
             ("user", "Saturday"), ("assistant", "What time on Saturday would suit you?", "ask_time"),
             ("user", "11 am"), ("assistant", "So that's a test drive Saturday at 11 am. Shall I book it?", "confirm")]
    history = [Msg(role, text, i + 1, {"sales": {"closing": {"step": step[0]}}} if step else {})
               for i, (role, text, *step) in enumerate(lines)]
    plan = await service.plan("Yes, that's correct.", history, [], conversation_id=uuid.uuid4())
    return plan, store


@pytest.mark.anyio
async def test_a_booking_is_called_booked_only_after_it_was_saved() -> None:
    plan, store = await _confirm(fail=False)
    assert len(store.booked) == 1 and plan.booked and "is booked for" in (plan.reply or "")


@pytest.mark.anyio
async def test_a_booking_that_could_not_be_saved_is_never_called_booked() -> None:
    from app.sales.closing import FAILED

    plan, store = await _confirm(fail=True)
    assert store.booked == [] and not plan.booked and plan.reply == FAILED and "booked" not in FAILED
    assert plan.unwanted("Your test drive is booked for Saturday.") == "unbacked_booking"


@pytest.mark.anyio
async def test_after_the_next_step_is_saved_a_short_thanks_ends_the_call() -> None:
    service = SalesService(store=None, playbook=ONE_MORE_TRY, advisor=None, default_currency="PKR")  # type: ignore[arg-type]
    saved = Msg("assistant", "Thank you. I've passed your request for a call back tomorrow at 5 pm to the team. "
                "Is there anything else I can help you with?", 2, {"sales": {"closing": {"step": "callback_saved"}}})
    history = [Msg("user", "Call me tomorrow at 5 pm.", 1), saved]
    done = await service.plan("No, that's all, thanks.", history, [])
    assert done.meta.get("end_call") is True and GOODBYE in done.guidance
    more = await service.plan("Yes, what colours does it come in?", history, [])
    assert "end_call" not in more.meta
