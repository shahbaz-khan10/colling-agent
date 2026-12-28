"""Catalogue fact sheets: the authoritative data the AI may quote.

A fact sheet is built from the product row at answer time. It states the
price only when it is recent enough, lists only offers valid today, and says
explicitly when a detail is missing or must be confirmed, so the model has
an honest sentence to use instead of a guess. The same function returns the
exact amounts the guardrails will accept in the reply.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from app.knowledge.schemas import Offer
from app.models import Product, StockStatus

_CURRENCY_SYMBOL = {"USD": "$", "GBP": "£", "EUR": "€", "INR": "₹", "PKR": "Rs "}
_STOCK_TEXT = {
    StockStatus.IN_STOCK: "in stock",
    StockStatus.LOW_STOCK: "in stock, only a few left",
    StockStatus.OUT_OF_STOCK: "out of stock",
    StockStatus.PREORDER: "available for pre-order only, not in stock",
    StockStatus.DISCONTINUED: "discontinued, no longer sold",
}
_CENT = Decimal("0.01")


def money(amount: Decimal, currency: str) -> str:
    amount = amount.quantize(_CENT, rounding=ROUND_HALF_UP)
    text = f"{amount:,.2f}"
    if text.endswith(".00"):
        text = text[:-3]
    symbol = _CURRENCY_SYMBOL.get(currency)
    return f"{symbol}{text}" if symbol else f"{text} {currency}"


def spoken_money(amount: Decimal, currency: str) -> str | None:
    """Rupee amounts the way they are said: "Rs 38 lakh 90 thousand". None where that is not the custom.
    Small models get the conversion wrong, so it is done here and given to them ready to say."""
    if currency not in ("PKR", "INR") or amount < 100_000 or amount != amount.to_integral_value():
        return None
    value, parts = int(amount), []
    for size, word in ((10_000_000, "crore"), (100_000, "lakh"), (1000, "thousand")):
        if value >= size:
            parts.append(f"{value // size:,} {word}")
            value %= size
    if value:
        parts.append(str(value))
    return "Rs " + " ".join(parts)


def priced(amount: Decimal, currency: str) -> str:
    """The price as written, plus how to say it where that differs."""
    said = spoken_money(amount, currency)
    return f"{money(amount, currency)} (say: {said})" if said else money(amount, currency)


def _day(value: datetime) -> str:
    return value.strftime("%Y-%m-%d")


@dataclass
class FactSheet:
    product_id: str
    name: str
    text: str
    prices: list[Decimal] = field(default_factory=list)
    discounts: list[Decimal] = field(default_factory=list)
    in_stock: bool = False
    price_quotable: bool = False
    stock_current: bool = False
    current_offers: int = 0
    # For comparing products (Phase 7). `price`: what it costs now, after a current offer.
    price: Decimal | None = None
    currency: str = ""
    category: str | None = None
    available: bool | None = None  # None: must be confirmed


def build_fact_sheet(
    product: Product,
    *,
    now: datetime,
    price_max_age: timedelta,
    stock_max_age: timedelta,
    default_currency: str,
    related_names: list[str],
    detailed: bool = True,
) -> FactSheet:
    sheet = FactSheet(product_id=str(product.id), name=product.name, text="")
    head = f"PRODUCT: {product.name}"
    extras = [x for x in (f"SKU {product.sku}" if product.sku else None, product.category) if x]
    if extras:
        head += f" ({', '.join(extras)})"
    lines = [head]
    currency = product.currency or default_currency
    sheet.currency, sheet.category = currency, product.category

    # Price: quoted only when confirmed recently.
    if product.price is None:
        lines.append("- Price: not in the catalogue. Say the price needs to be confirmed; never estimate it.")
    elif product.price_updated_at is None or now - product.price_updated_at > price_max_age:
        lines.append(
            "- Price: the price on record is out of date. Do not quote it or its date; "
            "say the current price needs to be confirmed."
        )
    else:
        sheet.price_quotable = True
        sheet.price = product.price
        sheet.prices.append(product.price)
        lines.append(f"- Price: {priced(product.price, currency)} (confirmed {_day(product.price_updated_at)}).")

    # Offers: only those valid today.
    current: list[Offer] = []
    for raw in product.offers or []:
        offer = Offer.model_validate(raw)
        if offer.is_current(now):
            current.append(offer)
    sheet.current_offers = len(current)
    if not current:
        lines.append("- Offers and discounts: none current. Do not offer or suggest a discount.")
    for offer in current:
        parts = [f'- Current offer: "{offer.title}"']
        before = len(sheet.prices)
        if offer.discount_percent is not None:
            pct = offer.discount_percent.normalize()
            parts.append(f"{pct:f}% off")
            sheet.discounts.append(offer.discount_percent)
            if sheet.price_quotable and product.price is not None:
                final = (product.price * (100 - offer.discount_percent) / 100).quantize(_CENT, ROUND_HALF_UP)
                sheet.prices.append(final)
                parts.append(f"price after the offer {priced(final, currency)}")
        elif offer.discount_amount is not None:
            parts.append(f"{money(offer.discount_amount, currency)} off")
            sheet.prices.append(offer.discount_amount)
            if sheet.price_quotable and product.price is not None:
                final = max(product.price - offer.discount_amount, Decimal(0))
                sheet.prices.append(final)
                parts.append(f"price after the offer {priced(final, currency)}")
        if sheet.price is not None and len(sheet.prices) > before:
            sheet.price = min(sheet.price, sheet.prices[-1])  # the price after this offer
        if offer.description:
            parts.append(offer.description)
        if offer.valid_until:
            parts.append(f"until {_day(offer.valid_until)}")
        lines.append(", ".join(parts) + ".")

    # Stock: stated only when it is tracked and recent.
    status = product.stock_status
    if status in (StockStatus.NOT_TRACKED, None):
        lines.append("- Stock: not tracked. Say availability needs to be confirmed.")
    elif status is not StockStatus.DISCONTINUED and (
        product.stock_updated_at is None or now - product.stock_updated_at > stock_max_age
    ):
        lines.append("- Stock: the stock information is out of date. Say availability needs to be confirmed.")
    else:
        sheet.stock_current = True
        sheet.available = status in (StockStatus.IN_STOCK, StockStatus.LOW_STOCK)
        sheet.in_stock = status in (StockStatus.IN_STOCK, StockStatus.LOW_STOCK)
        qty = f", {product.stock_quantity} units" if product.stock_quantity is not None and sheet.in_stock else ""
        when = f" (updated {_day(product.stock_updated_at)})" if product.stock_updated_at else ""
        lines.append(f"- Stock: {_STOCK_TEXT[status]}{qty}{when}.")

    if detailed:
        if product.description:
            desc = " ".join(product.description.split())
            lines.append(f"- Description: {desc[:400]}{'…' if len(desc) > 400 else ''}")
        if product.features:
            lines.append(f"- Features: {'; '.join(product.features[:12])}.")
        if product.specifications:
            specs = "; ".join(f"{s['name']}: {s['value']}" for s in product.specifications[:15])
            lines.append(f"- Specifications: {specs}.")
        if getattr(product, "benefits", None):
            lines.append(f"- Benefits for the customer: {'; '.join(product.benefits[:8])}.")
        if getattr(product, "target_audience", None):
            lines.append(f"- Meant for: {'; '.join(product.target_audience[:6])}.")
        if product.limitations:
            lines.append(f"- Limitations: {'; '.join(product.limitations[:8])}.")
        if getattr(product, "terms", None):
            lines.append(f"- Terms and conditions: {'; '.join(product.terms[:6])}.")
        if related_names:
            lines.append(f"- Related products: {', '.join(related_names)}.")
    sheet.text = "\n".join(lines)
    return sheet
