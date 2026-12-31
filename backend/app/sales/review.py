"""After a call: what we learned, and how well the AI did, from the stored messages.

Notes for the CRM: their need, budget, objections, the outcome and the next step. A score
out of 100 from five fixed checks, and the replies that failed one, for the sales team to
read. Nothing here asks the model: the same call always gets the same review."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel

from app.ai.safety import split_sentences

# English and Roman Urdu: John is never marked down for answering in the customer's language.
_THANKS = re.compile(
    r"\b(?:thank|thanks|sorry|please|appreciate|of course|happy to|glad|great question"
    r"|shukriya|meherbani|maaf kijiye|maazrat|ji zaroor|ji bilkul|baraye meherbani|khushi)\b",
    re.I,
)
_NEXT_STEP = re.compile(
    r"\b(?:test ?drive|visit|demo|viewing|appointment|book|call (?:you )?back|come (?:in|and see)|showroom|"
    r"which day|what time|shall i (?:book|pass)"
    r"|kaunsa din|kaun sa din|kis din|kis waqt|kitne baje|dobara call|call kar (?:loon|lein|sakta)|tashreef)\b",
    re.I,
)
_FACT_RULES = ("unsupported_feature",)


class WeakReply(BaseModel):
    text: str
    reasons: list[str]


class CallReview(BaseModel):
    score: int  # 0 to 100
    checks: dict[str, bool]  # name_use, correct_facts, one_question, closing_attempt, polite
    weak_replies: list[WeakReply]
    need: list[str]
    budget: str | None
    objections: list[str]
    outcome: str | None
    next_step: str | None


def _role(m: Any) -> str:
    return str(getattr(getattr(m, "role", ""), "value", getattr(m, "role", ""))).lower()


def review_call(
    messages: Sequence[Any], *, customer_name: str | None, outcome: str | None, need: Sequence[str] = (),
    budget: str | None = None, objections: Sequence[str] = (), next_step: str | None = None,
) -> CallReview | None:
    """None when the AI said nothing on this call."""
    replies = [m for m in messages if _role(m) == "assistant" and (m.content or "").strip()]
    if not replies:
        return None
    weak: list[WeakReply] = []
    facts_ok = True
    for m in replies:
        text = m.content.strip()
        meta = getattr(m, "meta", None) or {}
        reasons: list[str] = []
        if text.count("?") > 1:
            reasons.append("more than one question")
        if len(split_sentences(text) or [text]) > 3:
            reasons.append("too long")
        if meta.get("guardrail_rules"):
            reasons.append("an unverified claim was stopped")
            facts_ok = False
        left_out = ((meta.get("sales") or {}).get("left_out")) or []
        if any(r in _FACT_RULES for r in left_out):
            reasons.append("a wrong product detail was left out")
            facts_ok = False
        if "pressure" in left_out:
            reasons.append("pushy words were left out")
        if "repeated_question" in left_out or "repeated_sentence" in left_out:
            reasons.append("repeated itself")
        if reasons:
            weak.append(WeakReply(text=text[:400], reasons=reasons))
    said = " ".join(m.content for m in replies)
    checks: dict[str, bool] = {}
    first = customer_name.split()[0] if customer_name and customer_name.split() else None
    if first and len(replies) >= 4:
        uses = len(re.findall(rf"\b{re.escape(first)}\b", said, re.I))
        checks["name_use"] = 1 <= uses <= 4
    checks["correct_facts"] = facts_ok
    checks["one_question"] = all(m.content.count("?") <= 1 for m in replies)
    if len(replies) >= 3 and outcome not in ("opted_out", "wrong_person"):
        checks["closing_attempt"] = bool(_NEXT_STEP.search(said)) or next_step is not None
    checks["polite"] = bool(_THANKS.search(said)) and not any("pushy" in r for w in weak for r in w.reasons)
    return CallReview(
        score=round(100 * sum(checks.values()) / len(checks)),
        checks=checks,
        weak_replies=weak[:10],
        need=list(need),
        budget=budget,
        objections=list(objections),
        outcome=outcome,
        next_step=next_step,
    )
