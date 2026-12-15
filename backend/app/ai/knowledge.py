"""Interface for verified product knowledge.

The conversation service asks a `KnowledgeRetriever` for snippets before
every reply. Snippets are injected into the system prompt as the *only*
facts the model may state. Each snippet also carries the exact values it
makes quotable (prices, discount percentages, "in stock"), and the
guardrails reject any price, discount or stock claim in the reply that no
snippet supports.

`NoKnowledgeRetriever` returns nothing, so the agent treats every product
detail as unknown. Phase 6 provides `ProductKnowledgeRetriever`
(`app/knowledge/retriever.py`), backed by the product catalogue.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal, Protocol

SnippetKind = Literal["fact", "excerpt", "note"]


@dataclass(frozen=True)
class KnowledgeSnippet:
    text: str
    # e.g. "product:<id>" or "document:<id>#p3"; stored with the reply for audit.
    source: str
    # fact = authoritative catalogue data; excerpt = searched text (background);
    # note = an instruction about the retrieval (e.g. "ask which product").
    kind: SnippetKind = "fact"
    product_id: str | None = None
    # Values this snippet makes quotable; the guardrails accept only these.
    prices: tuple[Decimal, ...] = ()
    discounts: tuple[Decimal, ...] = ()
    in_stock: bool = False
    meta: dict[str, Any] = field(default_factory=dict, compare=False, hash=False)


class KnowledgeRetriever(Protocol):
    async def retrieve(
        self, query: str, *, conversation_id: uuid.UUID, history: Sequence[Any] = ()
    ) -> list[KnowledgeSnippet]:
        """`history` holds the conversation's recent messages (oldest first), so a
        follow-up such as "how much is it?" can be resolved to the product discussed."""
        ...


class NoKnowledgeRetriever:
    async def retrieve(
        self, query: str, *, conversation_id: uuid.UUID, history: Sequence[Any] = ()
    ) -> list[KnowledgeSnippet]:
        return []
