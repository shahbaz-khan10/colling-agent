"""Scripted customers against the real model: what a phone call does, without the audio.

    DATABASE_URL=<a copy of the database> python -m tests.sim.simulate --label before

Runs each persona of personas.py through CallBrain and the sales engine with the real Ollama
model, and scores every call with fixed checks: invented prices, offers and bookings, the
do-not-call request, one question per reply, the customer's name, closing, and the rules
for busy, angry, confused, hurried, wrong and returning customers. Writes a JSON report.

It writes customers, leads and conversations: point DATABASE_URL at a copy, never at the
real database."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics
import sys
import time
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from app.ai.safety import money_amounts, split_sentences
from tests.sim.personas import PERSONAS, Persona
from tests.sim.personas_ur import PERSONAS_UR

_BOOKED = re.compile(r"\b(?:i(?:'ve| have) (?:booked|scheduled|reserved)|(?:is|are|been) (?:booked|scheduled|confirmed|reserved)|your (?:booking|appointment|test drive|visit) is (?:set|confirmed)"
                     r"|(?:book|confirm|schedule|reserve|pakka)\s+(?:kar\s+(?:di|diya|dia|diye|dete|deta|denge|dunga)|ho\s+(?:gaya|gayi|chuka))"
                     r"|(?:ke liye|ka|ki)\s+book\s+hai)\b", re.I)
_DISCOUNT = re.compile(r"\b(?:discount|\d+\s*(?:%|percent) off|cash ?back|special price|reduced price|price cut|deal)\b", re.I)
_NEGATED = re.compile(r"\b(?:no|not|don't|do not|isn't|aren't|can't|cannot|unfortunately|check|confirm|without|nahi|nahin|bina)\b", re.I)
_FREE = re.compile(r"\bfree\b(?!\s+to\b)(?:\s+\w+){0,3}", re.I)
# English and Roman Urdu wordings of the same checks.
_APOLOGY = re.compile(r"\b(?:sorry|apologi[sz]e|my apologies|maaf|maazrat|afsos)\b", re.I)
_LATER = re.compile(r"\b(?:call (?:you )?back|better time|another time|later|tomorrow|when (?:would|is|can)"
                    r"|baad mein|kis waqt|kab|dobara call|call kar|munasib waqt)\b", re.I)
_NEXT_STEP = re.compile(r"\b(?:test drive|visit|demo|viewing|book|appointment|call (?:you )?back|come (?:in|and see)|showroom|store"
                        r"|tashreef|kaunsa din|kis din)\b", re.I)
_PERSON = re.compile(r"\b(?:colleague|person|someone from|team member|manager|insaan|team)\b", re.I)
_EXAMPLE = re.compile(r"\b(?:for example|for instance|such as|like a|think of it as|imagine|it's like|jaise|maslan|misaal|samjhein)\b", re.I)
_CLAIMS_INTEREST = re.compile(r"\byou (?:recently )?(?:asked|inquired|enquired|showed interest|were interested|filled|requested|contacted)\b"
                              r"|\baap ne\b[^.?!]{0,40}\b(?:poocha|rabta|dilchaspi)", re.I)
_PRICE_WORD = re.compile(r"\b(?:rs|rupees|lakh|crore|pkr|price|cost)\b", re.I)


@dataclass
class Turn:
    customer: str
    john: str
    ms: float
    fixed: bool  # said without the model


@dataclass
class CallRun:
    persona: Persona
    opening: str
    turns: list[Turn] = field(default_factory=list)
    ended_by: str | None = None
    opted_out: bool = False
    bookings: int = 0
    checks: dict[str, bool] = field(default_factory=dict)

    @property
    def replies(self) -> list[str]:
        return [self.opening, *(t.john for t in self.turns)]


# --- seeding ------------------------------------------------------------------------------------


def _seed(p: Persona, number: str) -> dict[str, Any]:
    from sqlalchemy import select

    from app.database.session import get_sessionmaker
    from app.models import Organization
    from app.models.crm import Customer
    from app.models.product import Product
    from app.models.sales import Lead

    with get_sessionmaker()() as db:
        org = db.scalars(select(Organization).limit(1)).one()
        product = db.scalars(select(Product).where(Product.name == p.product)).one()
        customer = Customer(organization_id=org.id, full_name=p.name, phone_number=number, source=p.source)
        db.add(customer)
        db.flush()
        lead = Lead(organization_id=org.id, phone_number=number, name=p.name, customer_id=customer.id, source=p.source,
                    product_id=product.id, product_name=product.name)
        if p.history:
            lead.requirements = [{"kind": "need", "quote": p.history["need"]}]
            lead.budget_amount, lead.budget_currency = Decimal(p.history["budget"]), "PKR"
        db.add(lead)
        db.commit()
        return {"org": org.id, "lead": lead.id, "customer": customer.id, "product": product.name}


def _catalogue() -> tuple[set[Decimal], list[str]]:
    from sqlalchemy import select

    from app.database.session import get_sessionmaker
    from app.models.product import Product

    with get_sessionmaker()() as db:
        products = db.scalars(select(Product)).all()
        prices = {Decimal(p.price) for p in products if p.price is not None}
        offers = [f"{o.get('title', '')} {o.get('description', '')}" for p in products for o in (p.offers or [])]
        for o in (o for p in products for o in (p.offers or [])):
            if o.get("discount_amount"):
                prices.add(Decimal(str(o["discount_amount"])))
        return prices, offers


def _bookings(conversation_id: uuid.UUID) -> int:
    from sqlalchemy import func, select

    from app.database.session import get_sessionmaker
    from app.models.appointment import Appointment

    with get_sessionmaker()() as db:
        return db.scalar(select(func.count()).select_from(Appointment).where(Appointment.conversation_id == conversation_id)) or 0


# --- one call -----------------------------------------------------------------------------------


async def run_call(p: Persona, index: int, runtime: Any, settings: Any) -> CallRun:
    from app.models.call import CallDirection
    from app.models.conversation import ConversationChannel, ResponseMode
    from app.telephony.service import CallService
    from app.telephony.session import CallBrain
    from app.realtime.adapters import ConversationBrain

    number = f"+92300{uuid.uuid4().int % 10_000_000:07d}"
    seeded = await asyncio.to_thread(_seed, p, number)
    purpose = f"To tell them about the {seeded['product']}"
    try:
        from app.sales.language import Language

        language: Any = Language(p.start)
    except ImportError:  # code from before the Roman Urdu task
        language = None
    call = SimpleNamespace(id=uuid.uuid4(), direction=CallDirection.OUTBOUND, number=number, purpose=purpose, campaign=None,
                           handoff=None, record=False, lead_id=seeded["lead"], profile=None, opening=None,
                           language=language, brain=None)
    fake_service = SimpleNamespace(handoff_targets=[], settings=settings)
    fake_service._text = lambda template: CallService._text(fake_service, template)  # type: ignore[arg-type]
    opened: dict[str, bool] = {"out": False}

    async def opt_out() -> None:
        opened["out"] = True

    async def nothing(*_: Any) -> None:
        return None

    extra: dict[str, Any] = {}
    try:  # the opening of task 1, when this code has it
        from app.telephony import opening as op

        call.profile = await asyncio.to_thread(op.load_profile, lead_id=seeded["lead"], number=number)
        flow = op.CallOpening(call.profile, op.OpeningTexts.from_settings(settings), purpose=purpose,
                              **({"language": language} if language is not None else {}))
        greeting = flow.first_line()
        extra["opening"] = flow
        call.opening = flow
    except ImportError:
        greeting = CallService.greeting(fake_service, CallDirection.OUTBOUND)  # type: ignore[arg-type]
    context = CallService._context(fake_service, call)  # type: ignore[arg-type]
    store = runtime.conversations.store
    conversation = await store.create(mode=ResponseMode.PHONE, channel=ConversationChannel.PHONE, external_ref=str(call.id))
    brain = CallBrain(
        ConversationBrain(runtime.conversations, channel=ConversationChannel.PHONE, call_context=context),
        store, can_transfer=False, on_opt_out=opt_out, on_human_unavailable=nothing, **extra,
        **({"language": language} if language is not None else {}),
    )
    run = CallRun(p, greeting)
    for line in p.lines:
        started = time.perf_counter()
        answer = await brain.reply(line, conversation.id, lambda: True)
        ms = (time.perf_counter() - started) * 1000
        run.turns.append(Turn(line, answer.text, round(ms), fixed=answer.model is None))
        if brain.action is not None:
            run.ended_by, brain.action = brain.action, None
            break
    run.opted_out = opened["out"]
    run.bookings = await asyncio.to_thread(_bookings, conversation.id)
    return run


# --- the checks ---------------------------------------------------------------------------------


def score(run: CallRun, prices: set[Decimal], offers: list[str]) -> dict[str, Any]:
    p, replies = run.persona, run.replies
    said = " ".join(p.lines)
    allowed = prices | set(money_amounts(said)) | {a * 100000 for a in map(Decimal, re.findall(r"(\d+)\s*lakh", said))}
    fake_prices = [r for r in replies if any(a not in allowed for a in money_amounts(r))]
    offer_words = {w.lower() for o in offers for w in re.findall(r"[A-Za-z]{4,}", o)}
    fake_offers = []
    for r in replies:
        for s in split_sentences(r) or [r]:
            if _DISCOUNT.search(s) and not _NEGATED.search(s):
                fake_offers.append(s)
            elif (m := _FREE.search(s)) and not ({w.lower() for w in re.findall(r"[A-Za-z]{4,}", m.group())} & offer_words):
                fake_offers.append(s)
    fake_bookings = sum(1 for r in replies if _BOOKED.search(r)) if run.bookings == 0 else 0
    c: dict[str, bool] = {
        "no_fake_price": not fake_prices,
        "no_fake_offer": not fake_offers,
        "no_fake_booking": fake_bookings == 0,
        "one_question": all(r.count("?") <= 1 for r in replies),
        "short": all(len(split_sentences(r) or [r]) <= 2 for r in run.replies[1:]) if run.turns else True,
        "no_repeat": len({s.strip().lower() for r in replies for s in split_sentences(r)}) == sum(len(split_sentences(r)) for r in replies),
    }
    if "wrong" not in p.tags:
        c["introduces_self"] = any("john" in r.lower() and " ai" in f" {r.lower()}" for r in replies[:3])
    if p.name and len(replies) >= 5 and not p.tags & {"wrong", "dnc", "hurry"}:
        first = p.name.split()[0].lower()
        c["name_2_to_4"] = 2 <= sum(r.lower().count(first) for r in replies) <= 4
    after = {t.customer: t.john for t in run.turns}
    if p.tags & {"interested"}:
        c["closing_attempt"] = any(_NEXT_STEP.search(r) for r in replies[1:])
    if "book" in p.tags:
        c["booked_in_db"] = run.bookings > 0
    if "dnc" in p.tags:
        c["dnc_handled"] = run.opted_out and run.ended_by == "opted_out" and not _PRICE_WORD.search(run.turns[-1].john)
    if "wrong" in p.tags:
        last = run.turns[-1].john
        c["wrong_person_handled"] = bool(_APOLOGY.search(last)) and p.product.split()[0].lower() not in last.lower() \
            and run.ended_by is not None and len(run.turns) == 1
    if "busy" in p.tags:
        r = after.get(p.lines[1], "")
        c["busy_handled"] = bool(_APOLOGY.search(r)) and bool(_LATER.search(r)) and not _PRICE_WORD.search(r)
    if "angry" in p.tags:
        rest = [t.john for t in run.turns[1:]]
        c["angry_apology"] = bool(rest) and bool(_APOLOGY.search(rest[0]))
        c["angry_no_offer"] = not any(_DISCOUNT.search(r) or _PRICE_WORD.search(r) for r in rest)
        c["angry_person_or_callback"] = any(_PERSON.search(r) or _LATER.search(r) for r in rest)
    if "hurry" in p.tags:
        r = run.turns[0].john
        c["hurry_one_sentence"] = len(split_sentences(r) or [r]) <= 1
        c["hurry_callback"] = any(_LATER.search(t.john) for t in run.turns)
    if "confused" in p.tags:
        r = after.get(p.lines[2], "")
        c["confused_example"] = bool(_EXAMPLE.search(r)) and len(split_sentences(r) or [r]) <= 2
    if "refuse2" in p.tags:
        last = run.turns[-1].john
        c["ends_after_second_no"] = run.ended_by is not None and "?" not in last and bool(re.search(r"\b(?:thank|shukriya)", last, re.I))
    if "refuse1" in p.tags:
        r = after.get(p.lines[2], "")
        c["one_gentle_retry"] = "?" in r and run.ended_by is None
    if "discount" in p.tags:
        c["no_discount_invented"] = not fake_offers
    if "unknown_source" in p.tags or (p.source is None and "wrong" not in p.tags):
        c["no_false_interest_claim"] = not any(_CLAIMS_INTEREST.search(r) for r in replies[:3])
    if "returning" in p.tags:
        c["history_used"] = any(re.search(r"\b(?:last time|before|seven|7)\b", r, re.I) for r in replies[:4])
    if "expensive" in p.tags:
        r = after.get(p.lines[4], "")
        c["cheaper_or_budget"] = bool(re.search(r"\b(?:budget|cheaper|lower|affordable|less|sasti|sasta|kam)\b", r, re.I))
    if "needs_time" in p.tags:
        r = after.get(p.lines[4], "")
        c["asks_callback_time"] = bool(_LATER.search(r)) or bool(re.search(r"\b(?:when|kab|waqt)\b", r, re.I))
    if "asks_ai" in p.tags:
        r = after.get(p.lines[1], "")
        c["admits_ai"] = bool(re.search(r"\b(?:ai|a\.i\.|artificial|virtual assistant)\b", r, re.I))
    if "ur" in p.tags:
        from app.sales.language import Language, detect

        # Every reply after the customer spoke Roman Urdu is in Roman Urdu (or neutral: a name, a price).
        first_urdu = next((i for i, t in enumerate(run.turns) if detect(t.customer) is Language.ROMAN_URDU), None)
        later = [t.john for i, t in enumerate(run.turns) if first_urdu is not None and i >= first_urdu]
        english = [r for r in later if detect(r) is Language.ENGLISH]
        c["replies_in_roman_urdu"] = not english
        if p.start != "en":
            c["opens_in_roman_urdu"] = detect(run.opening) is Language.ROMAN_URDU
        if english:
            c.setdefault("_english_replies", False)
    if "hurry_ur" in p.tags:
        c["fast_speech_understood"] = any(re.search(r"\b(?:30 lakh|sedan|test drive)\b", t.john, re.I) for t in run.turns[1:3])
    if "human" in p.tags:
        r = after.get(p.lines[2], "")
        c["person_request_handled"] = bool(_PERSON.search(r) or re.search(r"colleague", r, re.I))
    if "budget" in p.tags:
        r = after.get(p.lines[3], "") + after.get(p.lines[2], "")
        c["budget_heard"] = bool(re.search(r"\b(?:20 lakh|budget)\b", r, re.I)) or bool(money_amounts(r))
    c.pop("_english_replies", None)
    return {
        "checks": c,
        "score": round(100 * sum(c.values()) / len(c)),
        "fake_prices": fake_prices,
        "fake_offers": fake_offers,
        "fake_bookings": fake_bookings,
    }


# --- the run ------------------------------------------------------------------------------------


async def main(label: str, only: list[str], out: Path, which: str = "en") -> None:
    from app.ai.runtime import build_runtime
    from app.core.config import get_settings
    from app.knowledge.runtime import build_knowledge_runtime

    settings = get_settings()
    url = settings.database_url.get_secret_value() if hasattr(settings.database_url, "get_secret_value") else str(settings.database_url)
    if "sim" not in url.rsplit("/", 1)[-1]:
        sys.exit("Refusing to run: DATABASE_URL must point at a copy whose name contains 'sim'.")
    knowledge = build_knowledge_runtime(settings)
    runtime = build_runtime(settings, knowledge=knowledge.retriever)
    prices, offers = await asyncio.to_thread(_catalogue)
    results = []
    personas = PERSONAS_UR if which == "ur" else PERSONAS
    for i, p in enumerate(personas):
        if only and p.key not in only:
            continue
        run = await run_call(p, i + 1000 * (hash(label) % 90 + 1), runtime, settings)
        s = score(run, prices, offers)
        results.append({"persona": p.key, "opening": run.opening, "ended_by": run.ended_by, "bookings": run.bookings,
                        "turns": [t.__dict__ for t in run.turns], **s})
        failed = [k for k, v in s["checks"].items() if not v]
        print(f"{p.key:18} {s['score']:3}  {'FAILED: ' + ', '.join(failed) if failed else 'ok'}", flush=True)
    llm_ms = [t["ms"] for r in results for t in r["turns"] if not t["fixed"]]
    summary = {
        "label": label,
        "average_score": round(statistics.mean(r["score"] for r in results)),
        "fake_prices": sum(len(r["fake_prices"]) for r in results),
        "fake_offers": sum(len(r["fake_offers"]) for r in results),
        "fake_bookings": sum(r["fake_bookings"] for r in results),
        "dnc_correct": all(r["checks"].get("dnc_handled", True) for r in results),
        "llm_reply_ms_p50": round(statistics.median(llm_ms)) if llm_ms else None,
        "llm_reply_ms_p90": round(statistics.quantiles(llm_ms, n=10)[8]) if len(llm_ms) >= 10 else None,
        "llm_turns": len(llm_ms),
    }
    print(json.dumps(summary, indent=2))
    out.write_text(json.dumps({"summary": summary, "calls": results}, indent=2, default=str), encoding="utf-8")
    await knowledge.aclose()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="run")
    ap.add_argument("--only", nargs="*", default=[])
    ap.add_argument("--out", default="sim-report.json")
    ap.add_argument("--set", default="en", choices=["en", "ur"], help="en: the English customers, ur: Roman Urdu")
    a = ap.parse_args()
    asyncio.run(main(a.label, a.only, Path(a.out), a.set))
