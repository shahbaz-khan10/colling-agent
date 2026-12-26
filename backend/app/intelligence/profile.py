"""The ideal customer profile (ICP).

Every finding carries a `basis`:
  seller           given by the seller or chosen by the user: an input, not research
  catalogue        read from the product's catalogue entry
  ai_assumption    suggested by the local model: unverified until someone checks it
  rule_assumption  suggested by built-in rules (when the model is unavailable): unverified

The model never sees the internet, so nothing it writes is presented as a fact. Contact
details, links and figures the catalogue does not contain are removed from its answer."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from app.ai.providers import ChatMessage, LLMError
from app.ai.services.llm_service import LLMService
from app.core.logging import get_logger
from app.intelligence.analysis import ProductFacts, keywords

logger = get_logger("app.intelligence")

SIZES = ("1-10", "11-50", "51-200", "201-1000", "1000+")
SECTIONS = (
    "industries", "company_types", "company_sizes", "locations", "departments", "decision_makers",
    "customer_problems", "benefits", "competitors",
)
UNVERIFIED = ("ai_assumption", "rule_assumption")

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_URL = re.compile(r"https?://|www\.|\b[\w-]+\.(?:com|net|org|io|pk|in|co|ae|uk)\b", re.I)
_PHONE = re.compile(r"\+?\d[\d\s().-]{6,}\d")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


def item(value: str, reason: str, basis: str) -> dict[str, str]:
    return {"value": value, "reason": reason, "basis": basis}


@dataclass
class Profile:
    sections: dict[str, list[dict[str, str]]]
    fit_summary: dict[str, str] | None
    keywords: list[str]
    generator: str  # "ai" | "rules"
    model: str | None = None
    warnings: list[str] = field(default_factory=list)


def unsupported(text: str, known: str) -> str | None:
    """Why a model-written line must not be kept, if it must not."""
    if _EMAIL.search(text) or _PHONE.search(text):
        return "contact details"
    if _URL.search(text):
        return "a web address"
    known_numbers = set(_NUMBER.findall(known))
    if any(n not in known_numbers for n in _NUMBER.findall(text) if len(n.replace(".", "").replace(",", "")) >= 2):
        return "a figure the catalogue does not contain"
    return None


def _merge(first: list[dict[str, str]], more: list[dict[str, str]], limit: int = 10) -> list[dict[str, str]]:
    seen = {i["value"].lower() for i in first}
    out = list(first)
    for i in more:
        if i["value"].lower() not in seen:
            seen.add(i["value"].lower())
            out.append(i)
    return out[:limit]


def given(facts: ProductFacts, country: str, industries: list[str]) -> dict[str, list[dict[str, str]]]:
    """What the seller and the user said: always first, never replaced by a guess."""
    s: dict[str, list[dict[str, str]]] = {k: [] for k in SECTIONS}
    s["industries"] = [item(i, "Chosen by you as a focus for this report", "seller") for i in industries]
    s["industries"] += [item(t, "The seller's own target market", "seller") for t in facts.seller("target_market")]
    s["locations"] = [item(country, "The target country you chose", "seller")]
    s["customer_problems"] = [item(p, "The seller says the product solves this", "seller") for p in facts.seller("problems_solved")]
    s["benefits"] = [item(b, "The seller's stated unique benefit", "seller") for b in facts.seller("unique_benefits")]
    s["benefits"] += [item(f, "Listed as a feature in the catalogue", "catalogue") for f in facts.features[:6]]
    s["competitors"] = [item(c, "Named by the seller", "seller") for c in facts.seller("competitors")]
    return s


# --- built-in rules (no model) ------------------------------------------------------------

_RULES: list[tuple[str, re.Pattern[str], dict[str, list[str]]]] = [
    (
        "vehicles",
        re.compile(r"\b(car|cars|vehicle|sedan|hatchback|suv|pickup|mpv|motors?|ev)\b", re.I),
        {
            "industries": ["Logistics and delivery", "Car rental", "Ride-hailing fleets", "Corporate fleets"],
            "company_types": ["Fleet operators", "Car rental companies", "Companies giving staff vehicles"],
            "departments": ["Fleet management", "Procurement", "Administration"],
            "decision_makers": ["Fleet manager", "Procurement manager", "Operations director"],
            "customer_problems": ["Ageing or costly vehicles to run", "Need for more vehicles as the fleet grows"],
        },
    ),
    (
        "electronics",
        re.compile(r"\b(earbuds?|headphones?|audio|watch|wearable|fitness)\b", re.I),
        {
            "industries": ["Electronics retail", "Corporate gifting", "Gyms and fitness centres"],
            "company_types": ["Electronics resellers", "Companies buying staff or client gifts", "Fitness centres"],
            "departments": ["Purchasing", "Human resources", "Marketing"],
            "decision_makers": ["Purchasing manager", "HR manager", "Store owner"],
            "customer_problems": ["Products to resell", "Gifts for staff or clients"],
        },
    ),
    (
        "software and sales tools",
        re.compile(r"\b(software|saas|crm|ai|automation|calling|call|agent|platform|app)\b", re.I),
        {
            "industries": ["Car dealerships", "Real estate agencies", "Insurance", "Call centres", "Education"],
            "company_types": ["Businesses with inbound or outbound sales teams", "Customer service teams"],
            "departments": ["Sales", "Customer service", "Operations"],
            "decision_makers": ["Head of sales", "Operations manager", "Owner or managing director"],
            "customer_problems": ["Missed or slow follow-up of leads", "High cost of calling staff"],
        },
    ),
]


def by_rules(facts: ProductFacts, base: dict[str, list[dict[str, str]]]) -> Profile:
    text = facts.text()
    sections = {k: list(v) for k, v in base.items()}
    warnings = ["The local AI model was not used, so the profile comes from built-in rules: check every suggestion."]
    matched = False
    for label, pattern, found in _RULES:
        if pattern.search(text):
            matched = True
            for key, values in found.items():
                reason = f"Usual buyers of {label}: a general rule, not research about this product"
                sections[key] = _merge(sections[key], [item(v, reason, "rule_assumption") for v in values])
    if not matched:
        warnings.append("No built-in rule matches this product: add the target market to get suggestions.")
    if matched and not sections["company_sizes"]:
        sections["company_sizes"] = [item("11-50", "Small and medium companies usually decide quickly", "rule_assumption"),
                                     item("51-200", "Small and medium companies usually decide quickly", "rule_assumption")]
    return Profile(sections, None, keywords(text, limit=15), "rules", warnings=warnings)


# --- the local model ----------------------------------------------------------------------

_LIST = {"type": "array", "items": {"type": "object", "properties": {"value": {"type": "string"}, "reason": {"type": "string"}}, "required": ["value", "reason"]}}
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        **{k: _LIST for k in SECTIONS if k != "company_sizes"},
        "company_sizes": {"type": "array", "items": {"type": "object", "properties": {"value": {"type": "string", "enum": list(SIZES)}, "reason": {"type": "string"}}, "required": ["value", "reason"]}},
        "fit_summary": {"type": "string"},
        "keywords": {"type": "array", "items": {"type": "string"}},
    },
    "required": [*SECTIONS, "fit_summary", "keywords"],
}

INSTRUCTIONS = """You help a seller decide which kinds of companies to research as possible buyers of one product.
Use only the product information given. You cannot see the internet: everything you suggest is an assumption
that a person will check, so never present it as a fact, never name a statistic or a market figure, and never
write e-mail addresses, phone numbers, web addresses or names of private persons.
For each list give 3 to 6 short items, each with a one-sentence reason tied to the product information.
- industries: kinds of businesses that could need this product. If focus industries are given, stay within them.
- company_types: more precise kinds of companies within those industries.
- company_sizes: employee ranges, only from: 1-10, 11-50, 51-200, 201-1000, 1000+.
- locations: cities or regions inside the target country only.
- departments and decision_makers: job roles (not names) that buy or decide.
- customer_problems: business problems these companies may have that the product addresses.
- benefits: how the product helps them, from its description and features only.
- competitors: kinds of alternatives the buyer may use today; name a brand only if it is in the product information.
- fit_summary: two sentences on why these customers fit.
- keywords: 6 to 12 search terms for finding such companies in public business directories.
Answer in English, as JSON."""


def _checked(raw: dict[str, Any], known: str, base: dict[str, list[dict[str, str]]], warnings: list[str]) -> dict[str, list[dict[str, str]]]:
    sections = {k: list(v) for k, v in base.items()}
    removed = 0
    for key in SECTIONS:
        found = []
        for entry in raw.get(key) or []:
            if not isinstance(entry, dict):
                continue
            value = " ".join(str(entry.get("value", "")).split())[:120]
            reason = " ".join(str(entry.get("reason", "")).split())[:300]
            if not value or (key == "company_sizes" and value not in SIZES):
                continue
            # A size range is one of SIZES, so its numbers are not claims.
            if (key != "company_sizes" and unsupported(value, known)) or unsupported(reason, known):
                removed += 1
                continue
            found.append(item(value, reason or "Suggested by the AI", "ai_assumption"))
        sections[key] = _merge(sections[key], found)
    if removed:
        warnings.append(f"{removed} AI suggestion(s) were removed: they contained contact details, links or unsupported figures.")
    return sections


async def build_profile(
    facts: ProductFacts, country: str, industries: list[str], llm: LLMService | None
) -> Profile:
    base = given(facts, country, industries)
    if llm is None:
        return by_rules(facts, base)
    if not facts.enough_for_ai:
        profile = by_rules(facts, base)
        profile.warnings.insert(0, "The product has no description or features, so the AI was not asked: it could only guess from the name.")
        return profile
    known = facts.text()
    ask = f"{known}\n\nTarget country: {country}\nFocus industries: {', '.join(industries) or 'none given, suggest them'}"
    try:
        result, _ = await llm.generate(
            [ChatMessage("system", INSTRUCTIONS), ChatMessage("user", ask)],
            options=llm.options(temperature=0.2, max_tokens=1400, response_schema=SCHEMA, enable_thinking=False),
        )
        raw = json.loads(result.content)
        if not isinstance(raw, dict):
            raise ValueError("not an object")
    except (LLMError, ValueError) as exc:
        logger.warning("product profile: model unusable, using rules", extra={"error": str(exc)[:200]})
        profile = by_rules(facts, base)
        profile.warnings.insert(0, "The AI model did not answer usably, so built-in rules were used.")
        return profile
    warnings: list[str] = []
    sections = _checked(raw, known + " " + country, base, warnings)
    fit = " ".join(str(raw.get("fit_summary", "")).split())[:600]
    fit_item = item(fit, "Written by the AI from the product information", "ai_assumption") if fit and not unsupported(fit, known) else None
    words = [w for w in (" ".join(str(k).split())[:60] for k in raw.get("keywords") or []) if w and not unsupported(w, known)]
    if not sections["industries"]:
        warnings.append("No target industries could be suggested: add the seller's target market.")
    return Profile(sections, fit_item, list(dict.fromkeys(words))[:12] or keywords(known, limit=12), "ai", result.model, warnings)
