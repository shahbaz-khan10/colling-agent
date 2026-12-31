"""Sales intelligence inside the conversation.

Before a reply: read the conversation, find fitting products, and give the model
short guidance. After it was stored: update the lead. Nothing here may break a
conversation: on any error the AI simply answers as it did before Phase 7."""

from __future__ import annotations

import asyncio
import re
import uuid
import weakref
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from app.ai.knowledge import KnowledgeSnippet
from app.core.logging import get_logger
from app.ai.safety import money_amounts, split_sentences
from app.knowledge.facts import FactSheet, money, spoken_money
from app.sales import signals
from app.sales.advisor import Advice, SalesAdvisor
from app.sales.language import Language, conversation_language, understood
from app.sales.closing import CLAIMS_BOOKING, FAILED, FAILED_UR, ClosingConfig, next_step, read_closing
from app.sales.strategies import Strategies, Strategy
from app.sales.mood import ADVICE as MOOD_ADVICE
from app.sales.mood import Mood
from app.sales.mood import detect as detect_mood
from app.sales.playbook import Objection, Playbook, Stage
from app.sales.scoring import ProductFit, Score, score
from app.sales.state import Evidence, MessageLike, NameFinder, SalesState, as_pending, next_stage, persuading, read, refusals
from app.sales.store import AssessmentData, SalesStore

logger = get_logger("app.sales")

# "I will not call you again" is true only once the number is blocked, which only the customer's request does.
_NO_MORE_CALLS = re.compile(
    r"\b(?:won'?t|will not|will never|never|not going to|no longer)\s+(?:\w+\s+)?(?:call|contact|bother|phone|ring)"
    r"|\b(?:stop|quit)\s+(?:calling|contacting|bothering)\b|\bremove (?:you|your number)\b"
    r"|\b(?:dobara|aainda|phir\s+kabhi|kabhi)\b[^.?!]{0,15}\b(?:call|phone|tang|pareshan)\b[^.?!]{0,10}\bnahi\b"
    r"|\bnumber\s+(?:hata|nikal)\s+(?:diya|denge|dunga|doonga)\b",
    re.IGNORECASE,
)
# The greeting already says it is an AI; saying it again sounds robotic unless the customer asks.
_SAYS_AI = re.compile(
    r"\b(?:i am|i'm|as|i'm just|i am just)\s+(?:only\s+)?(?:an?\s+)?(?:\w+\s+){0,2}"
    r"(?:ai|a\.i\.|artificial intelligence|automated (?:system|assistant)|virtual assistant|bot|robot|computer program)\b"
    r"|\bnot a (?:real )?(?:human|person)\b"
    r"|\bmain\b[^.?!]{0,20}\b(?:ai|a\.i\.|robot|bot)\b[^.?!]{0,20}\bhoon\b",
    re.IGNORECASE,
)
_CAMPAIGN_STRATEGY = re.compile(r"Campaign sales strategy: ([a-z0-9_]{2,40})")
_CALL_LANGUAGE = re.compile(r"Call language: (en|roman_ur)\b")
_ASKS_WHO = re.compile(
    r"\b(?:human|robot|bot|real person|machine|computer|recording|recorded|ai|a\.i\.|artificial|automated|who (?:is|are) (?:this|you))\b",
    re.IGNORECASE,
)

HUMAN_REPLY = (
    "Of course. I've noted that you'd like to speak with a person, and I won't go on with sales questions. "
    "Is there anything I should note for them?"
)
OFFER_RULE = ("- Mention an offer only if the catalogue lists it. Without one, never talk about discounts; "
              "if asked, say you will check with the team.")
