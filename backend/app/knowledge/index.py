"""In-memory vector index over `knowledge_chunks`.

Embeddings are stored in PostgreSQL (`real[]`), the database the project
already runs; no separate vector database is added. On search the index
compares a cheap signature of the table with the one it loaded and reloads
when chunks or products changed. Similarity is a dot product of unit
vectors (cosine) in NumPy: about a millisecond for tens of thousands of
chunks. Past that, move the column to pgvector (see docs/ARCHITECTURE.md).
"""

from __future__ import annotations

import math
import uuid
from collections import Counter
from dataclasses import dataclass, field

import numpy as np

from app.knowledge.text import tokens
from app.models import ChunkKind


@dataclass
class IndexedChunk:
    id: uuid.UUID
    kind: ChunkKind
    text: str
    product_id: uuid.UUID | None  # own product, or the product of its document
    document_id: uuid.UUID | None
    document_title: str | None
    page: int | None
    terms: frozenset[str]


@dataclass
class ProductEntry:
    id: uuid.UUID
    name: str
    sku: str | None
    aliases: tuple[str, ...]  # lower-case strings that identify it in a question


@dataclass
class Hit:
    chunk: IndexedChunk
    score: float
    vector_score: float | None
    keyword_score: float


@dataclass
class VectorIndex:
    model: str
    signature: tuple[object, ...]
    chunks: list[IndexedChunk] = field(default_factory=list)
    products: dict[uuid.UUID, ProductEntry] = field(default_factory=dict)
    matrix: np.ndarray | None = None  # rows of unit vectors
    rows: list[int] = field(default_factory=list)  # matrix row -> chunk index
    idf: dict[str, float] = field(default_factory=dict)

    @classmethod
    def build(
        cls,
        *,
        model: str,
        signature: tuple[object, ...],
        chunks: list[tuple[IndexedChunk, list[float] | None]],
        products: list[ProductEntry],
    ) -> VectorIndex:
        index = cls(model=model, signature=signature, products={p.id: p for p in products})
        vectors: list[list[float]] = []
        dims: int | None = None
        for i, (chunk, vector) in enumerate(chunks):
            index.chunks.append(chunk)
            if vector is not None and (dims is None or len(vector) == dims):
                dims = len(vector)
                vectors.append(vector)
                index.rows.append(i)
        if vectors:
            index.matrix = np.asarray(vectors, dtype=np.float32)
        df: Counter[str] = Counter()
        for chunk in index.chunks:
            df.update(chunk.terms)
        n = max(len(index.chunks), 1)
        index.idf = {t: math.log(1 + n / c) for t, c in df.items()}
        return index

    @property
    def dimensions(self) -> int | None:
        return None if self.matrix is None else int(self.matrix.shape[1])

    def _keyword(self, query_terms: list[str], chunk: IndexedChunk) -> float:
        if not query_terms:
            return 0.0
        default = math.log(1 + max(len(self.chunks), 1))
        total = sum(self.idf.get(t, default) for t in query_terms)
        hit = sum(self.idf.get(t, default) for t in query_terms if t in chunk.terms)
        return hit / total if total else 0.0

    def search(
        self,
        query: str,
        query_vector: list[float] | None,
        *,
        limit: int,
        min_score: float,
        product_id: uuid.UUID | None = None,
    ) -> list[Hit]:
        """Relevant chunks, best first. With a query vector the score is the cosine
        similarity plus a small keyword bonus; without one (embeddings unavailable)
        it is the keyword score alone."""
        query_terms = list(dict.fromkeys(tokens(query)))
        vector_scores: dict[int, float] = {}
        use_vectors = query_vector is not None and self.matrix is not None
        if use_vectors:
            assert self.matrix is not None and query_vector is not None
            if len(query_vector) != self.matrix.shape[1]:
                use_vectors = False
            else:
                sims = self.matrix @ np.asarray(query_vector, dtype=np.float32)
                vector_scores = {self.rows[r]: float(s) for r, s in enumerate(sims)}
        hits: list[Hit] = []
        for i, chunk in enumerate(self.chunks):
            if product_id is not None and chunk.product_id != product_id:
                continue
            kw = self._keyword(query_terms, chunk)
            vec = vector_scores.get(i)
            if use_vectors:
                if vec is None:
                    # Not embedded yet: only a strong keyword match counts.
                    if kw < 0.6:
                        continue
                    score = min_score + 0.1 * kw
                else:
                    if vec < min_score and kw < 0.6:
                        continue
                    score = vec + 0.1 * kw
            else:
                if kw < 0.34:
                    continue
                score = kw
            hits.append(Hit(chunk, round(score, 4), None if vec is None else round(vec, 4), round(kw, 4)))
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:limit]

    def named_products(self, text: str) -> list[uuid.UUID]:
        """Products the text names (full name, SKU, or a word unique to the name)."""
        lowered = f" {' '.join(tokens(text))} "
        raw = text.lower()
        found: list[tuple[int, uuid.UUID]] = []
        for product in self.products.values():
            for alias in product.aliases:
                pos = raw.find(alias) if not alias.isalnum() or " " in alias else lowered.find(f" {alias} ")
                if pos >= 0:
                    found.append((pos, product.id))
                    break
        found.sort()
        return [pid for _, pid in found]


_GENERIC = frozenset(
    """pro plus max mini lite ultra new the and with for edition series model version wireless smart
    premium basic standard classic plan package service
    family city home office school travel comfort sport sports daily urban""".split()
)


def product_aliases(name: str, sku: str | None, all_names: list[str]) -> tuple[str, ...]:
    """The full name, the SKU, and the words that pick out this product.

    Aliases are model-like words (letters and digits, e.g. "X200") and the
    first name word no other product uses (e.g. "AeroRun" in "Acme AeroRun
    Earbuds" when "Acme" is shared). Later words are usually the product type
    ("Earbuds"): "do you have earbuds?" does not name a product.
    """
    aliases = [" ".join(name.lower().split())]
    if sku:
        aliases.append(sku.lower())
    others: Counter[str] = Counter()
    for other in all_names:
        others.update(set(tokens(other)))
    first_unique_found = False
    for word in tokens(name):
        if word in _GENERIC or word.isdigit() or len(word) < 3 or others[word] != 1:
            continue
        model_like = any(c.isdigit() for c in word) and any(c.isalpha() for c in word)
        if model_like or (not first_unique_found and len(word) >= 4):
            aliases.append(word)
        first_unique_found = True
    return tuple(dict.fromkeys(aliases))
