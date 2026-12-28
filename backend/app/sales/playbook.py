"""The sales playbook: what a business can change without touching code.

`SALES_PLAYBOOK_FILE` points to a JSON file; anything it leaves out keeps the
default below. See config/sales_playbook.example.json."""

from __future__ import annotations

import enum
import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.sales.strategies import Strategy


class Stage(str, enum.Enum):
    GREETING = "greeting"
    DISCOVER_NEEDS = "discover_needs"
    UNDERSTAND_BUDGET = "understand_budget"
    PRESENT_PRODUCTS = "present_products"
    EXPLAIN_BENEFITS = "explain_benefits"
    HANDLE_OBJECTION = "handle_objection"
    CONFIRM_INTEREST = "confirm_interest"
    NEXT_STEP = "next_step"
    # Not selling stages, so they cannot be switched off.
    DECLINED = "declined"
    HUMAN_HANDOFF = "human_handoff"


class Objection(str, enum.Enum):
    TOO_EXPENSIVE = "too_expensive"
    NEEDS_TIME = "needs_time"
    NOT_INTERESTED = "not_interested"
    USES_COMPETITOR = "uses_competitor"
    MUST_CONSULT = "must_consult"
    NO_TRUST = "no_trust"
    WANTS_DISCOUNT = "wants_discount"


_STAGE_GOALS = {
    Stage.GREETING: "Say hello and find out what the customer wants.",
    Stage.DISCOVER_NEEDS: "Find out what the customer needs it for, or what problem they want to solve.",
    Stage.UNDERSTAND_BUDGET: "Help them first. Then, if it fits naturally, ask what budget they have in mind.",
    Stage.PRESENT_PRODUCTS: "Suggest the one product that fits best and say in one sentence why it fits what they told you.",
    Stage.EXPLAIN_BENEFITS: "Explain what a feature means for this customer's own use, in simple words.",
    Stage.CONFIRM_INTEREST: "They sound interested in buying, but it is not clear in which product. Ask which one they want.",
    Stage.NEXT_STEP: "The customer wants to buy. Confirm the product by name with its price, then explain the next step.",
}

_OBJECTION_GUIDANCE = {
    Objection.TOO_EXPENSIVE: "Accept that the price matters to them. If you do not know their budget, ask what budget "
    "they have in mind; otherwise suggest a cheaper suitable product by name and price, if one is listed.",
    Objection.NEEDS_TIME: "Say that taking time is completely fine, then ask when would be a good time to call them back.",
    Objection.NOT_INTERESTED: "Accept it, thank them, and stop selling. Do not ask why and do not offer anything else.",
    Objection.USES_COMPETITOR: "Respect their choice and never criticise the other product. You may ask what they "
    "would like it to do better.",
    Objection.MUST_CONSULT: "Say that makes sense. Offer the key facts they could pass on. Do not ask when they will decide.",
    Objection.NO_TRUST: "Take the concern seriously. Give only facts that are listed, say honestly what you cannot "
    "confirm, and mention that a person from the team can help.",
    Objection.WANTS_DISCOUNT: "Mention a current offer only if one is listed. Otherwise say plainly that there is no "
    "discount you can give, and mention a cheaper suitable product if one is listed. Never say that a price is too high.",
}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StageConfig(_Strict):
    enabled: bool = True
    goal: str | None = Field(default=None, max_length=400)


class ScoreWeights(_Strict):
    """Points each part can add. They must sum to 100."""

    interest: int = Field(default=30, ge=0, le=100)
    budget: int = Field(default=20, ge=0, le=100)
    requirements: int = Field(default=20, ge=0, le=100)
    readiness: int = Field(default=20, ge=0, le=100)
    timeline: int = Field(default=10, ge=0, le=100)

    @model_validator(mode="after")
    def _sum(self) -> ScoreWeights:
        total = sum(self.model_dump().values())
        if total != 100:
            raise ValueError(f"the score weights must sum to 100, not {total}")
        return self


class Playbook(_Strict):
    stages: dict[Stage, StageConfig] = Field(default_factory=dict)
    # How to sell each kind of product; replaces or adds to the built-ins (app/sales/strategies.py).
    strategies: list[Strategy] = Field(default_factory=list, max_length=40)
    objections: dict[Objection, str] = Field(default_factory=dict)
    weights: ScoreWeights = ScoreWeights()
    interested_from: int = Field(default=35, ge=1, le=100)
    qualified_from: int = Field(default=60, ge=1, le=100)
    # After a customer repeats the same objection this often, the subject is closed.
    max_objection_replies: int = Field(default=2, ge=1, le=5)
    # How many times the AI may try again after the customer says no (0: it accepts the first no).
    # "Stop calling me" and "talk to a person" are always obeyed at once.
    attempts_after_no: int = Field(default=0, ge=0, le=5)
    after_no: str = Field(
        default="They said no. Do not give up yet, but stay polite and never pushy. Accept it in a few words, then "
        "try one new angle that fits what they said: another listed product (a cheaper one if price matters), or a "
        "listed payment option or offer. Ask one short question. Never repeat an angle you already tried.",
        max_length=500,
    )
    # How a purchase really continues. Spoken to customers, so it must be true.
    # "{next_step}" is replaced with this product's next step (a test drive, a demo ...).
    next_step: str = Field(
        default="You cannot take the order yourself. Confirm the product by name and price, then offer {next_step}. "
        "Say that a person from the team completes the order, and that they can ask to talk to a person now.",
        max_length=500,
    )

    @model_validator(mode="after")
    def _order(self) -> Playbook:
        if self.interested_from >= self.qualified_from:
            raise ValueError("interested_from must be lower than qualified_from")
        return self

    def enabled(self, stage: Stage) -> bool:
        return stage in (Stage.DECLINED, Stage.HUMAN_HANDOFF) or self.stages.get(stage, StageConfig()).enabled

    def goal(self, stage: Stage) -> str:
        return self.stages.get(stage, StageConfig()).goal or _STAGE_GOALS.get(stage, "")

    def objection(self, objection: Objection) -> str:
        return self.objections.get(objection) or _OBJECTION_GUIDANCE[objection]


def load_playbook(path: str) -> Playbook:
    """A broken playbook stops the start-up: selling with the wrong rules would go unnoticed."""
    if not path.strip():
        return Playbook()
    file = Path(path)
    if not file.is_absolute():
        file = Path(__file__).resolve().parents[3] / file
    try:
        return Playbook.model_validate(json.loads(file.read_text(encoding="utf-8")))
    except OSError as exc:
        raise ValueError(f"SALES_PLAYBOOK_FILE could not be read: {file}") from exc
    except (json.JSONDecodeError, ValidationError) as exc:
        raise ValueError(f"SALES_PLAYBOOK_FILE is not valid ({file}): {exc}") from exc
