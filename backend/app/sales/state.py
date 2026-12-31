"""What the whole conversation says so far, and the next sensible step.

Always computed from the stored messages, never updated in place: when a turn is
withdrawn (the customer kept talking) or cut short, nothing wrong stays behind."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Protocol

from app.sales import signals
from app.sales.playbook import Objection, Playbook, Stage
from app.sales.language import understood
from app.sales.signals import Budget
from app.telephony.intents import Intent, accepts_person, detect

# (product id, name) of the products a text names, in order.
NameFinder = Callable[[str], list[tuple[str, str]]]


class MessageLike(Protocol):
    sequence: int
    content: str


@dataclass(frozen=True)
class Evidence:
    """Where a conclusion comes from: the customer's words and the message they are in."""

    sequence: int
    quote: str


@dataclass(frozen=True)
class NeedItem:
    kind: str
    evidence: Evidence
    replaced: bool = False  # the customer changed their mind later


@dataclass
class ObjectionItem:
    type: Objection
    evidence: Evidence
    times: int = 1


@dataclass
class SalesState:
    customer_turns: int = 0
    needs: list[NeedItem] = field(default_factory=list)
    budget: Budget | None = None
    budget_evidence: Evidence | None = None
    timeline: str | None = None
    timeline_evidence: Evidence | None = None
    objections: list[ObjectionItem] = field(default_factory=list)
    open_objections: list[Objection] = field(default_factory=list)  # in the latest message
    interest: Evidence | None = None  # positive words
    detail_question: Evidence | None = None
    buying_question: Evidence | None = None  # price, delivery, payment
    purchase_intent: Evidence | None = None
    declined: Evidence | None = None
    human_requested: Evidence | None = None
    stop_calling: Evidence | None = None
    changed_requirements: bool = False  # in the latest message
    asked: dict[str, int] = field(default_factory=dict)  # question topic -> how often the AI asked
    discussed: dict[str, str] = field(default_factory=dict)  # product id -> name, latest last
    offered: set[str] = field(default_factory=set)  # named by the AI
    rejected: set[str] = field(default_factory=set)
    selected: str | None = None  # the product the purchase intent is about
    stage: Stage = Stage.GREETING

    @property
    def current_needs(self) -> list[NeedItem]:
        return [n for n in self.needs if not n.replaced]

    @property
    def knows(self) -> set[str]:
        """Question topics that need not be asked."""
        known = set()
        if self.current_needs:
            known.add("needs")
        if self.budget:
            known.add("budget")
        if self.timeline:
            known.add("timeline")
        if self.purchase_intent:
            known.add("confirm")
        return known


def _role(message: Any) -> str:
    role = getattr(message, "role", "")
    return str(getattr(role, "value", role))


def _primary(meta: dict[str, Any] | None) -> tuple[str, str] | None:
    """The product a reply was mainly based on (stored with it since Phase 6)."""
    for source in (meta or {}).get("knowledge_sources") or []:
        if source.get("primary") and source.get("product_id") and source.get("name"):
            return str(source["product_id"]), str(source["name"])
    return None


def _quote(text: str) -> str:
    text = signals.clean(text)
    return text if len(text) <= 200 else text[:199].rstrip() + "…"


