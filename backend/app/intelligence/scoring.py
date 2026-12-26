"""Customer fit, 0-100, from six factors. Each factor keeps its points, its maximum and why.

Only evidence with a source link earns points; a finding without one is kept, marked
unverified, and worth nothing. The score says how well the public evidence fits the
profile: it is not a promise that the company will buy."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from urllib.parse import urlparse

from app.intelligence.analysis import STOP

CRITERIA = [
    {"factor": "industry_relevance", "max": 25, "how": "The company's industry matches a target industry (25), shares words with one (15), or its description does (8)"},
    {"factor": "product_suitability", "max": 20, "how": "Its description and evidence mention the problems, benefits or features of the product (8 / 14 / 20 for 1 / 2 / 3+ matches)"},
    {"factor": "evidence_of_need", "max": 25, "how": "Findings with a source link (12 / 19 / 25 for 1 / 2 / 3+); findings without a source count for nothing"},
    {"factor": "company_size_and_location", "max": 10, "how": "Size in the profile's ranges (6, unknown 2) and located in the target country (4)"},
    {"factor": "business_activity", "max": 10, "how": "Newest sourced finding is from the last 12 months (10), older (4), undated (5)"},
    {"factor": "contact_reliability", "max": 10, "how": "A business contact published on the company's own website (10), on another public page (6), without a source (2)"},
]
_NOISE = STOP | {"companies", "company", "services", "service", "industry", "industries", "sector", "agencies", "agency", "firms", "and"}
_WORD = re.compile(r"[a-z][a-z0-9]{2,}")


def _words(text: str) -> set[str]:
    return {re.sub(r"(?:ies|es|s)$", "", w) for w in _WORD.findall(text.lower()) if w not in _NOISE}


def _is_link(value: str | None) -> bool:
    return bool(value) and urlparse(value or "").scheme in ("http", "https") and bool(urlparse(value or "").netloc)


def _domain(url: str | None) -> str:
    host = urlparse(url or "").netloc.lower()
    return host[4:] if host.startswith("www.") else host


@dataclass
class Candidate:
    company_name: str
    industry: str | None = None
    country: str | None = None
    city: str | None = None
    company_size: str | None = None
    website: str | None = None
    description: str | None = None
    evidence: list[dict[str, Any]] = field(default_factory=list)
    contact_channel: str | None = None
    contact_value: str | None = None
    contact_source_url: str | None = None


def _factor(points: int, maximum: int, reason: str) -> dict[str, Any]:
    return {"points": points, "max": maximum, "reason": reason}


def score(c: Candidate, report: dict[str, Any], today: date | None = None) -> tuple[int, dict[str, Any]]:
    today = today or date.today()
    profile = report["profile"]
    industries = [i["value"] for i in profile.get("industries", [])]
    sizes = {i["value"] for i in profile.get("company_sizes", [])}
    sourced = [e for e in c.evidence if _is_link(e.get("source_url"))]
    unsourced = [e for e in c.evidence if not _is_link(e.get("source_url"))]
    b: dict[str, Any] = {}

    # Industry
    ind = (c.industry or "").lower().strip()
    exact = next((i for i in industries if ind and (ind == i.lower() or ind in i.lower() or i.lower() in ind)), None)
    shared = next((i for i in industries if ind and _words(ind) & _words(i)), None)
    described = next((i for i in industries if _words(c.description or "") & _words(i)), None)
    if exact:
        b["industry_relevance"] = _factor(25, 25, f"Industry matches the target industry '{exact}'")
    elif shared:
        b["industry_relevance"] = _factor(15, 25, f"Industry is close to the target industry '{shared}'")
    elif described:
        b["industry_relevance"] = _factor(8, 25, f"The description mentions the target industry '{described}'")
    else:
        b["industry_relevance"] = _factor(0, 25, "Industry not given or not among the target industries")

    # Suitability: product words in what is known about the company
    product_terms = report.get("terms") or []
    seen = _words(" ".join([c.description or ""] + [str(e.get("finding", "")) for e in c.evidence]))
    hits = sorted({t for t in product_terms if t in seen})
    pts = 0 if not hits else 8 if len(hits) == 1 else 14 if len(hits) == 2 else 20
    b["product_suitability"] = _factor(pts, 20, f"Matches with the product: {', '.join(hits[:6])}" if hits else "Nothing known about the company matches the product's problems or features")

    # Evidence
    n = len(sourced)
    pts = 0 if n == 0 else 12 if n == 1 else 19 if n == 2 else 25
    reason = f"{n} finding(s) with a source link"
    if unsourced:
        reason += f"; {len(unsourced)} without a source (unverified, no points)"
    b["evidence_of_need"] = _factor(pts, 25, reason)

    # Size and location
    if c.company_size and c.company_size in sizes:
        size_pts, size_r = 6, f"size {c.company_size} is in the profile"
    elif c.company_size:
        size_pts, size_r = 0, f"size {c.company_size} is outside the profile ({', '.join(sorted(sizes)) or 'none set'})"
    else:
        size_pts, size_r = 2, "size unknown"
    target = str(report.get("country", "")).strip().lower()
    loc_pts = 4 if c.country and c.country.strip().lower() == target else 0
    loc_r = "in the target country" if loc_pts else ("not in the target country" if c.country else "country unknown")
    b["company_size_and_location"] = _factor(size_pts + loc_pts, 10, f"{size_r.capitalize()}; {loc_r}")

    # Activity
    dates = []
    for e in sourced:
        try:
            dates.append(date.fromisoformat(str(e.get("observed_on"))[:10]))
        except ValueError:
            pass
    if dates:
        newest = max(dates)
        recent = (today - newest).days <= 365
        b["business_activity"] = _factor(10 if recent else 4, 10, f"Newest sourced finding: {newest.isoformat()}" + ("" if recent else " (over a year ago)"))
    elif sourced:
        b["business_activity"] = _factor(5, 10, "Sourced findings have no date")
    else:
        b["business_activity"] = _factor(0, 10, "No sourced finding shows recent activity")

    # Contact
    if c.contact_channel and c.contact_value and _is_link(c.contact_source_url):
        official = bool(c.website) and _domain(c.contact_source_url).endswith(_domain(c.website))
        b["contact_reliability"] = _factor(10 if official else 6, 10, "Published on the company's own website" if official else "Published on another public page")
    elif c.contact_channel and c.contact_value:
        b["contact_reliability"] = _factor(2, 10, "Contact given without a source: unverified")
    else:
        b["contact_reliability"] = _factor(0, 10, "No published business contact")

    total = sum(f["points"] for f in b.values())
    return total, b


def grade(total: int) -> str:
    return "strong fit" if total >= 70 else "possible fit" if total >= 40 else "weak fit"


def product_terms(report_profile: dict[str, Any], product_text: str) -> list[str]:
    """Words that show a company may need the product: its problems, benefits and keywords."""
    parts = [i["value"] for k in ("customer_problems", "benefits") for i in report_profile.get(k, [])]
    terms = _words(" ".join(parts) + " " + product_text)
    return sorted(terms)[:200]
