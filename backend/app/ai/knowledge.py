"""Interface for verified product knowledge (RAG arrives in Phase 6).

The conversation service asks a `KnowledgeRetriever` for snippets before
every reply. Snippets are injected into the system prompt as the *only*
facts the model may state, and the guardrails relax the "no prices" rule
only when verified snippets were supplied.

Phase 2 ships `NoKnowledgeRetriever`, which returns nothing, so the agent
treats every product detail as unknown. Phase 6 will provide a retriever
backed by the product catalogue and a vector store.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class KnowledgeSnippet:
    text: str
    source: str  # e.g. "product:1234" or a document id; used for audit later


class KnowledgeRetriever(Protocol):
    async def retrieve(self, query: str, *, conversation_id: uuid.UUID) -> list[KnowledgeSnippet]: ...


class NoKnowledgeRetriever:
    async def retrieve(self, query: str, *, conversation_id: uuid.UUID) -> list[KnowledgeSnippet]:
        return []
