"""The start of an outbound sales call: fixed sentences, never written by the model.

    John: Hello, am I speaking with Ali Raza?
    Ali:  Yes, speaking.
    John: Hi Ali, this is John, an AI assistant from SK Company. We're a car dealership in
          Lahore. You recently asked us about the Breeze. Is this a good time to talk?

The reason for the call comes from the lead's real source; without a known source it never
claims that the customer showed interest. A wrong person hears an apology and nothing about
the lead. A busy customer is asked for a better time. Everything after this is the sales
conversation, which gets what was learned here (the confirmed name, earlier calls) as context.

Before the call, `load_profile` reads the CRM: the customer's name, the lead's source and
product, what they told us on earlier calls, their budget and a follow-up still open."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

from app.sales import signals
from app.sales.language import Language, detect, understood

SourceKind = Literal["inquiry", "returning", "unknown"]

# The lead asked us: a form, an inquiry, a message, an ad they answered.
_INQUIRY = re.compile(
    r"\b(?:form|inquir\w*|enquir\w*|website|web|online|landing|ads?|advert\w*|facebook|instagram|whatsapp|"
    r"request\w*|contact\w*|asked|called us|messaged|sign[- ]?up|registered|quote|lead form|referr\w*)\b",
    re.IGNORECASE,
)
# The lead is a customer already: bought or visited before.
_RETURNING = re.compile(
    r"\b(?:existing|returning|repeat|walk[- ]?in|visit\w*|old customer|previous customer|past customer|bought|purchased)\b",
    re.IGNORECASE,
)


def source_kind(source: str | None, *, bought: bool = False) -> SourceKind:
    """Only what the records say: anything unclear is 'unknown', which claims nothing."""
    if bought or (source and _RETURNING.search(source)):
        return "returning"
    if source and _INQUIRY.search(source):
        return "inquiry"
    return "unknown"


@dataclass(frozen=True)
class CallerProfile:
    """What the CRM knows before the call."""

    name: str | None = None
    source: SourceKind = "unknown"
    product: str | None = None  # the product of the lead
    topic: str | None = None  # what it is, in words: "cars", "laptops"
    needs: list[str] = field(default_factory=list)  # their own words on earlier calls
    budget: str | None = None  # spoken, as they said it
    follow_up: str | None = None  # a follow-up still open
    lead_id: uuid.UUID | None = None
    customer_id: uuid.UUID | None = None

    @property
    def first_name(self) -> str | None:
        return self.name.split()[0] if self.name and self.name.split() else None

    @property
    def has_history(self) -> bool:
        return bool(self.needs)


def _topic(category: str | None, product: str | None) -> str | None:
    if category:
        c = category.strip().lower()
        if c.endswith("subscription"):
            c = c.rsplit(" ", 1)[0]
        return c if c.endswith("s") or c.endswith("software") else f"{c}s"
    return product


def load_profile(*, lead_id: uuid.UUID | None, number: str | None = None) -> CallerProfile:
    """The profile for a call to this lead (or number). Never fails a call: errors give an empty profile."""
    from sqlalchemy import select

    from app.database.session import get_sessionmaker
    from app.knowledge.facts import spoken_money
    from app.models.crm import Customer, FollowUp, FollowUpStatus
    from app.models.product import Product
    from app.models.sales import Lead, OutcomeType, SalesOutcome

    try:
        with get_sessionmaker()() as db:
            lead = db.get(Lead, lead_id) if lead_id else None
            if lead is None and number:
                lead = db.scalars(select(Lead).where(Lead.phone_number == number)).first()
            if lead is None:
                return CallerProfile()
            customer = db.get(Customer, lead.customer_id) if lead.customer_id else None
            product = db.get(Product, lead.product_id) if lead.product_id else None
            bought = db.scalars(
                select(SalesOutcome.id).where(SalesOutcome.lead_id == lead.id, SalesOutcome.type == OutcomeType.PURCHASE)
            ).first() is not None
            follow_up = None
            if customer is not None:
                pending = db.scalars(
                    select(FollowUp).where(FollowUp.customer_id == customer.id, FollowUp.status == FollowUpStatus.PENDING)
                    .order_by(FollowUp.due_at)
                ).first()
                follow_up = (pending.notes or pending.kind.value)[:200] if pending else None
            needs = [
                str(r.get("text") or r.get("quote") or "").strip()
                for r in (lead.requirements or [])
                if not r.get("replaced") and (r.get("text") or r.get("quote"))
            ][-3:]
            budget = None
            if lead.budget_amount is not None:
                budget = spoken_money(lead.budget_amount, lead.budget_currency) or f"{lead.budget_amount:,.0f}"
            name = (customer.full_name if customer and customer.full_name else lead.name) or None
            return CallerProfile(
                name=name.strip() if name and name.strip() else None,
                source=source_kind((customer.source if customer else None) or lead.source, bought=bought),
                product=lead.product_name or (product.name if product else None),
                topic=_topic(product.category if product else None, lead.product_name),
                needs=needs,
                budget=budget,
                follow_up=follow_up,
                lead_id=lead.id,
                customer_id=customer.id if customer else None,
            )
    except Exception:  # noqa: BLE001 - a call without the profile is still a good call
        from app.core.logging import get_logger

        get_logger("app.telephony").exception("The caller profile could not be read")
        return CallerProfile()


@dataclass(frozen=True)
class OpeningTexts:
    assistant: str
    company: str
    business: str = ""  # "car dealership in Lahore"; empty: not said
    assistant_urdu: str = ""  # the name in Urdu ("Ali"); empty: `assistant`

    @classmethod
    def from_settings(cls, settings: Any) -> OpeningTexts:
        return cls(
            assistant=settings.ai_assistant_name.strip() or "the assistant",
            company=settings.ai_company_name.strip() or "our company",
            business=getattr(settings, "ai_business_description", "").strip().rstrip("."),
            assistant_urdu=getattr(settings, "ai_assistant_name_urdu", "").strip(),
        )


@dataclass
class OpeningStep:
    reply: str
    step: str  # what was said: intro, ask_name, wrong_person, busy, still_looking
    action: str | None = None  # "wrong_person": end the call after the reply


# "Yes", "speaking", "this is he", "that's me", "Ali here".
_IS_ME = re.compile(
    r"^(?:yes|yeah|yep|yup|ji|haan|han|speaking|correct|right|sure|that's me|this is (?:he|she|him|her|me)|it's me|"
    r"(?:yes,? )?(?:this|it) is \w+|\w+ (?:here|speaking))\b",
    re.IGNORECASE,
)
_NOT_ME = re.compile(
    r"\bwrong (?:number|person)\b|\bno one (?:called|named|by)\b|\bnobody (?:called|named|by)\b|\bthere(?:'s| is) no \w+"
    r"|\b(?:not|isn't|is not) (?:here|available|home|in)\b|\byou have the wrong\b|\bno,? (?:this is|i'm|i am) (?!\w+ speaking)"
    r"|\bdon't know (?:any|anyone|who)\b|\bnever heard of\b",
    re.IGNORECASE,
)
_WHO = re.compile(r"\b(?:who(?:'s| is| are)? (?:this|calling|you)|who'?s speaking|what(?:'s| is) (?:this|it) (?:about|regarding)|why are you calling)\b", re.IGNORECASE)
_BUSY = re.compile(
    r"\b(?:busy|in a meeting|driving|at work|in class|can'?t talk|cannot talk|not a good time|bad time|not now|"
    r"call (?:me )?(?:back |again )?later|another time|some other time|later please)\b",
    re.IGNORECASE,
)
_HURRIED = re.compile(r"\b(?:quick(?:ly)?|hurry|in a rush|make it (?:quick|fast|short)|be quick|short of time|no time)\b", re.IGNORECASE)


# "Hello?", "Hi", "Assalam o Alaikum": nothing said yet but a greeting.
_ONLY_GREETING = re.compile(r"^\W*(?:(?:yes|ok|okay)\W+)?(?:hello|hallo|hi|hey)(?:\W+(?:hello|hi|there))*\W*$", re.IGNORECASE)

_FIRST_PERSON = re.compile(r"^(?:i|we)(?:'m| am| are)? (?:need|want|would like|am looking for|are looking for|looking for)\s+|^(?:need|want|looking for)\s+", re.I)


def as_mentioned(need: str) -> str:
    """'I need a family car' -> 'a family car': said back to the customer."""
    text = need.strip().rstrip(".!")
    return _FIRST_PERSON.sub("", text) or text


def is_busy(text: str) -> bool:
    return bool(_BUSY.search(understood(text)))


class CallOpening:
    """The fixed start of an outbound call, one customer reply at a time."""

    def __init__(
        self, profile: CallerProfile, texts: OpeningTexts, *, purpose: str | None = None, recorded: bool = False,
        language: Language = Language.ENGLISH,
    ) -> None:
        self.profile = profile
        self.texts = texts
        self.purpose = purpose
        self.recorded = recorded
        # The language John speaks: the call's start language, then the customer's (see `_follow`).
        self.start_language = language
        self.language = language
        # The name John gives, fixed the first time he says it: "Ali" in Urdu, "John" in English.
        self.name: str | None = None
        self.state: Literal["confirm_name", "good_time", "history", "done"] = "confirm_name" if profile.name else "good_time"
        self.name_confirmed = False
        self._retries = 0

    @property
    def done(self) -> bool:
        return self.state == "done"

    @property
    def urdu(self) -> bool:
        return self.language is not Language.ENGLISH

    def snapshot(self) -> tuple[str, bool, int, Language]:
        return self.state, self.name_confirmed, self._retries, self.language

    def restore(self, snap: tuple[str, bool, int, Language]) -> None:
        self.state, self.name_confirmed, self._retries, self.language = snap  # type: ignore[assignment]

    def _follow(self, text: str) -> None:
        """Answer in the customer's language: Roman Urdu at once, back to English only on a call
        that started in English."""
        said = detect(text)
        if said in (Language.ROMAN_URDU, Language.URDU):
            self.language = Language.ROMAN_URDU
        elif said is Language.ENGLISH and self.start_language is Language.ENGLISH:
            self.language = Language.ENGLISH

    # --- what John says --------------------------------------------------------------------

    def assistant(self) -> str:
        """The name John gives: the Urdu name when he first says it in Urdu, then the same name
        for the rest of the call (a name that changed halfway would confuse the customer)."""
        if self.name is None:
            self.name = (self.texts.assistant_urdu if self.urdu else "") or self.texts.assistant
        return self.name

    def contact_reason(self) -> str:
        p = self.profile
        about = p.topic or p.product or "our products"
        if self.urdu:
            about = p.topic or p.product or "hamari products"
            if p.source == "inquiry":
                return f"Aap ne haal hi mein humse {about} ke baare mein poocha tha."
            if p.source == "returning":
                return "Aap pehle bhi humse rabta kar chuke hain."
            return f"Main {about} ke silsile mein call kar raha hoon."
        if p.source == "inquiry":
            return f"You recently asked us about {about}."
        if p.source == "returning":
            return "You've visited us before."
        return f"I'm calling to ask if you're interested in {about}."

    def introduction(self, *, greet_by_name: bool) -> str:
        t = self.texts
        if self.urdu:
            hello = f"Assalam o Alaikum {self.profile.first_name}," if greet_by_name and self.profile.first_name else "Assalam o Alaikum,"
            # Short on the phone: who (an AI), why, the way out, one question. The business
            # description is in English in the settings, so it is left to the conversation.
            parts = [f"{hello} main {t.company} se {self.assistant()} hoon, AI assistant.", self.contact_reason()]
            if self.recorded:
                parts.append("Yeh call record ho rahi hai.")
            parts.append("Calls na chahein to bata dijiye. Kya abhi baat ho sakti hai?")
            return " ".join(parts)
        hello = f"Hi {self.profile.first_name}, this is" if greet_by_name and self.profile.first_name else "Hello, this is"
        parts = [f"{hello} {self.assistant()}, an AI assistant from {t.company}."]
        if t.business:
            parts.append(f"We're a {t.business}.")
        parts.append(self.contact_reason())
        if self.recorded:
            parts.append("This call is recorded.")
        parts.append("If you'd rather not get these calls, just tell me. Is this a good time to talk?")
        return " ".join(parts)

    def first_line(self) -> str:
        """Said when the customer picks up."""
        if self.profile.name:
            if self.urdu:
                return f"Assalam o Alaikum! Kya meri baat {self.profile.name} se ho rahi hai?"
            return f"Hello, am I speaking with {self.profile.name}?"
        return self.introduction(greet_by_name=False)

    def _who(self) -> str:
        if self.urdu:
            return f"Main {self.assistant()} hoon, {self.texts.company} ka AI assistant."
        return f"This is {self.assistant()}, an AI assistant from {self.texts.company}."

    def quick_introduction(self) -> str:
        """For a customer in a hurry: who we are and why, in two short sentences."""
        p = self.profile
        about = p.topic or p.product or "our products"
        hello = f"Thanks, {p.first_name}. " if p.first_name else ""
        if self.urdu:
            hello = f"Shukriya, {p.first_name}. " if p.first_name else ""
            about = p.topic or p.product or "hamari products"
            if p.source == "inquiry":
                ask = f"Aap ne {about} ke baare mein poocha tha: kya abhi mukhtasar details bata doon, ya baad mein call kar loon?"
            else:
                ask = f"Kya abhi {about} ke baare mein mukhtasar baat kar loon, ya baad mein call karoon?"
            return f"{hello}{self._who()} {ask}"
        if p.source == "inquiry":
            ask = f"You asked us about {about}: would you like the key details now, or a call back later?"
        else:
            ask = f"Would you like a quick word about {about} now, or a call back later?"
        return f"{hello}{self._who()} {ask}"

    def _again(self) -> str:
        """After a bare "Hello?": who we are and why in two short sentences, in new words, so
        nothing is said twice."""
        t, p = self.texts, self.profile
        if self.urdu:
            about = p.topic or p.product or "hamari products"
            return (f"Maaf kijiye, shayad awaaz saaf nahi aayi. Main {t.company} se {self.assistant()} bol raha hoon, AI assistant, "
                    f"{about} ke silsile mein: kya abhi baat ho sakti hai?")
        about = p.topic or p.product or "our products"
        return f"Sorry if the line was unclear. It's {self.assistant()} from {t.company}, an AI assistant, calling about {about}: is now a good time?"

    def busy_line(self) -> str:
        if self.urdu:
            return "Maaf kijiye, aap masroof hain. Hum aap ko kis waqt dobara call karein?"
        return "I'm sorry to catch you at a busy time. When would be a better time for us to call you back?"

    def history_line(self) -> str | None:
        if not self.profile.has_history:
            return None
        if self.urdu:
            return f"Bohat acha. Pichli dafa aap ne {as_mentioned(self.profile.needs[-1])} ka zikr kiya tha. Kya aap ab bhi dekh rahe hain?"
        return f"Great. Last time you mentioned {as_mentioned(self.profile.needs[-1])}. Are you still looking?"

    # --- the customer's answer ---------------------------------------------------------------

    def handle(self, text: str) -> OpeningStep | None:
        """The fixed reply to this, or None: the sales conversation answers it."""
        said = understood(text)
        self._follow(text)
        if self.state == "confirm_name":
            if _NOT_ME.search(said) or (signals.short_no(said) and not _IS_ME.search(said)):
                self.state = "done"
                if self.urdu:
                    return OpeningStep("Maaf kijiye, zehmat ki. Main apna record theek kar deta hoon. Khuda hafiz.",
                                       "wrong_person", "wrong_person")
                return OpeningStep("I'm sorry for the trouble. I'll update our records. Have a good day.", "wrong_person", "wrong_person")
            if _WHO.search(said) and not _IS_ME.search(said):
                # Say who we are, but nothing about the lead until it is the right person.
                ask = (f"Kya meri baat {self.profile.name} se ho rahi hai?" if self.urdu
                       else f"Am I speaking with {self.profile.name}?")
                return OpeningStep(f"{self._who()} {ask}", "ask_name")
            if is_busy(said):
                # Nothing about the lead yet, but who we are and that we are an AI.
                self.name_confirmed, self.state = True, "done"
                return OpeningStep(f"{self._who()} {self.busy_line()}", "busy")
            if _HURRIED.search(said):
                self.name_confirmed, self.state = bool(_IS_ME.search(said)), "done"
                return OpeningStep(self.quick_introduction(), "intro_quick")
            # "Yes", or they simply start talking: introduce ourselves (the AI notice comes first).
            if _IS_ME.search(said) or self._retries >= 1 or len(said.split()) > 3:
                self.name_confirmed = bool(_IS_ME.search(said))
                self.state = "good_time"
                return OpeningStep(self.introduction(greet_by_name=self.name_confirmed), "intro")
            self._retries += 1
            if self.urdu:
                return OpeningStep(f"Maaf kijiye, kya meri baat {self.profile.name} se ho rahi hai?", "ask_name")
            return OpeningStep(f"Sorry, am I speaking with {self.profile.name}?", "ask_name")
        if self.state == "good_time":
            if _ONLY_GREETING.match(said) and self._retries < 2:
                # A bare "Hello?" (the line may have been unclear): who we are and why, once more, briefly.
                self._retries += 2
                return OpeningStep(self._again(), "intro_again")
            self.state = "done"
            if is_busy(said) or signals.short_no(said):
                return OpeningStep(self.busy_line(), "busy")
            if signals.says_yes(said) or re.search(r"\b(?:go ahead|fine|okay|ok|sure|it's fine|good time|i have)\b", said, re.I):
                if (line := self.history_line()) is not None:
                    return OpeningStep(line, "still_looking")
            return None  # a question or anything else: the sales conversation takes over
        return None


def profile_context(profile: CallerProfile | None, opening: CallOpening | None) -> list[str]:
    """Lines for the model's call context: only what the CRM really says."""
    if profile is None:
        return []
    lines: list[str] = []
    if opening is not None and opening.name and opening.name != opening.texts.assistant:
        lines.append(f"- In this call your name is {opening.name}: you introduced yourself so. Keep it.")
    if opening is not None and opening.texts.business:
        lines.append(f"- Your company is a {opening.texts.business}.")
    if profile.first_name and (opening is None or opening.name_confirmed or opening.state == "confirm_name"):
        lines.append(f"- The customer's name is {profile.first_name}. Use it at most two more times in the whole call "
                     "(for example when you thank them), never in every reply.")
    elif not profile.name:
        lines.append("- You do not know the customer's name. Ask for it once, politely, when it fits.")
    if profile.source == "unknown":
        lines.append("- The customer did not ask us to call. Never say that they asked about, or were interested in, anything.")
    elif profile.source == "inquiry":
        lines.append(f"- They recently asked us about {profile.topic or profile.product or 'our products'}.")
    else:
        lines.append("- They are an existing customer.")
    if profile.needs:
        said = "; ".join(f'"{n}"' for n in profile.needs)
        lines.append(f"- On an earlier call they said: {said}. Do not ask about this again; check if it still holds.")
    if profile.budget:
        lines.append(f"- On an earlier call they gave a budget of {profile.budget}. This is not the price of anything.")
    if profile.follow_up:
        lines.append(f"- A follow-up for them is still open: {profile.follow_up}")
    return lines


def note_wrong_person(lead_id: uuid.UUID) -> None:
    """The lead's number reached someone else: noted on the lead, for a person to check."""
    from datetime import UTC, datetime

    from app.database.session import get_sessionmaker
    from app.models.sales import Lead

    with get_sessionmaker()() as db:
        lead = db.get(Lead, lead_id)
        if lead is None:
            return
        line = f"Wrong person: the number reached someone else on {datetime.now(UTC):%Y-%m-%d}."
        lead.notes = f"{lead.notes}\n{line}" if lead.notes else line
        db.commit()
