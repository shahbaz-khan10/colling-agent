"""The conversation's view of product knowledge (a `KnowledgeRetriever`).

For each customer message:
  1. Find products the message names (name, SKU or a distinctive name word).
  2. Otherwise use the product the conversation is about: the products the
     previous replies were based on (stored in their message meta), or the
     last product the customer named. This resolves "how much is it?".
  3. Semantic search over the chunk index (the focus product's name is
     added to short follow-ups so the search has context).
  4. Read the chosen products' rows *now* and build fact sheets: price, stock
     and offers come from the catalogue, never from the index.
  5. Add FAQ/document excerpts that matched, and notes when the question is
     ambiguous or nothing matched.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from typing import Any

from app.ai.knowledge import KnowledgeSnippet
from app.core.config import Settings
from app.core.logging import get_logger
from app.knowledge.facts import priced
from app.knowledge.index import Hit, VectorIndex
from app.knowledge.service import KnowledgeService, chunk_source
from app.knowledge.text import mask_money
from app.models import ChunkKind

logger = get_logger("app.knowledge.retriever")

_EXCERPT_KINDS = (ChunkKind.FAQ, ChunkKind.DOCUMENT)
_EXCERPT_CHARS = 600
_MAX_EXCERPTS = 3
_CATALOGUE_NAMES = 15  # up to this many products, every turn lists the whole range with prices
# A question about a detail of one product (needs to know which product).
_DETAIL_QUESTION = re.compile(
    r"\b(?:price|cost|how much|discount|offer|deal|sale|stock|available|availability|warranty|"
    r"spec\w*|feature\w*|battery|size|weight|colou?rs?|deliver\w*)\b",
    re.I,
)
# Words that point back to something already discussed.
_REFERENCE = re.compile(r"\b(?:it|its|it's|this|that|these|those|they|them|one|same)\b", re.I)


def _role(message: Any) -> str:
    role = getattr(message, "role", None)
    return getattr(role, "value", role) or ""


class ProductKnowledgeRetriever:
    def __init__(self, service: KnowledgeService, settings: Settings) -> None:
        self.service = service
        self.settings = settings

    def _focus(self, index: VectorIndex, history: Sequence[Any]) -> list[uuid.UUID]:
        """Products the conversation was most recently about."""
        for message in reversed(history):
            role = _role(message)
            if role == "assistant":
                meta = getattr(message, "meta", None) or {}
                # The product the previous answer was mainly about.
                for source in meta.get("knowledge_sources") or []:
                    if source.get("primary") and source.get("product_id"):
                        try:
                            pid = uuid.UUID(str(source["product_id"]))
                        except ValueError:
                            continue
                        if pid in index.products:
                            return [pid]
            elif role == "user":
                named = index.named_products(getattr(message, "content", "") or "")
                if named:
                    return named[:1]
        return []

    async def retrieve(
        self, query: str, *, conversation_id: uuid.UUID, history: Sequence[Any] = ()
    ) -> list[KnowledgeSnippet]:
        if not self.settings.knowledge_enabled:
            return []
        index = await self.service.index()
        if not index.products and not index.chunks:
            return []  # empty catalogue: the default "nothing is verified" prompt applies
        named = index.named_products(query)
        focus = [] if named else self._focus(index, history)
        if focus and not _REFERENCE.search(query) and await self._about_another(index, query, focus[0]):
            focus = []  # "tell me about the SUV" after talking about a hatchback

        search_text = query
        if focus and (len(query.split()) <= 12 or _REFERENCE.search(query)):
            search_text = f"{index.products[focus[0]].name}: {query}"
        vector = await self.service.embed_query(search_text)
        hits = index.search(
            search_text, vector, limit=self.settings.knowledge_top_k, min_score=self.settings.knowledge_min_score
        )

        hit_products: list[uuid.UUID] = []
        best: dict[uuid.UUID, float] = {}
        for h in hits:
            pid = h.chunk.product_id
            if pid is not None and pid not in best:
                best[pid] = h.score
                hit_products.append(pid)

        notes: list[KnowledgeSnippet] = []
        # The product this turn is mainly about (remembered for follow-ups).
        primary: uuid.UUID | None = (named or focus or [None])[0]
        if primary is None and hit_products and (
            len(hit_products) == 1 or best[hit_products[0]] - best[hit_products[1]] >= 0.03
        ):
            primary = hit_products[0]
        if named:
            chosen = named + [p for p in hit_products if p not in named]
        elif focus:
            chosen = focus + [p for p in hit_products if p not in focus]
        else:
            chosen = hit_products
            if (
                len(hit_products) >= 2
                and _DETAIL_QUESTION.search(query)
                and best[hit_products[0]] - best[hit_products[1]] < 0.03
            ):
                names = ", ".join(index.products[p].name for p in hit_products[:3] if p in index.products)
                notes.append(
                    KnowledgeSnippet(
                        text=f"The customer has not said which product they mean. Possible products: {names}. "
                        "Ask which one before giving its details.",
                        source="retrieval:ambiguous",
                        kind="note",
                    )
                )
        chosen = chosen[: self.settings.knowledge_max_products]

        snippets: list[KnowledgeSnippet] = []
        for sheet in await self.service.fact_sheets(chosen):
            snippets.append(
                KnowledgeSnippet(
                    text=sheet.text,
                    source=f"product:{sheet.product_id}",
                    kind="fact",
                    product_id=sheet.product_id,
                    prices=tuple(sheet.prices),
                    discounts=tuple(sheet.discounts),
                    in_stock=sheet.in_stock,
                    meta={
                        "name": sheet.name,
                        "primary": sheet.product_id == str(primary),
                        "price_quotable": sheet.price_quotable,
                        "stock_current": sheet.stock_current,
                    },
                )
            )
        snippets += self._excerpts(hits, chosen)
        if not snippets:
            notes.append(
                KnowledgeSnippet(
                    text="The product catalogue has no information that matches this message. If the customer "
                    "asks about a product detail, say you don't have that information.",
                    source="retrieval:no_match",
                    kind="note",
                )
            )
        if overview := await self._range(index):
            notes.append(overview)
        logger.debug(
            "Knowledge retrieved",
            extra={
                "conversation_id": str(conversation_id),
                "named": len(named),
                "focus": len(focus),
                "hits": len(hits),
                "products": len(chosen),
                "mode": "vector" if vector is not None else "keyword",
            },
        )
        return snippets + notes

    async def _about_another(self, index: VectorIndex, query: str, focus: uuid.UUID) -> bool:
        """The message, read on its own, is clearly about one other product."""
        hits = index.search(
            query, await self.service.embed_query(query),
            limit=self.settings.knowledge_top_k, min_score=self.settings.knowledge_min_score,
        )
        best: dict[uuid.UUID, float] = {}
        for h in hits:
            if h.chunk.product_id is not None:
                best.setdefault(h.chunk.product_id, h.score)
        ranked = sorted(best.items(), key=lambda kv: kv[1], reverse=True)
        if not ranked or ranked[0][0] == focus:
            return False
        # Text that many products share (the same FAQ) gives no clear winner.
        return len(ranked) == 1 or ranked[0][1] - ranked[1][1] >= 0.03

    async def _range(self, index: VectorIndex) -> KnowledgeSnippet | None:
        """Every product in one line each, so the model can name the range and suggest a cheaper one,
        and never says that nothing is for sale."""
        if not index.products or len(index.products) > _CATALOGUE_NAMES:
            if index.products:
                listed = sorted(p.name for p in index.products.values())
                names = ", ".join(listed[:_CATALOGUE_NAMES])
                return KnowledgeSnippet(
                    text=f"We sell many products, among them: {names}. Never say that we have no products.",
                    source="retrieval:catalogue", kind="note",
                )
            return None
        lines, prices = [], []
        sheets = sorted(await self.service.fact_sheets(list(index.products)), key=lambda x: (x.price is None, x.price or 0))
        for sheet in sheets:
            parts = [sheet.name]
            if sheet.category:
                parts.append(sheet.category)
            if sheet.price_quotable and sheet.price is not None:
                parts.append(priced(sheet.price, sheet.currency))
                prices.append(sheet.price)
            if sheet.available is False:
                parts.append("not available now")
            lines.append("- " + ", ".join(parts))
        return KnowledgeSnippet(
            text="OUR WHOLE RANGE (cheapest first):\n" + "\n".join(lines) + "\nIf asked what we sell, name a few that "
            "fit. If price or budget is a problem, suggest a cheaper one from this list. Never say that we have no "
            "products, and never say we lack a kind of product that is in this list.",
            source="retrieval:catalogue", kind="note", prices=tuple(prices),
        )

    def _excerpts(self, hits: list[Hit], chosen: list[uuid.UUID]) -> list[KnowledgeSnippet]:
        out: list[KnowledgeSnippet] = []
        for h in hits:
            if h.chunk.kind not in _EXCERPT_KINDS:
                continue  # descriptions/features/specs are already in the fact sheet
            if h.chunk.product_id is not None and h.chunk.product_id not in chosen:
                continue
            text = mask_money(h.chunk.text)
            if len(text) > _EXCERPT_CHARS:
                text = text[:_EXCERPT_CHARS].rsplit(" ", 1)[0] + "…"
            out.append(
                KnowledgeSnippet(
                    text=text,
                    source=chunk_source(h.chunk),
                    kind="excerpt",
                    product_id=str(h.chunk.product_id) if h.chunk.product_id else None,
                    meta={"score": h.score},
                )
            )
            if len(out) >= _MAX_EXCERPTS:
                break
        return out