class _Reader:
    def __init__(self, find_names: NameFinder) -> None:
        self.s = SalesState()
        self.find = find_names
        self.focus: str | None = None
        self.last_reply = ""
        self.last_topics: set[str] = set()

    def _discuss(self, pid: str, name: str) -> None:
        self.s.discussed.pop(pid, None)
        self.s.discussed[pid] = name

    def agent(self, message: Any) -> None:
        text = message.content
        self.last_reply = text
        self.last_topics = signals.question_topics(text)
        for topic in self.last_topics:
            self.s.asked[topic] = self.s.asked.get(topic, 0) + 1
        named = self.find(text)
        for pid, name in named:
            self._discuss(pid, name)
            self.s.offered.add(pid)
        primary = _primary(getattr(message, "meta", None))
        if len(named) == 1:
            self.focus = named[0][0]
        elif len(named) > 1:
            self.focus = None  # two products on the table: "I'll take it" is unclear
        elif primary and self.focus is None and not self.s.discussed:
            self.focus = primary[0]
            self._discuss(*primary)

    def customer(self, message: Any) -> None:
        s, text = self.s, understood(message.content or "")
        said = Evidence(message.sequence, _quote(text))
        s.customer_turns += 1
        s.open_objections, s.changed_requirements = [], False

        intent = detect(text)
        if intent is Intent.STOP_CALLING:
            s.stop_calling = s.declined = said
            s.purchase_intent = s.selected = None
            return
        if intent is Intent.HUMAN or accepts_person(self.last_reply, text):
            s.human_requested = said
            return

        named = self.find(text)
        for pid, name in named:
            self._discuss(pid, name)

        found = signals.objections(text)
        declined = signals.declines(text) or (
            signals.short_no(text) and "confirm" in self.last_topics and not signals.offers_anything_else(self.last_reply)
        )
        if Objection.NOT_INTERESTED in found and not declined:
            # "Not interested in the watch, but the earbuds look good": one product, not all.
            first = signals.clean(text).lower().split(" but ")[0]
            s.rejected.update(pid for pid, _ in (self.find(first) or ([(self.focus, "")] if self.focus else [])))
            found.remove(Objection.NOT_INTERESTED)
        elif declined and Objection.NOT_INTERESTED not in found:
            found.append(Objection.NOT_INTERESTED)
        for objection in found:
            s.open_objections.append(objection)
            known = next((o for o in s.objections if o.type is objection), None)
            if known:
                known.times += 1
                known.evidence = said
            else:
                s.objections.append(ObjectionItem(objection, said))

        keep = [pid for pid, _ in named if pid not in s.rejected]
        if named:
            self.focus = keep[0] if len(keep) == 1 else None

        if declined:
            s.declined = said
            s.purchase_intent = s.selected = None
            return

        new_needs = signals.needs(text, asked="needs" in self.last_topics)
        if new_needs and signals.changed_mind(text) and any(n.kind == "need" for n in new_needs):
            s.changed_requirements = bool(s.needs)
            s.needs = [replace(n, replaced=True) for n in s.needs]
            # The earlier choice belonged to the earlier wishes.
            s.purchase_intent = s.selected = None
        # Roman Urdu was read through its English hints; the CRM keeps the customer's own words.
        own_words = text != signals.clean(message.content or "")
        s.needs += [NeedItem(n.kind, Evidence(message.sequence, said.quote if own_words else n.quote)) for n in new_needs]
        if b := signals.budget(text, asked="budget" in self.last_topics):
            s.changed_requirements = s.changed_requirements or (s.budget is not None and s.budget != b)
            if b.currency is None and s.budget is not None:
                b = Budget(b.amount, s.budget.currency)
            s.budget, s.budget_evidence = b, said
        if t := signals.timeline(text, asked="timeline" in self.last_topics):
            s.timeline, s.timeline_evidence = t, said

        buys = signals.wants_to_buy(text) or ("confirm" in self.last_topics and signals.says_yes(text))
        wants = buys or signals.positive(text)
        if signals.asks_detail(text):
            s.detail_question = said
        if signals.asks_before_buying(text):
            s.buying_question = said
        if signals.positive(text):
            s.interest = said
        if buys:
            s.purchase_intent, s.selected = said, self.focus
        elif s.purchase_intent and s.selected is None and len(keep) == 1:
            s.selected = keep[0]  # the answer to "which one would you like?"
        # They came back to it themselves.
        if s.declined and (wants or new_needs or signals.asks_detail(text)):
            s.declined = None


def read(messages: Iterable[Any], find_names: NameFinder = lambda _: []) -> SalesState:
    """The state after the given messages (oldest first)."""
    reader = _Reader(find_names)
    for message in messages:
        if _role(message) == "user":
            reader.customer(message)
        elif _role(message) == "assistant":
            reader.agent(message)
    return reader.s


def refusals(s: SalesState) -> int:
    return next((o.times for o in s.objections if o.type is Objection.NOT_INTERESTED), 0)


def persuading(s: SalesState, playbook: Playbook) -> bool:
    """The customer said no, and the playbook lets the AI try again."""
    return bool(s.declined and not s.stop_calling and 0 < refusals(s) <= playbook.attempts_after_no)


def next_stage(s: SalesState, playbook: Playbook) -> Stage:
    """The most useful step now. It depends on what the customer said, not on a fixed
    order, and it is only advice: the customer's own question always comes first."""
    if s.human_requested:
        return Stage.HUMAN_HANDOFF
    if s.declined and not persuading(s, playbook):
        return Stage.DECLINED
    can = playbook.enabled
    if s.open_objections and can(Stage.HANDLE_OBJECTION):
        return Stage.HANDLE_OBJECTION
    if s.purchase_intent:
        if s.selected is None and can(Stage.CONFIRM_INTEREST):
            return Stage.CONFIRM_INTEREST
        if can(Stage.NEXT_STEP):
            return Stage.NEXT_STEP
    if s.customer_turns == 0 and can(Stage.GREETING):
        return Stage.GREETING
    if not s.current_needs and not s.discussed and can(Stage.DISCOVER_NEEDS) and not s.asked.get("needs"):
        return Stage.DISCOVER_NEEDS
    if s.changed_requirements and can(Stage.PRESENT_PRODUCTS):
        return Stage.PRESENT_PRODUCTS
    if (
        s.current_needs and not s.budget and not s.asked.get("budget") and s.offered and can(Stage.UNDERSTAND_BUDGET)
    ):
        return Stage.UNDERSTAND_BUDGET
    if not s.offered and can(Stage.PRESENT_PRODUCTS):
        return Stage.PRESENT_PRODUCTS
    if can(Stage.EXPLAIN_BENEFITS):
        return Stage.EXPLAIN_BENEFITS
    return Stage.PRESENT_PRODUCTS if can(Stage.PRESENT_PRODUCTS) else Stage.DISCOVER_NEEDS


@dataclass(frozen=True)
class Pending:
    """The customer's message that is being answered, before it is stored."""

    content: str
    sequence: int
    role: str = "user"
    meta: None = None
    created_at: datetime | None = None
    id: uuid.UUID | None = None


def as_pending(text: str, history: Sequence[MessageLike]) -> Pending:
    return Pending(text, (history[-1].sequence if history else 0) + 1)