GOODBYE = "I completely understand. Thank you for your time, and have a wonderful day."
# The same fixed words in Roman Urdu, for a customer who speaks it.
HUMAN_REPLY_UR = (
    "Ji bilkul. Maine note kar liya hai ke aap kisi insaan se baat karna chahte hain, ab main sales ki baat nahi karunga. "
    "Kya unke liye koi baat note kar loon?"
)
GOODBYE_UR = "Main bilkul samajhta hoon. Aap ke waqt ka bohat shukriya, aap ka din acha guzre."
LANGUAGE_RULE = {
    Language.ROMAN_URDU: (
        "- Language: the customer speaks Roman Urdu. Reply only in simple, everyday Roman Urdu (Urdu in English letters), "
        "the way a polite Pakistani salesperson talks on the phone, for example: \"Bilkul! Aap ka budget kitna hai?\" "
        "Keep product names and numbers as they are and say prices in rupees (lakh, hazar). "
        "No Hindi words (say lafz, not shabd; shukriya, not dhanyavaad; sawal, not prashn; madad, not sahayata; "
        "waqt, not samay; maloomat, not jankari), no Urdu script, no word-for-word English translations."
    ),
    Language.URDU: (
        "- Language: the customer speaks Urdu. Reply only in simple, everyday Roman Urdu (Urdu in English letters), "
        "for example: \"Bilkul! Aap ka budget kitna hai?\" Keep product names and numbers as they are. "
        "No Urdu script, no Hindi words (say lafz, not shabd; shukriya, not dhanyavaad; madad, not sahayata)."
    ),
}


def human_reply(language: Language) -> str:
    return HUMAN_REPLY if language is Language.ENGLISH else HUMAN_REPLY_UR


def goodbye_words(language: Language) -> str:
    return GOODBYE if language is Language.ENGLISH else GOODBYE_UR

# The six stages of a call, as the prompt names them; the sales stage decides which one it is.
CALL_STAGES = {
    Stage.GREETING: "opening",
    Stage.DISCOVER_NEEDS: "discovery",
    Stage.UNDERSTAND_BUDGET: "discovery",
    Stage.PRESENT_PRODUCTS: "offer",
    Stage.EXPLAIN_BENEFITS: "offer",
    Stage.HANDLE_OBJECTION: "objection",
    Stage.CONFIRM_INTEREST: "closing",
    Stage.NEXT_STEP: "closing",
    Stage.DECLINED: "goodbye",
    Stage.HUMAN_HANDOFF: "goodbye",
}


_SELLING = re.compile(r"\b(?:offer|discount|deal|priced at|costs?|available for|test drive|special|save)\b", re.I)
_NOTHING_ELSE = re.compile(r"\b(?:that'?s all|nothing else|no,? thanks?|thank you|thanks|that'?s fine|all good|bye)\b", re.I)
NAME_LIMIT = 3  # the customer's name in a whole call, greeting included
_NAME_IN_CONTEXT = re.compile(r"The customer's name is ([^\W\d_][\w'-]*)\.")


def without_name(sentence: str, name: str) -> str | None:
    """'I understand, Ali.' -> 'I understand.'; 'Ali, it has ...' -> 'It has ...'."""
    n = re.escape(name)
    out = re.sub(rf"^\s*(?:(?:hi|hello|thanks|thank you|okay|ok|great|sure)\s+)?{n}\s*[,!.]\s*", "", sentence, flags=re.I)
    out = re.sub(rf",\s*{n}\b", "", out, flags=re.I)
    out = re.sub(rf"\s+{n}\b", "", out, flags=re.I)
    out = re.sub(rf"\b{n}\b\s*,?\s*", "", out, flags=re.I).strip()
    if len(out) < 3:
        return None
    return out[0].upper() + out[1:]


