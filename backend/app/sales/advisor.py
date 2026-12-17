"""Products that fit the customer: the Phase 6 search and catalogue, plus the
customer's needs and budget. Everything it says about a product comes from the
product's current row; the language model only puts it into words."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from app.ai.knowledge import KnowledgeSnippet
from app.knowledge.facts import FactSheet, money
from app.knowledge.service import KnowledgeService
from app.sales import signals
from app.sales.playbook import Objection
from app.sales.scoring import ProductFit
from app.sales.state import NameFinder, SalesState

_CANDIDATES = 6
_SUGGEST = 2


@dataclass
class Advice:
    snippets: list[KnowledgeSnippet] = field(default_factory=list)
    fit: ProductFit | None = None
    suggested: list[str] = field(default_factory=list)


def as_snippet(sheet: FactSheet, *, primary: bool) -> KnowledgeSnippet:
    return KnowledgeSnippet(
        text=sheet.text, source=f"product:{sheet.product_id}", kind="fact", product_id=sheet.product_id,
        prices=tuple(sheet.prices), discounts=tuple(sheet.discounts), in_stock=sheet.in_stock,
        meta={
            "name": sheet.name, "primary": primary, "price_quotable": sheet.price_quotable,
            "stock_current": sheet.stock_current,
        },
    )


def _fit(sheet: FactSheet) -> ProductFit:
    return ProductFit(sheet.product_id, sheet.name, sheet.price, sheet.currency, sheet.available)


class SalesAdvisor:
    def __init__(self, knowledge: KnowledgeService, *, max_products: int) -> None:
        self.knowledge = knowledge
        self.max_products = max_products

    async def name_finder(self) -> NameFinder:
        index = await self.knowledge.index()
        return lambda text: [(str(pid), index.products[pid].name) for pid in index.named_products(text)]

    async def fit(self, state: SalesState) -> ProductFit | None:
        """The product under consideration: the chosen one, else the last one discussed."""
        pid = state.selected or next((p for p in reversed(state.discussed) if p not in state.rejected), None)
        if pid is None:
            return None
        sheets = await self.knowledge.fact_sheets([uuid.UUID(pid)])
        return _fit(sheets[0]) if sheets else None

    async def sheets(self, product_ids: list[str]) -> list[FactSheet]:
        return await self.knowledge.fact_sheets([uuid.UUID(p) for p in product_ids]) if product_ids else []

    def _affordable(self, state: SalesState, sheet: FactSheet) -> bool | None:
        b = state.budget
        if b is None or sheet.price is None or (b.currency and b.currency != sheet.currency):
            return None
        return sheet.price <= b.amount

    async def _candidates(self, query: str, exclude: set[str]) -> list[FactSheet]:
        index = await self.knowledge.index()
        s = self.knowledge.settings
        hits = index.search(query, await self.knowledge.embed_query(query), limit=40, min_score=s.knowledge_min_score)
        ids = list(dict.fromkeys(h.chunk.product_id for h in hits if h.chunk.product_id and str(h.chunk.product_id) not in exclude))
        return await self.knowledge.fact_sheets(ids[:_CANDIDATES])

    async def advise(self, text: str, state: SalesState, base: list[KnowledgeSnippet]) -> Advice:
        """`base`: what the normal retrieval found for this message."""
        in_base = [s.product_id for s in base if s.kind == "fact" and s.product_id]
        advice = Advice(fit=await self.fit(state))
        sheets: dict[str, FactSheet] = {}
        notes: list[str] = []

        compared: list[str] = []
        if signals.asks_comparison(text):
            compared = [p for p in reversed(state.discussed) if p not in state.rejected][:2]
            if len(compared) == 2:
                for sheet in await self.knowledge.fact_sheets([uuid.UUID(p) for p in compared]):
                    sheets[sheet.product_id] = sheet
                names = " and ".join(state.discussed[p] for p in reversed(compared))
                notes.append(
                    f"The customer is comparing {names}. Name the one or two listed differences that matter most"
                    + (" for their needs, and say which fits better and why. If" if state.current_needs else
                       ". They have not said what they need it for, so do not assume it. If") + " a detail is listed for only one of them, do not guess the other."
                )

        focus = None
        if len(compared) < 2:
            focus_id = advice.fit.product_id if advice.fit else None
            primary = next((s.product_id for s in base if s.meta.get("primary") and s.product_id), None)
            focus_id = focus_id or primary
            if focus_id:
                found = await self.knowledge.fact_sheets([uuid.UUID(focus_id)])
                focus = found[0] if found else None
        unavailable = focus is not None and focus.available is False
        too_expensive = focus is not None and self._affordable(state, focus) is False
        wants_cheaper = signals.asks_cheaper(text) or bool(
            {Objection.TOO_EXPENSIVE, Objection.WANTS_DISCOUNT} & set(state.open_objections)
        )
        if len(compared) < 2 and not state.human_requested and not state.declined and (
            unavailable or too_expensive or wants_cheaper or state.changed_requirements or signals.asks_recommendation(text)
            or (state.current_needs and not state.offered)
        ):
            replacing = focus is not None and (unavailable or too_expensive or wants_cheaper)
            wishes = " ".join(n.evidence.quote for n in state.current_needs[-4:])
            query = " ".join(x for x in (focus.name if replacing and focus and not wishes else "", wishes, text if not replacing else "",
                                         (focus.category or "") if replacing and focus else "") if x)
            exclude = set(state.rejected) | ({focus.product_id} if replacing and focus else set())
            found = await self._candidates(query or text, exclude)
            if replacing and focus and focus.category:
                found = [f for f in found if f.category == focus.category]
            if wants_cheaper and focus and focus.price is not None:
                found = [f for f in found if f.price is not None and f.currency == focus.currency and f.price < focus.price]
            usable = [f for f in found if f.available is not False]
            affordable = [f for f in usable if self._affordable(state, f) is not False]
            # Stable sort: the search order decides between equals.
            affordable.sort(key=lambda f: (self._affordable(state, f) is None, f.available is None))
            chosen = affordable[:_SUGGEST]
            for sheet in chosen:
                sheets[sheet.product_id] = sheet
            advice.suggested = [f.product_id for f in chosen]
            names = ", ".join(f.name for f in chosen)
            limit = money(state.budget.amount, state.budget.currency or (chosen or found or [focus])[0].currency) if (  # type: ignore[union-attr]
                state.budget and (chosen or found or focus)
            ) else ""

            if replacing and focus:
                why = "is not available" if unavailable else "is above the customer's budget" if too_expensive else "is more than they want to pay"
                if chosen:
                    notes.append(f"{focus.name} {why}. Say so, and suggest this alternative if it fits their needs: {names}. "
                        f"Say only what is listed for it; it does not have the features of {focus.name} unless they are listed.")
                else:
                    notes.append(
                        f"{focus.name} {why}, and the catalogue has no suitable "
                        f"{'alternative' if unavailable else 'cheaper alternative'}. Say that honestly; do not push."
                    )
            elif chosen:
                fits = " within their budget" if any(self._affordable(state, f) for f in chosen) else ""
                notes.append(f"Products that may fit what the customer said{fits}: {names}. Recommend only what really matches their needs.")
                if state.budget and any(self._affordable(state, f) is None for f in chosen):
                    notes.append("Some of these have no current price in the budget's currency: say that their price must be confirmed.")
            elif usable:
                nearest = min((f for f in usable if f.price is not None), key=lambda f: f.price or 0, default=None)
                if nearest:
                    sheets[nearest.product_id] = nearest
                    notes.append(
                        f"No matching product is within the customer's budget of {limit}. The least expensive match is "
                        f"{nearest.name}. Say honestly that it is above their budget; do not push."
                    )
            elif found:
                notes.append("The products that match are not available now. Say that honestly.")
                for sheet in found[:1]:
                    sheets[sheet.product_id] = sheet

        # Facts: what is being suggested or compared comes first, then the normal results.
        order = list(dict.fromkeys([*sheets, *in_base]))
        if not sheets and not notes:
            return advice
        keep = set(order[: max(self.max_products, len(sheets))])
        primary_id = next((s.product_id for s in base if s.meta.get("primary")), None) or (order[0] if order else None)
        if focus and focus.product_id in order:
            keep.add(focus.product_id)
        normal = [
            s for s in base
            if s.source != "retrieval:no_match" and (s.kind != "fact" or not s.product_id or s.product_id in keep)
        ]
        # The product the customer asked about stays first; suggestions follow it.
        first = [s for s in normal if s.kind == "fact" and s.product_id == primary_id]
        advice.snippets = first + [
            as_snippet(s, primary=pid == primary_id) for pid, s in sheets.items() if pid not in in_base
        ]
        advice.snippets += [s for s in normal if s not in first]
        if not sheets and not in_base:
            advice.snippets += [s for s in base if s.source == "retrieval:no_match"]
        advice.snippets += [KnowledgeSnippet(text=n, source="sales:advice", kind="note") for n in notes]
        return advice
