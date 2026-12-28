"""Product catalogue and knowledge index: CRUD, import, embeddings, search.

The database layer is synchronous (like the conversation store), so every
database step runs in a worker thread. Embeddings are generated before the
database transaction; if the embedding model is unavailable, the data is
still saved and its chunks wait for `POST /knowledge/reindex`.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import PurePath
from typing import Any, TypeVar

import anyio
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.knowledge.embeddings import Embedder, EmbeddingError
from app.knowledge.facts import FactSheet, build_fact_sheet
from app.knowledge.importers import (
    ImportValidationError,
    ParsedProducts,
    detect_kind,
    parse_csv_products,
    parse_document,
    parse_json_products,
)
from app.knowledge.index import IndexedChunk, ProductEntry, VectorIndex, product_aliases
from app.knowledge.schemas import (
    DocumentList,
    DocumentRead,
    ImportResult,
    IndexStatus,
    KnowledgeHealth,
    ProductCreate,
    ProductFacts,
    ProductList,
    ProductRead,
    ProductUpdate,
    ReindexResult,
    SearchHit,
    SearchResponse,
)
from app.knowledge.text import ChunkDraft, content_hash, document_chunks, name_key, product_chunks, tokens
from app.models import KnowledgeChunk, KnowledgeDocument, Product

logger = get_logger("app.knowledge")
T = TypeVar("T")

# Fields whose change rebuilds the product's chunks (price, stock and offers are never indexed).
_DESCRIPTIVE = ("name", "category", "description", "features", "specifications", "faqs", "limitations",
                "benefits", "target_audience", "terms")
_LIST_FIELDS = {"features", "specifications", "faqs", "limitations", "benefits", "target_audience", "terms"}


class ProductNotFoundError(NotFoundError):
    code = "product_not_found"


class DocumentNotFoundError(NotFoundError):
    code = "document_not_found"


class ProductExistsError(ConflictError):
    code = "product_exists"


def _jsonable(data: ProductCreate | ProductUpdate, fields: set[str] | None = None) -> dict[str, Any]:
    # JSON-safe values for the JSONB columns; real types for the typed columns.
    typed = ("price", "price_updated_at", "stock_updated_at", "stock_status")
    return data.model_dump(mode="json", include=fields) | {
        k: getattr(data, k) for k in typed if fields is None or k in fields
    }


def _descriptive(product: Product | dict[str, Any]) -> dict[str, Any]:
    get = product.get if isinstance(product, dict) else partial(getattr, product)
    # Unset list columns are None before insert and [] after: hash them the same.
    return {k: (get(k) or ([] if k in _LIST_FIELDS else None)) for k in _DESCRIPTIVE}


@dataclass
class _Embedded:
    drafts: list[ChunkDraft]
    vectors: list[list[float] | None]


class KnowledgeService:
    def __init__(self, *, settings: Settings, embedder: Embedder, session_factory: Callable[[], Session]) -> None:
        self.settings = settings
        self.embedder = embedder
        self._session_factory = session_factory
        self._index: VectorIndex | None = None
        self._index_lock = asyncio.Lock()
        self._embed_error: str | None = None

    @property
    def model(self) -> str:
        return self.embedder.model

    async def _run(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        return await anyio.to_thread.run_sync(partial(fn, *args, **kwargs))

    def _now(self) -> datetime:
        return datetime.now(UTC)

    # --- embeddings -------------------------------------------------------------------

    async def embed_texts(self, texts: list[str]) -> list[list[float]] | None:
        """Vectors, or None when the embedding model is unavailable (logged, not raised)."""
        if not texts:
            return []
        try:
            vectors = await self.embedder.embed(texts)
        except EmbeddingError as exc:
            self._embed_error = exc.message
            logger.warning("Embedding failed; chunks stay pending", extra={"error": exc.message})
            return None
        self._embed_error = None
        return vectors

    async def _embed_drafts(self, drafts: list[ChunkDraft]) -> _Embedded:
        vectors = await self.embed_texts([d.text for d in drafts])
        return _Embedded(drafts, list(vectors) if vectors is not None else [None] * len(drafts))

    def _write_chunks(
        self, session: Session, embedded: _Embedded, *, product_id: uuid.UUID | None, document_id: uuid.UUID | None
    ) -> None:
        for position, (draft, vector) in enumerate(zip(embedded.drafts, embedded.vectors, strict=True)):
            session.add(
                KnowledgeChunk(
                    product_id=product_id,
                    document_id=document_id,
                    kind=draft.kind,
                    position=position,
                    page=draft.page,
                    text=draft.text,
                    embedding=vector,
                    embedding_model=self.model if vector is not None else None,
                )
            )

    # --- products ---------------------------------------------------------------------

    def _index_status(self, session: Session, *, product_id: uuid.UUID | None = None, document_id: uuid.UUID | None = None) -> IndexStatus:
        stmt = select(
            func.count(),
            func.count().filter(KnowledgeChunk.embedding_model == self.model),
        )
        if product_id is not None:
            stmt = stmt.where(KnowledgeChunk.product_id == product_id)
        if document_id is not None:
            stmt = stmt.where(KnowledgeChunk.document_id == document_id)
        total, embedded = session.execute(stmt).one()
        return IndexStatus(chunks=total, embedded=embedded, pending=total - embedded)

    def _read(self, session: Session, product: Product) -> ProductRead:
        read = ProductRead.model_validate(product)
        read.index = self._index_status(session, product_id=product.id)
        return read

    def _find_conflict(self, session: Session, name: str, sku: str | None, exclude: uuid.UUID | None = None) -> str | None:
        conditions = [Product.name_key == name_key(name)]
        if sku:
            conditions.append(Product.sku == sku)
        stmt = select(Product).where(or_(*conditions))
        if exclude is not None:
            stmt = stmt.where(Product.id != exclude)
        other = session.scalars(stmt).first()
        if other is None:
            return None
        if other.name_key == name_key(name):
            return f"A product named '{other.name}' already exists."
        return f"SKU '{sku}' is already used by '{other.name}'."

    def _apply(self, product: Product, values: dict[str, Any], now: datetime) -> None:
        old_price, old_stock = (product.price, product.currency), (product.stock_status, product.stock_quantity)
        for key, value in values.items():
            setattr(product, key, value)
        if "name" in values:
            product.name_key = name_key(product.name)
        if product.price is not None and product.currency is None:
            product.currency = self.settings.knowledge_default_currency
        # A changed price or stock is confirmed "now" unless the caller said when.
        if (product.price, product.currency) != old_price and "price_updated_at" not in values:
            product.price_updated_at = now if product.price is not None else None
        if product.price is not None and product.price_updated_at is None:
            product.price_updated_at = now
        if (product.stock_status, product.stock_quantity) != old_stock and "stock_updated_at" not in values:
            product.stock_updated_at = now

    def _set_values(self, data: ProductCreate | ProductUpdate, fields: set[str] | None) -> dict[str, Any]:
        values = _jsonable(data, fields)
        if fields is not None:
            values = {k: v for k, v in values.items() if k in fields}
        return values

    async def create_product(self, data: ProductCreate) -> ProductRead:
        def check(session: Session) -> None:
            if conflict := self._find_conflict(session, data.name, data.sku):
                raise ProductExistsError(conflict)

        await self._in_session(check)
        values = self._set_values(data, data.model_fields_set | {"name"})
        embedded = await self._embed_drafts(self._chunks_for(values))

        def write(session: Session) -> ProductRead:
            product = Product(name=data.name, name_key=name_key(data.name))
            self._apply(product, values, self._now())
            product.content_hash = content_hash(_descriptive(product))
            session.add(product)
            session.flush()
            self._write_chunks(session, embedded, product_id=product.id, document_id=None)
            session.flush()
            return self._read(session, product)

        result = await self._in_session(write, commit=True)
        self._invalidate()
        return result

    def _chunks_for(self, product: dict[str, Any]) -> list[ChunkDraft]:
        return product_chunks(product, max_chars=self.settings.knowledge_chunk_chars)

    async def update_product(self, product_id: uuid.UUID, data: ProductUpdate) -> ProductRead:
        fields = set(data.model_fields_set)
        values = self._set_values(data, fields)

        def load(session: Session) -> dict[str, Any]:
            product = self._get(session, product_id)
            if conflict := self._find_conflict(
                session, values.get("name", product.name), values.get("sku", product.sku), exclude=product.id
            ):
                raise ProductExistsError(conflict)
            return _descriptive(product)

        current = await self._in_session(load)
        merged = current | {k: v for k, v in values.items() if k in _DESCRIPTIVE}
        new_hash = content_hash(merged)
        embedded = await self._embed_drafts(self._chunks_for(merged)) if new_hash != content_hash(current) else None

        def write(session: Session) -> ProductRead:
            product = self._get(session, product_id, lock=True)
            self._apply(product, values, self._now())
            if embedded is not None:
                session.execute(delete(KnowledgeChunk).where(KnowledgeChunk.product_id == product.id))
                self._write_chunks(session, embedded, product_id=product.id, document_id=None)
            product.content_hash = content_hash(_descriptive(product))
            product.updated_at = self._now()
            session.flush()
            return self._read(session, product)

        result = await self._in_session(write, commit=True)
        self._invalidate()
        return result

    def _get(self, session: Session, product_id: uuid.UUID, *, lock: bool = False) -> Product:
        stmt = select(Product).where(Product.id == product_id)
        if lock:
            stmt = stmt.with_for_update()
        product = session.scalars(stmt).first()
        if product is None:
            raise ProductNotFoundError(f"Product {product_id} was not found.")
        return product

    async def get_product(self, product_id: uuid.UUID) -> ProductRead:
        return await self._in_session(lambda s: self._read(s, self._get(s, product_id)))

    async def list_products(
        self, *, q: str | None, category: str | None, active: bool | None, limit: int, offset: int
    ) -> ProductList:
        def run(session: Session) -> ProductList:
            stmt = select(Product)
            if q:
                like = f"%{q.strip()}%"
                stmt = stmt.where(or_(Product.name.ilike(like), Product.sku.ilike(like), Product.category.ilike(like)))
            if category:
                stmt = stmt.where(func.lower(Product.category) == category.strip().lower())
            if active is not None:
                stmt = stmt.where(Product.is_active.is_(active))
            total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
            rows = session.scalars(stmt.order_by(Product.name_key).limit(limit).offset(offset)).all()
            return ProductList(items=[self._read(session, p) for p in rows], total=total, limit=limit, offset=offset)

        return await self._in_session(run)

    async def delete_product(self, product_id: uuid.UUID) -> None:
        def run(session: Session) -> None:
            session.delete(self._get(session, product_id))

        await self._in_session(run, commit=True)
        self._invalidate()

    # --- import -----------------------------------------------------------------------

    async def import_file(
        self,
        *,
        filename: str,
        data: bytes,
        product_id: uuid.UUID | None,
        title: str | None,
        dry_run: bool,
    ) -> ImportResult:
        kind = detect_kind(filename, data)
        limit = self.settings.knowledge_max_import_rows
        if kind in ("json", "csv"):
            if product_id is not None:
                raise ImportValidationError("product_id applies to documents (PDF, DOCX, text), not to product lists.")
            parse = parse_json_products if kind == "json" else parse_csv_products
            parsed = await self._run(parse, data, max_rows=limit)
            if parsed.errors:
                raise ImportValidationError(
                    f"{len(parsed.errors)} problem(s) found; nothing was imported.",
                    details={"errors": [e.model_dump() for e in parsed.errors[:200]], "warnings": parsed.warnings},
                )
            return await self._import_products(parsed, dry_run=dry_run)
        parsed_doc = await self._run(parse_document, kind, data)
        return await self._import_document(
            parsed_doc, filename=filename, title=title, size=len(data), product_id=product_id, dry_run=dry_run
        )

    async def _import_products(self, parsed: ParsedProducts, *, dry_run: bool) -> ImportResult:
        def plan(session: Session) -> list[tuple[ProductCreate, Product | None]]:
            out: list[tuple[ProductCreate, Product | None]] = []
            for row in parsed.rows:
                existing = None
                if row.sku:
                    existing = session.scalars(select(Product).where(Product.sku == row.sku)).first()
                if existing is None:
                    existing = session.scalars(select(Product).where(Product.name_key == name_key(row.name))).first()
                if existing is not None and (conflict := self._find_conflict(session, row.name, row.sku, exclude=existing.id)):
                    raise ImportValidationError(
                        conflict, details={"errors": [{"row": None, "field": "name", "message": conflict}]}
                    )
                out.append((row, existing))
            return out

        planned = await self._in_session(plan)
        result = ImportResult(kind="products", dry_run=dry_run, created=0, updated=0, unchanged=0, warnings=parsed.warnings)
        # (row, existing id, values, descriptive content if chunks must be rebuilt)
        work: list[tuple[ProductCreate, uuid.UUID | None, dict[str, Any], dict[str, Any] | None]] = []
        for row, existing in planned:
            values = self._set_values(row, row.model_fields_set | {"name"})
            if existing is None:
                work.append((row, None, values, {k: values.get(k) for k in _DESCRIPTIVE}))
                result.created += 1
                continue
            # Compare typed values (Decimal("199") == Decimal("199.00"), offers as models).
            before = ProductRead.model_validate(existing)
            changed = any(getattr(before, k) != getattr(row, k) for k in values if hasattr(before, k))
            if not changed:
                result.unchanged += 1
                result.products.append(existing.id)
                continue
            merged = _descriptive(existing) | {k: v for k, v in values.items() if k in _DESCRIPTIVE}
            work.append((row, existing.id, values, merged if content_hash(merged) != existing.content_hash else None))
            result.updated += 1
        if dry_run:
            return result

        drafts_per_item = [self._chunks_for(desc) if desc is not None else [] for *_, desc in work]
        all_drafts = [d for drafts in drafts_per_item for d in drafts]
        vectors = await self.embed_texts([d.text for d in all_drafts])
        flat: list[list[float] | None] = list(vectors) if vectors is not None else [None] * len(all_drafts)

        def write(session: Session) -> list[uuid.UUID]:
            ids: list[uuid.UUID] = []
            now = self._now()
            pos = 0
            for (row, existing_id, values, desc), drafts in zip(work, drafts_per_item, strict=True):
                if existing_id is None:
                    product = Product(name=row.name, name_key=name_key(row.name))
                    session.add(product)
                else:
                    product = self._get(session, existing_id, lock=True)
                    product.updated_at = now
                self._apply(product, values, now)
                product.content_hash = content_hash(_descriptive(product))
                session.flush()
                if desc is not None:
                    session.execute(delete(KnowledgeChunk).where(KnowledgeChunk.product_id == product.id))
                    embedded = _Embedded(drafts, flat[pos : pos + len(drafts)])
                    pos += len(drafts)
                    self._write_chunks(session, embedded, product_id=product.id, document_id=None)
                ids.append(product.id)
            session.flush()
            return ids

        try:
            result.products += await self._in_session(write, commit=True)
        except IntegrityError as exc:
            raise ProductExistsError("Two products in the file or catalogue have the same name or SKU.") from exc
        self._invalidate()
        result.chunks = len(all_drafts)
        result.embedded = len(all_drafts) if vectors is not None else 0
        result.pending = result.chunks - result.embedded
        if result.pending:
            result.warnings.append("The embedding model is unavailable; run reindex once it is back.")
        return result

    async def _import_document(
        self,
        parsed: Any,
        *,
        filename: str,
        title: str | None,
        size: int,
        product_id: uuid.UUID | None,
        dry_run: bool,
    ) -> ImportResult:
        safe_name = PurePath(filename).name[:255] or "document"
        doc_title = (title or PurePath(safe_name).stem).strip()[:200] or safe_name
        digest = content_hash(parsed.text)

        def prepare(session: Session) -> tuple[str | None, KnowledgeDocument | None]:
            product_name = self._get(session, product_id).name if product_id is not None else None
            existing = session.scalars(
                select(KnowledgeDocument).where(
                    KnowledgeDocument.content_hash == digest,
                    KnowledgeDocument.product_id.is_(None) if product_id is None else KnowledgeDocument.product_id == product_id,
                )
            ).first()
            return product_name, existing

        product_name, existing = await self._in_session(prepare)
        result = ImportResult(kind="document", dry_run=dry_run, created=0, updated=0, unchanged=0)
        if existing is not None:
            result.unchanged = 1
            result.document = await self._in_session(lambda s: self._doc_read(s, s.get(KnowledgeDocument, existing.id)))
            return result
        drafts = document_chunks(
            parsed.pages, title=doc_title, max_chars=self.settings.knowledge_chunk_chars, product_name=product_name
        )
        result.created = 1
        result.chunks = len(drafts)
        if dry_run:
            return result
        embedded = await self._embed_drafts(drafts)

        def write(session: Session) -> DocumentRead:
            doc = KnowledgeDocument(
                product_id=product_id,
                title=doc_title,
                filename=safe_name,
                doc_type=parsed.doc_type,
                content="\f".join(parsed.pages),
                content_hash=digest,
                size_bytes=size,
                pages=len(parsed.pages) if parsed.doc_type.value == "pdf" else None,
            )
            session.add(doc)
            session.flush()
            self._write_chunks(session, embedded, product_id=None, document_id=doc.id)
            session.flush()
            return self._doc_read(session, doc)

        result.document = await self._in_session(write, commit=True)
        self._invalidate()
        result.embedded = sum(v is not None for v in embedded.vectors)
        result.pending = result.chunks - result.embedded
        if result.pending:
            result.warnings.append("The embedding model is unavailable; run reindex once it is back.")
        return result

    def _doc_read(self, session: Session, doc: KnowledgeDocument | None) -> DocumentRead:
        assert doc is not None
        read = DocumentRead.model_validate(doc)
        read.index = self._index_status(session, document_id=doc.id)
        return read

    async def list_documents(self, *, product_id: uuid.UUID | None) -> DocumentList:
        def run(session: Session) -> DocumentList:
            stmt = select(KnowledgeDocument).order_by(KnowledgeDocument.created_at.desc())
            if product_id is not None:
                stmt = stmt.where(KnowledgeDocument.product_id == product_id)
            docs = session.scalars(stmt).all()
            return DocumentList(items=[self._doc_read(session, d) for d in docs], total=len(docs))

        return await self._in_session(run)

    async def delete_document(self, document_id: uuid.UUID) -> None:
        def run(session: Session) -> None:
            doc = session.get(KnowledgeDocument, document_id)
            if doc is None:
                raise DocumentNotFoundError(f"Document {document_id} was not found.")
            session.delete(doc)

        await self._in_session(run, commit=True)
        self._invalidate()

    # --- reindex ----------------------------------------------------------------------

    async def reindex(self, *, product_id: uuid.UUID | None, force: bool) -> ReindexResult:
        started = time.perf_counter()

        def plan(session: Session) -> tuple[list[tuple[uuid.UUID, list[ChunkDraft]]], list[tuple[uuid.UUID, list[ChunkDraft]]], list[KnowledgeChunk]]:
            rebuild_products: list[tuple[uuid.UUID, list[ChunkDraft]]] = []
            rebuild_docs: list[tuple[uuid.UUID, list[ChunkDraft]]] = []
            stmt = select(Product)
            if product_id is not None:
                stmt = stmt.where(Product.id == product_id)
            products = session.scalars(stmt).all()
            if product_id is not None and not products:
                raise ProductNotFoundError(f"Product {product_id} was not found.")
            for p in products:
                has_chunks = session.scalar(select(func.count()).where(KnowledgeChunk.product_id == p.id))
                current = content_hash(_descriptive(p))
                if force or not has_chunks or p.content_hash != current:
                    rebuild_products.append((p.id, self._chunks_for(_descriptive(p))))
            doc_stmt = select(KnowledgeDocument)
            if product_id is not None:
                doc_stmt = doc_stmt.where(KnowledgeDocument.product_id == product_id)
            names = {p.id: p.name for p in session.scalars(select(Product)).all()}
            for d in session.scalars(doc_stmt).all():
                has_chunks = session.scalar(select(func.count()).where(KnowledgeChunk.document_id == d.id))
                if force or not has_chunks:
                    drafts = document_chunks(
                        d.content.split("\f"),  # pages
                        title=d.title,
                        max_chars=self.settings.knowledge_chunk_chars,
                        product_name=names.get(d.product_id) if d.product_id else None,
                    )
                    rebuild_docs.append((d.id, drafts))
            rebuilt = {pid for pid, _ in rebuild_products} | {did for did, _ in rebuild_docs}
            pending_stmt = select(KnowledgeChunk).where(
                or_(KnowledgeChunk.embedding.is_(None), KnowledgeChunk.embedding_model != self.model)
            )
            pending = [
                c for c in session.scalars(pending_stmt).all()
                if c.product_id not in rebuilt and c.document_id not in rebuilt
                and (product_id is None or c.product_id == product_id)
            ]
            return rebuild_products, rebuild_docs, pending

        rebuild_products, rebuild_docs, pending = await self._in_session(plan)
        texts = [d.text for _, ds in rebuild_products for d in ds] + [d.text for _, ds in rebuild_docs for d in ds]
        texts += [c.text for c in pending]
        vectors = await self.embed_texts(texts)
        flat: list[list[float] | None] = list(vectors) if vectors is not None else [None] * len(texts)

        def write(session: Session) -> None:
            pos = 0
            for pid, drafts in rebuild_products:
                session.execute(delete(KnowledgeChunk).where(KnowledgeChunk.product_id == pid))
                self._write_chunks(session, _Embedded(drafts, flat[pos : pos + len(drafts)]), product_id=pid, document_id=None)
                product = session.get(Product, pid)
                if product is not None:
                    product.content_hash = content_hash(_descriptive(product))
                pos += len(drafts)
            for did, drafts in rebuild_docs:
                session.execute(delete(KnowledgeChunk).where(KnowledgeChunk.document_id == did))
                self._write_chunks(session, _Embedded(drafts, flat[pos : pos + len(drafts)]), product_id=None, document_id=did)
                pos += len(drafts)
            for chunk in pending:
                vector = flat[pos]
                pos += 1
                if vector is not None:
                    row = session.get(KnowledgeChunk, chunk.id)
                    if row is not None:
                        row.embedding = vector
                        row.embedding_model = self.model

        await self._in_session(write, commit=True)
        self._invalidate()
        return ReindexResult(
            products=len(rebuild_products),
            documents=len(rebuild_docs),
            chunks=len(texts),
            embedded=len(texts) if vectors is not None else 0,
            pending=0 if vectors is not None else len(texts),
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
        )

    # --- index & search ---------------------------------------------------------------

    def _invalidate(self) -> None:
        self._index = None

    def _signature(self, session: Session) -> tuple[object, ...]:
        chunks = session.execute(select(func.count(), func.max(KnowledgeChunk.created_at))).one()
        products = session.execute(select(func.count(), func.max(Product.updated_at))).one()
        docs = session.execute(select(func.count(), func.max(KnowledgeDocument.updated_at))).one()
        return (self.model, *chunks, *products, *docs)

    def _load_index(self, session: Session, signature: tuple[object, ...]) -> VectorIndex:
        active = {p.id: p for p in session.scalars(select(Product).where(Product.is_active.is_(True))).all()}
        docs = {d.id: d for d in session.scalars(select(KnowledgeDocument)).all()}
        rows = session.scalars(select(KnowledgeChunk).order_by(KnowledgeChunk.id)).all()
        chunks: list[tuple[IndexedChunk, list[float] | None]] = []
        for c in rows:
            doc = docs.get(c.document_id) if c.document_id else None
            owner = c.product_id or (doc.product_id if doc else None)
            if c.product_id is not None and c.product_id not in active:
                continue  # inactive product
            if doc is not None and doc.product_id is not None and doc.product_id not in active:
                continue
            vector = list(c.embedding) if c.embedding is not None and c.embedding_model == self.model else None
            chunks.append(
                (
                    IndexedChunk(
                        id=c.id,
                        kind=c.kind,
                        text=c.text,
                        product_id=owner,
                        document_id=c.document_id,
                        document_title=doc.title if doc else None,
                        page=c.page,
                        terms=frozenset(tokens(c.text)),
                    ),
                    vector,
                )
            )
        names = [p.name for p in active.values()]
        entries = [ProductEntry(p.id, p.name, p.sku, product_aliases(p.name, p.sku, names)) for p in active.values()]
        return VectorIndex.build(model=self.model, signature=signature, chunks=chunks, products=entries)

    async def index(self) -> VectorIndex:
        async with self._index_lock:
            signature = await self._in_session(self._signature)
            if self._index is None or self._index.signature != signature:
                self._index = await self._in_session(self._load_index, signature)
            return self._index

    async def embed_query(self, text: str) -> list[float] | None:
        vectors = await self.embed_texts([text])
        return vectors[0] if vectors else None

    async def fact_sheets(self, product_ids: list[uuid.UUID]) -> list[FactSheet]:
        """Authoritative facts, read from the product rows now (never from the index)."""
        s = self.settings

        def run(session: Session) -> list[FactSheet]:
            rows = {p.id: p for p in session.scalars(select(Product).where(Product.id.in_(product_ids))).all()}
            catalogue = session.execute(select(Product.name, Product.name_key, Product.sku).where(Product.is_active.is_(True))).all()
            lookup = {key: name for name, key, _ in catalogue} | {sku.lower(): name for name, _, sku in catalogue if sku}
            now = self._now()
            sheets = []
            for pid in product_ids:
                p = rows.get(pid)
                if p is None or not p.is_active:
                    continue
                related = [lookup[r] for r in (name_key(x) for x in p.related) if r in lookup and lookup[r] != p.name]
                sheets.append(
                    build_fact_sheet(
                        p,
                        now=now,
                        price_max_age=timedelta(days=s.knowledge_price_max_age_days),
                        stock_max_age=timedelta(days=s.knowledge_stock_max_age_days),
                        default_currency=s.knowledge_default_currency,
                        related_names=related,
                    )
                )
            return sheets

        return await self._in_session(run)

    async def search(self, query: str, *, limit: int, product_id: uuid.UUID | None) -> SearchResponse:
        timing: dict[str, float] = {}
        t0 = time.perf_counter()
        index = await self.index()
        timing["index_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        t1 = time.perf_counter()
        vector = await self.embed_query(query) if index.chunks else None
        timing["embedding_ms"] = round((time.perf_counter() - t1) * 1000, 2)
        t2 = time.perf_counter()
        hits = index.search(
            query, vector, limit=limit, min_score=self.settings.knowledge_min_score, product_id=product_id
        )
        timing["search_ms"] = round((time.perf_counter() - t2) * 1000, 2)
        product_ids = list(dict.fromkeys([*index.named_products(query), *(h.chunk.product_id for h in hits if h.chunk.product_id)]))
        if product_id is not None:
            product_ids = [product_id]
        sheets = await self.fact_sheets(product_ids[: self.settings.knowledge_max_products])
        timing["total_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        return SearchResponse(
            query=query,
            mode="vector" if vector is not None and index.matrix is not None else "keyword",
            embedding_model=self.model if vector is not None else None,
            hits=[
                SearchHit(
                    chunk_id=h.chunk.id,
                    kind=h.chunk.kind,
                    text=h.chunk.text,
                    score=h.score,
                    vector_score=h.vector_score,
                    keyword_score=h.keyword_score,
                    product_id=h.chunk.product_id,
                    product_name=index.products[h.chunk.product_id].name if h.chunk.product_id in index.products else None,
                    document_id=h.chunk.document_id,
                    document_title=h.chunk.document_title,
                    page=h.chunk.page,
                    source=chunk_source(h.chunk),
                )
                for h in hits
            ],
            products=[
                ProductFacts(
                    product_id=uuid.UUID(s.product_id),
                    name=s.name,
                    text=s.text,
                    price_quotable=s.price_quotable,
                    stock_current=s.stock_current,
                    current_offers=s.current_offers,
                )
                for s in sheets
            ],
            timing_ms=timing,
        )

    async def health(self) -> KnowledgeHealth:
        def counts(session: Session) -> tuple[int, ...]:
            products, active = session.execute(
                select(func.count(), func.count().filter(Product.is_active.is_(True)))
            ).one()
            documents = session.scalar(select(func.count()).select_from(KnowledgeDocument)) or 0
            chunks, embedded, other = session.execute(
                select(
                    func.count(),
                    func.count().filter(KnowledgeChunk.embedding_model == self.model),
                    func.count().filter(KnowledgeChunk.embedding.is_not(None), KnowledgeChunk.embedding_model != self.model),
                )
            ).one()
            return products, active, documents, chunks, embedded, other

        products, active, documents, chunks, embedded, other = await self._in_session(counts)
        dims: int | None = None
        error: str | None = None
        try:
            dims = len((await self.embedder.embed(["health check"]))[0])
            self._embed_error = None
        except EmbeddingError as exc:
            error = exc.message
        enabled = self.settings.knowledge_enabled
        status = "disabled" if not enabled else ("ok" if error is None and embedded == chunks else "degraded")
        return KnowledgeHealth(
            status=status,  # type: ignore[arg-type]
            enabled=enabled,
            embedding_model=self.model,
            embedding_reachable=error is None,
            embedding_dimensions=dims,
            embedding_error=error,
            vector_store="PostgreSQL knowledge_chunks.embedding (real[]), cosine search in memory",
            products=products,
            active_products=active,
            documents=documents,
            chunks=chunks,
            embedded_chunks=embedded,
            pending_chunks=chunks - embedded,
            other_model_chunks=other,
            min_score=self.settings.knowledge_min_score,
            top_k=self.settings.knowledge_top_k,
        )

    # --- sessions ---------------------------------------------------------------------

    async def _in_session(self, fn: Callable[[Session], T], *args: Any, commit: bool = False) -> T:
        def run() -> T:
            with self._session_factory() as session:
                result = fn(session, *args)
                if commit:
                    session.commit()
                return result

        return await self._run(run)


def chunk_source(chunk: IndexedChunk) -> str:
    if chunk.document_id is not None:
        page = f"#p{chunk.page}" if chunk.page else ""
        return f"document:{chunk.document_id}{page}"
    return f"product:{chunk.product_id}#{chunk.kind.value}"