def _norm(sentence: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", sentence.lower().replace("’", "'")).strip()


def said_before(history: Sequence[MessageLike]) -> frozenset[str]:
    """Every sentence the assistant already said, so none is said twice."""
    out: set[str] = set()
    for m in history:
        if str(getattr(m, "role", "")).endswith(("assistant", "ASSISTANT")):
            out.update(n for x in split_sentences(m.content or "") if len(n := _norm(x)) > 12)
    return frozenset(out)


_TOPIC_WORDS = {"needs": "what they need it for", "budget": "their budget", "timeline": "when they need it"}


class FeatureCheck:
    """Catches a feature of one product being credited to another: a word that another
    product's sheet has and this product's sheet does not. It only knows the products that
    were discussed or are in the prompt, and leaves sentences about two products alone."""

    _WORD = re.compile(r"[a-z][a-z0-9]{3,}")
    _COMMON = frozenset(
        """with that this they their them have has from your made over more also work works well help helps keep keeps stay fits
        good great best look using used when while price priced stock offer offers current currently product products feature
        features description specifications limitations listed available category during than only just units confirmed updated
        hours battery simple designed perfect ideal which what will would about into each very most make makes like need needs
        want wants customer option better comfortable quality""".split()
    )
    # "has no ear hooks", "doesn't have the ear hooks": the negation comes just before.
    _NEGATED = re.compile(r"\b(?:not|no|never|without|lacks?|unlike|isn't|aren't|doesn't|don't|nahi|nahin|bina|baghair)\b(?:\W+\w+){0,5}\W*$", re.I)

    def __init__(self, sheets: Sequence[FactSheet], find: NameFinder, customer: str) -> None:
        """`customer`: everything the customer said."""
        self._facts = {s.product_id: s for s in sheets}
        self._find = find
        self._about: str | None = None
        self._said = self._stems(customer)
        self._sheets = {pid: self._stems(s.text) for pid, s in self._facts.items()}

    @staticmethod
    def _stem(word: str) -> str:
        return re.sub(r"(?:ing|ed|es|s|e)$", "", word)

    def _stems(self, text: str) -> set[str]:
        return {self._stem(w) for w in self._WORD.findall(text.lower()) if w not in self._COMMON}

    def truth(self, sentence: str) -> str | None:
        """The correct part of the wrong sentence: its price, from the catalogue."""
        sheet = self._facts.get(self._about or "")
        if sheet is None or sheet.price is None or not money_amounts(sentence):
            return None
        said = spoken_money(sheet.price, sheet.currency) or money(sheet.price, sheet.currency)
        return f"The price of the {sheet.name} is {said}."

    _SEATS = re.compile(r"\b(\d{1,2}|two|three|four|five|six|seven|eight|nine)[\s-]*(?:seats?|seater)\b", re.I)
    _SEATS_LISTED = re.compile(r"\bseats?\W{1,3}(\d{1,2})\b", re.I)
    _NUMBERS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9}

    def _seat_counts(self, text: str) -> set[int]:
        found = {int(n) if n.isdigit() else self._NUMBERS[n.lower()] for n in self._SEATS.findall(text)}
        return found | {int(n) for n in self._SEATS_LISTED.findall(text)}

    # How long a battery lasts, in other words ("30 hours on a single charge"): not a feature.
    _BATTERY_LIFE = re.compile(r"\b(?:on\s+)?(?:a\s+)?(?:single|one|full)\s+charge\b", re.I)

    def wrong(self, sentence: str) -> bool:
        sentence = self._BATTERY_LIFE.sub(" ", sentence)
        named = [pid for pid, _ in self._find(sentence)]
        if named:
            self._about = named[0] if len(named) == 1 else None
        own = self._sheets.get(self._about or "")
        if own is None or sentence.rstrip().endswith("?"):
            return False
        sheet = self._facts[self._about or ""]
        said_seats, listed = self._seat_counts(sentence), self._seat_counts(sheet.text)
        if said_seats and listed and not said_seats <= listed:
            return True  # "seven seats" for a five-seat car
        # Only products of the same kind: "engine" in a sentence about headphones is not a
        # car's feature credited to them (a category-less product is compared with all).
        kind = (sheet.category or "").strip().lower()
        others = set().union(*(
            words for pid, words in self._sheets.items()
            if pid != self._about and (not kind or not self._facts[pid].category or self._facts[pid].category.strip().lower() == kind)
        ))
        foreign = self._stems(sentence) & (others - own - self._said)
        return any(
            self._stem(m.group()) in foreign and not self._NEGATED.search(sentence[: m.start()])
            for m in self._WORD.finditer(sentence.lower())
        )


