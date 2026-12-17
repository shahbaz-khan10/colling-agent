"""The lead score: 0 to 100, with the reason and the customer's words behind every point.

It sums up what was said. It is not a probability that the customer will buy."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Any

from app.sales.playbook import Playbook
from app.sales.state import Evidence, SalesState

DISCLAIMER = "A summary of what the customer said, not a prediction that they will buy."
_DECLINED_MAX = 5


@dataclass(frozen=True)
class ProductFit:
    """The product the customer is most likely considering, from the catalogue."""

    product_id: str
    name: str
    price: Decimal | None  # current price, after a current offer; None: not known
    currency: str
    available: bool | None  # None: not known


@dataclass
class Factor:
    key: str
    points: int
    max: int
    reason: str
    evidence: list[Evidence] = field(default_factory=list)


@dataclass
class Score:
    total: int
    band: str  # new | interested | qualified | declined
    factors: list[Factor]

    def as_json(self) -> list[dict[str, Any]]:
        return [asdict(f) for f in self.factors]


def budget_fit(state: SalesState, fit: ProductFit | None) -> tuple[float, str]:
    if state.budget is None:
        return 0.0, "The customer has not mentioned a budget."
    if fit is None or fit.price is None:
        return 0.25, "A budget is known, but there is no product with a current price to compare it with."
    if state.budget.currency and state.budget.currency != fit.currency:
        return 0.25, f"The budget is in {state.budget.currency} and the price in {fit.currency}; they are not converted."
    if fit.price <= state.budget.amount:
        return 1.0, f"{fit.name} is within the budget."
    if fit.price <= state.budget.amount * Decimal("1.1"):
        return 0.5, f"{fit.name} costs slightly more than the budget."
    return 0.0, f"{fit.name} costs more than the budget."


def score(state: SalesState, fit: ProductFit | None, playbook: Playbook) -> Score:
    w = playbook.weights
    factors: list[Factor] = []

    def add(key: str, maximum: int, share: float, reason: str, *evidence: Evidence | None) -> None:
        factors.append(Factor(key, round(maximum * share), maximum, reason, [e for e in evidence if e]))

    if state.purchase_intent:
        add("interest", w.interest, 1.0, "The customer said they want to buy.", state.purchase_intent)
    elif state.interest:
        add("interest", w.interest, 0.7, "The customer reacted positively.", state.interest)
    elif state.detail_question:
        add("interest", w.interest, 0.4, "The customer asked about products.", state.detail_question)
    else:
        add("interest", w.interest, 0.0, "No clear interest yet.")

    share, reason = budget_fit(state, fit)
    add("budget", w.budget, share, reason, state.budget_evidence)

    needs = state.current_needs
    if not needs:
        add("requirements", w.requirements, 0.0, "The customer's needs are not known yet.")
    elif fit is None:
        add("requirements", w.requirements, 0.5, "Needs are known, but no product has been matched.", *[n.evidence for n in needs[-3:]])
    elif fit.available is False:
        add("requirements", w.requirements, 0.5, f"Needs are known, but {fit.name} is not available.", *[n.evidence for n in needs[-3:]])
    else:
        add("requirements", w.requirements, 1.0, f"Needs are known and {fit.name} was discussed for them.", *[n.evidence for n in needs[-3:]])

    waiting = [o for o in state.objections if o.type.value in ("must_consult", "needs_time")]
    if state.purchase_intent:
        share, reason, said = 1.0, "The customer is ready to buy.", state.purchase_intent
    elif state.buying_question:
        share, reason, said = 0.5, "The customer asked about price, delivery or availability.", state.buying_question
    else:
        share, reason, said = 0.0, "No sign of being ready to buy.", None
    if waiting:
        share, reason = share / 2, reason + " They want time or need to ask someone first."
    add("readiness", w.readiness, share, reason, said, *[o.evidence for o in waiting])

    share, reason = {
        "soon": (1.0, "They want it within days."),
        "weeks": (0.7, "They want it within weeks."),
        "later": (0.2, "They are in no hurry."),
    }.get(state.timeline or "", (0.0, "The buying time is not known."))
    add("timeline", w.timeline, share, reason, state.timeline_evidence)

    total = min(100, sum(f.points for f in factors))
    if state.declined:
        capped = min(total, _DECLINED_MAX)
        factors.append(Factor("declined", capped - total, 0, "The customer declined.", [state.declined]))
        return Score(capped, "declined", factors)
    band = "qualified" if total >= playbook.qualified_from else "interested" if total >= playbook.interested_from else "new"
    return Score(total, band, factors)
