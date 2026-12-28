"""What the catalogue says about a product. Facts only: nothing is guessed here."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

# Seller-supplied market information (products.market): lists of short text.
MARKET_LISTS = ("target_market", "problems_solved", "competitors", "unique_benefits")
# Fields the analysis needs, with what is lost without them.
NEEDED = {
    "description": "what the product is",
    "features": "what it does",
    "price": "price and packages",
    "target_market": "who the seller sells to",
    "problems_solved": "the problems it solves",
    "competitors": "its competitors",
    "unique_benefits": "what makes it different",
}

_WORD = re.compile(r"[a-z][a-z0-9-]{2,}")
STOP = frozenset(
    """the and for with that this from your you our are was were has have had not but all any can will its it's into
    more most very also than then them they their there here what when which who how why our out over under about
    new best great good high low per one two three use used using made make makes help helps get gets just only each
    product products feature features price prices customer customers business businesses company companies year years
    model models available offer offers plus pro max mini""".split()
)


def keywords(*texts: str, limit: int = 40) -> list[str]:
    """Distinct content words, most frequent first (ties: first seen)."""
    counts: dict[str, int] = {}
    for t in texts:
        for w in _WORD.findall(t.lower()):
            if w not in STOP:
                counts[w] = counts.get(w, 0) + 1
    return [w for w, _ in sorted(counts.items(), key=lambda kv: -kv[1])][:limit]


def clean_list(value: Any, *, limit: int = 12, length: int = 200) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        text = " ".join(str(item).split())[:length]
        if text and text.lower() not in {x.lower() for x in out}:
            out.append(text)
    return out[:limit]


def clean_packages(value: Any) -> list[dict[str, str]]:
    out = []
    for item in value if isinstance(value, list) else []:
        if isinstance(item, dict) and str(item.get("name", "")).strip():
            out.append({k: " ".join(str(item.get(k) or "").split())[:200] for k in ("name", "price", "description")})
    return out[:10]


@dataclass
class ProductFacts:
    """One product as the catalogue and the seller describe it."""

    id: str
    name: str
    category: str | None
    description: str | None
    features: list[str]
    specifications: list[dict[str, str]]
    price: Decimal | None
    currency: str | None
    offers: list[dict[str, Any]]
    limitations: list[str]
    market: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def of(cls, product: Any) -> ProductFacts:
        return cls(
            id=str(product.id), name=product.name, category=product.category, description=product.description,
            features=list(product.features or []), specifications=list(product.specifications or []),
            price=product.price, currency=product.currency, offers=list(product.offers or []),
            limitations=list(product.limitations or []), market=_with_product_fields(product),
        )

    def seller(self, key: str) -> list[str]:
        return clean_list(self.market.get(key))

    @property
    def packages(self) -> list[dict[str, str]]:
        return clean_packages(self.market.get("packages"))

    def missing(self) -> list[str]:
        have = {
            "description": bool((self.description or "").strip()),
            "features": bool(self.features),
            "price": self.price is not None or bool(self.packages),
        } | {k: bool(self.seller(k)) for k in MARKET_LISTS}
        return [k for k in NEEDED if not have[k]]

    @property
    def completeness(self) -> int:
        return round(100 * (len(NEEDED) - len(self.missing())) / len(NEEDED))

    @property
    def enough_for_ai(self) -> bool:
        """Without a description or features the model would only be guessing from the name."""
        return bool((self.description or "").strip() or self.features)

    def text(self) -> str:
        """Everything known, for the model and for keyword matching."""
        parts = [f"Name: {self.name}"]
        if self.category:
            parts.append(f"Category: {self.category}")
        if self.description:
            parts.append(f"Description: {self.description}")
        if self.features:
            parts.append("Features: " + "; ".join(self.features))
        if self.specifications:
            parts.append("Specifications: " + "; ".join(f"{s.get('name')}: {s.get('value')}" for s in self.specifications))
        if self.price is not None:
            parts.append(f"Price: {self.price} {self.currency or ''}".strip())
        for p in self.packages:
            parts.append(f"Package: {p['name']} {p['price']} {p['description']}".strip())
        if self.limitations:
            parts.append("Limitations: " + "; ".join(self.limitations))
        for key in MARKET_LISTS:
            if self.seller(key):
                parts.append(f"{key.replace('_', ' ').capitalize()} (from the seller): " + "; ".join(self.seller(key)))
        return "\n".join(parts)

    def summary(self) -> dict[str, Any]:
        """The product section of the report: only catalogue and seller facts."""
        price = None
        if self.price is not None:
            price = f"{self.price:,.2f} {self.currency or ''}".strip()
        return {
            "name": self.name,
            "category": self.category,
            "description": self.description,
            "features": self.features[:15],
            "price": price,
            "packages": self.packages,
            "offers": [str(o.get("title", "")) for o in self.offers if o.get("title")][:5],
            "target_market": self.seller("target_market"),
            "problems_solved": self.seller("problems_solved"),
            "competitors": self.seller("competitors"),
            "unique_benefits": self.seller("unique_benefits"),
            "limitations": self.limitations[:10],
            "missing": [{"field": k, "why": NEEDED[k]} for k in self.missing()],
            "completeness": self.completeness,
        }


def _with_product_fields(product: Any) -> dict[str, Any]:
    """The seller's market notes, plus the benefits and audience entered on the product itself."""
    market = dict(product.market or {})
    for attr, key in (("benefits", "unique_benefits"), ("target_audience", "target_market")):
        extra = [x for x in (getattr(product, attr, None) or []) if x not in (market.get(key) or [])]
        if extra:
            market[key] = [*(market.get(key) or []), *extra][:12]
    return market