@dataclass
class TurnPlan:
    """How to answer the current message."""

    state: SalesState
    stage: Stage
    score: Score
    snippets: list[KnowledgeSnippet]
    guidance: str
    budget: Decimal | None = None
    reply: str | None = None  # a fixed answer; the model is not asked
    meta: dict[str, Any] = field(default_factory=dict)
    features: FeatureCheck | None = None
    persuading: bool = False  # the customer said no, and the playbook allows another try
    booked: bool = False  # a visit or callback really exists in the database
    asked_who: bool = False  # the customer asked whether they talk to a person or a machine
    said_before: frozenset[str] = frozenset()  # sentences of earlier replies, normalised
    name: str | None = None  # the customer's first name, from the call
    name_uses: int = 0  # times it was already said in this call
    upset: bool = False  # the customer is upset: nothing is offered

    def unwanted(self, sentence: str) -> str | None:
        """Why this sentence of the reply must be left out, if it must."""
        if signals.pressures(sentence):
            return "pressure"
        if not self.booked and CLAIMS_BOOKING.search(sentence.replace("’", "'")):
            return "unbacked_booking"
        if self.state.stop_calling is None and _NO_MORE_CALLS.search(sentence.replace("’", "'")):
            return "unbacked_promise"
        if not self.asked_who and _SAYS_AI.search(sentence.replace("’", "'")):
            return "repeated_ai_notice"
        if self.features is not None and self.features.wrong(sentence):
            return "unsupported_feature"
        if self.said_before and _norm(sentence) in self.said_before:
            return "repeated_sentence"
        if self.upset and (money_amounts(sentence) or _SELLING.search(sentence)):
            return "selling_when_upset"
        if self.name and re.search(rf"\b{re.escape(self.name)}\b", sentence, re.I):
            if self.name_uses >= NAME_LIMIT:
                return "name_overuse"
            self.name_uses += 1
        if not sentence.rstrip().endswith("?"):
            return None
        if self.state.declined and not self.persuading and not signals.offers_anything_else(sentence):
            return "selling_after_decline"
        known = (set(self.state.asked) | self.state.knows) - {"confirm"}
        if len(sentence) <= 110 and signals.question_topics(sentence) & known:
            return "repeated_question"
        return None

    def instead(self, sentence: str, why: str) -> str | None:
        if why == "name_overuse" and self.name:
            return without_name(sentence, self.name)
        return self.features.truth(sentence) if why == "unsupported_feature" and self.features else None


class SalesService:
    def __init__(
        self, *, store: SalesStore, playbook: Playbook, advisor: SalesAdvisor | None, default_currency: str,
        closing: ClosingConfig | None = None, start_language: Language = Language.ENGLISH,
    ) -> None:
        self.store = store
        self.playbook = playbook
        self.advisor = advisor
        self.default_currency = default_currency
        self.closing = closing
        self.strategies = Strategies(playbook.strategies)
        self.start_language = start_language
        self._locks: weakref.WeakValueDictionary[uuid.UUID, asyncio.Lock] = weakref.WeakValueDictionary()

    async def _names(self) -> NameFinder:
        return await self.advisor.name_finder() if self.advisor else lambda _: []

    # --- before the reply -------------------------------------------------------------------

    async def plan(
        self, text: str, history: Sequence[MessageLike], snippets: list[KnowledgeSnippet],
        conversation_id: uuid.UUID | None = None, focus: str | None = None,
    ) -> TurnPlan:
        """`focus`: text about why we are talking (a call's purpose), naming the product in focus."""
        current = as_pending(text, history)
        names = await self._names()
        focus_ids = [pid for pid, _ in names(focus)] if focus else []
        named_now = [pid for pid, _ in names(text)]
        state = read([*history, current], names)
        stage = state.stage = next_stage(state, self.playbook)
        advice = await self.advisor.advise(text, state, snippets) if self.advisor else Advice()
        result = score(state, advice.fit, self.playbook)
        just_asked = state.human_requested is not None and state.human_requested.sequence == current.sequence
        shown = advice.snippets or snippets
        relevant = dict.fromkeys([*list(state.discussed)[-4:], *named_now, *focus_ids[:2],
                                  *(x.product_id for x in shown if x.product_id)])
        sheets = await self.advisor.sheets(list(relevant)) if self.advisor else []
        said = " ".join([*(m.content for m in history if str(getattr(m, "role", "")).endswith(("user", "USER"))), text])
        # The next step and the persuasion advice are ours to say, whichever product the customer chose.
        strategy = self.strategy_for(state, sheets, shown, named_now + focus_ids[:2], text)
        if focus and (m := _CAMPAIGN_STRATEGY.search(focus)) and (chosen := self.strategies.by_id(m.group(1))):
            strategy = chosen  # the campaign chose how to sell
        said = f"{said} {self.playbook.next_step} {self.playbook.after_no}"
        earlier = [m.content for m in history if str(getattr(m, "role", "")).endswith(("user", "USER"))]
        mood = detect_mood(text, earlier)
        start = Language(m.group(1)) if focus and (m := _CALL_LANGUAGE.search(focus)) else self.start_language
        language = conversation_language([*earlier, text], start)
        name = m.group(1) if focus and (m := _NAME_IN_CONTEXT.search(focus)) else None
        goodbye = self._goodbye(state, stage, history, text)
        plan = TurnPlan(
            state=state,
            stage=stage,
            score=result,
            snippets=shown,
            features=FeatureCheck(sheets, names, said),
            persuading=persuading(state, self.playbook),
            asked_who=bool(_ASKS_WHO.search(understood(text))),
            guidance=self._in_language(
                self.guidance(state, stage, advice.fit, strategy, mood)
                + (f'\n- The call ends after this reply. Say only: "{GOODBYE}"' if goodbye and stage is not Stage.DECLINED else ""),
                language,
            ),
            budget=state.budget.amount if state.budget else None,
            reply=human_reply(language) if just_asked else None,
            meta={"stage": stage.value, "call_stage": CALL_STAGES.get(stage, "discovery"), "mood": mood.value,
                  "language": language.value,
                  "score": result.total, "suggested_products": advice.suggested, "strategy": strategy.id}
            | ({"end_call": True} if goodbye and not just_asked else {}),
            said_before=said_before(history),
            name=name,
            upset=mood is Mood.ANGRY,
            name_uses=sum(
                len(re.findall(rf"\b{re.escape(name)}\b", m.content or "", re.I))
                for m in history if str(getattr(m, "role", "")).endswith(("assistant", "ASSISTANT"))
            ) if name else 0,
        )
        if self.closing is not None and conversation_id is not None and plan.reply is None:
            await self._close(plan, [*history, current], conversation_id, strategy)
        return plan

    @staticmethod
    def _in_language(guidance: str, language: Language) -> str:
        """The stage rules, with the reply language: English rules stay exactly as they were."""
        if language is Language.ENGLISH:
            return guidance
        return guidance.replace(f'"{GOODBYE}"', f'"{GOODBYE_UR}"') + "\n" + LANGUAGE_RULE[language]

    def _goodbye(self, s: SalesState, stage: Stage, history: Sequence[MessageLike], text: str = "") -> str | None:
        """When to thank them and end the call: after the last no the playbook accepts, or when
        the next step is saved and they have nothing more to ask."""
        if s.stop_calling or s.human_requested:
            return None
        last = next((m for m in reversed(history) if str(getattr(m, "role", "")).endswith(("assistant", "ASSISTANT"))), None)
        sales = ((getattr(last, "meta", None) or {}).get("sales") or {}) if last is not None else {}
        if sales.get("end_call"):
            return None  # already said goodbye
        if stage is Stage.DECLINED and refusals(s) > self.playbook.attempts_after_no:
            return GOODBYE
        done = (sales.get("closing") or {}).get("step") in ("callback_saved", "booked", "requested")
        text = understood(text)
        if done and "?" not in text and len(text.split()) <= 8 and (
            signals.says_yes(text) or signals.short_no(text) or _NOTHING_ELSE.search(text)
        ):
            return GOODBYE
        return None

    def strategy_for(
        self, s: SalesState, sheets: list[Any], shown: list[KnowledgeSnippet], named: list[str] | None = None, text: str = "",
    ) -> Strategy:
        """The product in focus decides how to sell: the chosen one, else the latest discussed, else one
        named now or in the call's purpose, else the best knowledge match for a real question (a
        greeting such as "Hello." matches products by chance, so it never decides)."""
        by_id = {sh.product_id: sh for sh in sheets}
        guessed = [str(x.product_id) for x in shown if x.product_id] if len(text.split()) >= 4 else []
        order = [s.selected, *reversed(list(s.discussed)), *(named or []), *guessed]
        for pid in order:
            if pid and pid in by_id:
                return self.strategies.for_product(by_id[pid].category, by_id[pid].name)
        return self.strategies.general

    def next_step_text(self, strategy: Strategy) -> str:
        step = f"a {strategy.visit} or a call back from {strategy.team}" if strategy.visit else f"a call back from {strategy.team}"
        return self.playbook.next_step.replace("{next_step}", step)

    async def _close(self, plan: TurnPlan, messages: list[Any], conversation_id: uuid.UUID, strategy: Strategy) -> None:
        """The closing step, if one is due: a fixed reply, and a booking saved before it is said."""
        cfg = self.closing
        assert cfg is not None
        s = plan.state
        if s.human_requested or s.stop_calling or (s.declined and not plan.persuading):
            return
        now = cfg.now()
        c = read_closing(messages, now.date())
        c.booked = await self.store.active_visit(conversation_id)
        plan.booked = c.booked is not None or c.callback_saved
        pid = s.selected or (list(s.discussed)[-1] if s.discussed else None)
        product = s.discussed.get(pid or "")
        times = await self.store.visit_times(now - timedelta(hours=1), now + timedelta(days=9))

        def taken(start: datetime) -> int:
            return sum(1 for t in times if start <= t < start + timedelta(hours=1))

        urdu = plan.meta.get("language") in (Language.ROMAN_URDU.value, Language.URDU.value)
        step = next_step(c, cfg, product, taken, now, visit=strategy.visit, team=strategy.team, urdu=urdu)
        if c.booked:
            plan.guidance += (f"\n- A {c.booked.get('label') or 'visit'} is already {c.booked['status']} for {c.booked['when']}. "
                              "Do not offer or book another one; ask if there is anything else.")
        elif (label := cfg.label or strategy.visit) and not c.wanted and not c.visit_declined and plan.stage is Stage.NEXT_STEP:
            plan.guidance += f"\n- Offer a {label}: ask \"Would you like to book a {label}?\""
        if step is None:
            return
        if step.book is not None:
            values = step.book | {"product_name": product}
            if pid:
                try:
                    values["product_id"] = uuid.UUID(pid)
                except ValueError:
                    pass
            try:
                await self.store.book(conversation_id, values)
                plan.booked = True
            except Exception:
                logger.exception("The booking could not be saved", extra={"conversation_id": str(conversation_id)})
                step.reply, step.step = (FAILED_UR if urdu else FAILED), "failed"
        plan.reply = step.reply
        plan.meta["closing"] = {"step": step.step}

    def guidance(
        self, s: SalesState, stage: Stage, fit: ProductFit | None, strategy: Strategy | None = None,
        mood: Mood = Mood.NEUTRAL,
    ) -> str:
        """The advice for the next reply: the call stage (chosen here, never by the model), what the
        customer already told us, and at most five rules for this stage."""
        header = f"Call stage: {CALL_STAGES.get(stage, 'discovery')}."
        if stage is Stage.HUMAN_HANDOFF:
            return header + (
                "\n- The customer asked to speak with a person. Stop selling: do not recommend, persuade or ask sales questions.\n"
                "- Only answer what they ask, briefly. Never say that a person is already on the way."
            )
        if stage is Stage.DECLINED:
            end = (f'\n- The call ends after this reply. Say only: "{GOODBYE}"'
                   ) if refusals(s) > self.playbook.attempts_after_no and not s.stop_calling else ""
            return f"{header}\n- The customer declined. {self.playbook.objection(Objection.NOT_INTERESTED)}{end}"
        told: list[str] = []
        for kind, label in (("need", "They need"), ("pain_point", "Their problem"), ("preference", "They prefer")):
            quotes = [f'"{n.evidence.quote}"' for n in s.current_needs if n.kind == kind][-3:]
            if quotes:
                told.append(f"- {label} (their words): {'; '.join(quotes)}")
        if s.budget:
            currency = s.budget.currency or (fit.currency if fit else self.default_currency)
            told.append(f"- Their budget: up to {money(s.budget.amount, currency)}. This is not the price of anything.")
        if s.timeline:
            told.append(f"- When they need it: {s.timeline}.")
        if s.changed_requirements:
            told.append("- They have just changed what they want. Follow the new wish, not the earlier one.")
        if rejected := [s.discussed[p] for p in s.rejected if p in s.discussed]:
            told.append(f"- They do not want: {', '.join(rejected)}. Do not suggest it again.")
        if done := [words for topic, words in _TOPIC_WORDS.items() if topic in s.knows or s.asked.get(topic)]:
            told.append(f"- Do not ask again about {', '.join(done)}.")
        st = strategy or self.strategies.general
        step = f"a {st.visit} or a call back from {st.team}" if st.visit else f"a call back from {st.team}"
        rules: list[str] = []
        if mood is not Mood.NEUTRAL:
            rules.append(f"- {MOOD_ADVICE[mood]}")
        if stage is Stage.HANDLE_OBJECTION:
            for objection in s.open_objections[:2]:
                times = next((o.times for o in s.objections if o.type is objection), 1)
                if objection is Objection.NOT_INTERESTED and persuading(s, self.playbook):
                    rules.append(f"- {self.playbook.after_no}")
                elif times > self.playbook.max_objection_replies:
                    rules.append("- They have said this several times. Accept it, do not argue, and offer to end the conversation.")
                else:
                    concern = objection.value.replace("_", " ")
                    rules.append(f"- They raised a concern ({concern}). First show you understand, then: {self.playbook.objection(objection)}")
            rules.append(f"- Then offer the next step if it fits: {step}.")
        elif stage is Stage.NEXT_STEP:
            name = s.discussed.get(s.selected or "")
            rules.append(f"- {self.playbook.goal(stage).replace('{next_step}', 'the next step')}" + (f" The product is {name}." if name else ""))
            rules.append(f"- Next step: {self.next_step_text(st)} Never say that an order was placed.")
        else:
            goal = self.playbook.goal(stage).replace("{next_step}", f"a {st.visit}" if st.visit else f"a call back from {st.team}")
            rules.append(f"- {goal}")
            known = {k for k in ("needs", "budget", "timeline") if k in s.knows or s.asked.get(k)}
            learn = [x for x in st.learn if not any(_TOPIC_WORDS[k].split()[-1] in x.lower() for k in known)]
            useful = f" Useful to find out, one at a time, only when it helps you recommend: {'; '.join(learn)}." if learn else ""
            pitch = f" If they ask what you suggest, recommend the listed product that fits best. {st.pitch[0]}" if st.pitch else ""
            rules.append(f"- Sales approach for {st.name.lower()}.{useful}{pitch}")
            if stage in (Stage.PRESENT_PRODUCTS, Stage.EXPLAIN_BENEFITS, Stage.CONFIRM_INTEREST):
                rules.append(OFFER_RULE)
            rules.append(f"- The natural next step for this product is {step}.")
        if stage is Stage.HANDLE_OBJECTION:
            rules.append(OFFER_RULE)
        first = "- First answer exactly what the customer just said or asked, with short sentences. Then ask at most one question."
        rules = [first, *rules[:4]]
        parts = [header]
        if told:
            parts.append("What the customer already told you:\n" + "\n".join(told))
        parts.append("Do now:\n" + "\n".join(rules))
        return "\n".join(parts)

    # --- after the messages changed ------------------------------------------------------------

    async def on_messages_changed(self, conversation_id: uuid.UUID) -> None:
        try:
            await self.sync(conversation_id)
        except Exception:
            logger.exception("The lead could not be updated", extra={"conversation_id": str(conversation_id)})

    async def sync(self, conversation_id: uuid.UUID) -> None:
        lock = self._locks.get(conversation_id)
        if lock is None:
            lock = self._locks[conversation_id] = asyncio.Lock()
        async with lock:
            state = read(await self.store.messages(conversation_id), await self._names())
            state.stage = next_stage(state, self.playbook)
            fit = await self.advisor.fit(state) if self.advisor else None
            await self.store.save(conversation_id, self._data(state, score(state, fit, self.playbook)))

    @staticmethod
    def _data(s: SalesState, result: Score) -> AssessmentData:
        def said(e: Evidence | None) -> dict[str, Any] | None:
            return {"sequence": e.sequence, "quote": e.quote} if e else None

        budget = None
        if s.budget:
            budget = {"amount": str(s.budget.amount), "currency": s.budget.currency, "evidence": said(s.budget_evidence)}
        return AssessmentData(
            score=result.total,
            band=result.band,
            stage=s.stage.value,
            factors=result.as_json(),
            profile={
                "needs": [{"kind": n.kind, "replaced": n.replaced, "evidence": said(n.evidence)} for n in s.needs],
                "budget": budget,
                "timeline": {"when": s.timeline, "evidence": said(s.timeline_evidence)} if s.timeline else None,
                "products_discussed": [
                    {"product_id": p, "name": n, "rejected": p in s.rejected} for p, n in s.discussed.items()
                ],
                "selected_product": s.selected,
                "questions_asked": s.asked,
            },
            objections=[{"type": o.type.value, "times": o.times, "evidence": said(o.evidence)} for o in s.objections],
            purchase_intent=s.purchase_intent is not None,
            declined_sequence=s.declined.sequence if s.declined else None,
            handoff_sequence=s.human_requested.sequence if s.human_requested else None,
            handoff_reason=f'The customer asked for a person: "{s.human_requested.quote}"'[:300]
            if s.human_requested
            else None,
            stop_calling=s.stop_calling is not None,
            has_signals=bool(
                s.needs or s.budget or s.objections or s.purchase_intent or s.declined or s.human_requested
                or s.discussed or s.interest or s.timeline
            ),
        )

    async def may_call(self, number: str, consent_at: datetime | None) -> bool:
        """A customer who declined is only called again if they agreed to it after that."""
        declined = await self.store.declined_at(number)
        if declined is None:
            return True
        if consent_at is None:
            return False
        return (consent_at if consent_at.tzinfo else consent_at.astimezone()) > declined
