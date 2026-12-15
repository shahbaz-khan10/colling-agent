"""/api/v1/products and /api/v1/knowledge with the real database and a fake embedder.

Every product these tests create has a name starting with "Kbtest"; the
fixture deletes them (and their documents) afterwards.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.core.config import get_settings
from app.database.session import get_sessionmaker
from app.knowledge.runtime import build_knowledge_runtime
from app.main import app
from app.models import KnowledgeChunk, KnowledgeDocument, Product
from tests.knowledge_fakes import HashEmbedder, make_docx, make_pdf

pytestmark = pytest.mark.db

PREFIX = "Kbtest"


@dataclass
class KB:
    client: TestClient
    embedder: HashEmbedder


def cleanup(started: datetime) -> None:
    with get_sessionmaker()() as session:
        session.execute(delete(KnowledgeDocument).where(KnowledgeDocument.filename.ilike("kbtest%")))
        session.execute(delete(Product).where(Product.name.ilike(f"{PREFIX}%")))
        session.commit()


@pytest.fixture
def kb() -> Iterator[KB]:
    started = datetime.now(UTC)
    with TestClient(app) as client:
        real = app.state.knowledge
        embedder = HashEmbedder()
        settings = get_settings().model_copy(update={"knowledge_min_score": 0.2})
        app.state.knowledge = build_knowledge_runtime(settings, embedder=embedder)
        try:
            yield KB(client, embedder)
        finally:
            app.state.knowledge = real
            cleanup(started)


AERO = {
    "name": f"{PREFIX} AeroRun Earbuds",
    "sku": "KBT-AR1",
    "category": "Audio",
    "description": "Wireless sport earbuds made for running and gym workouts.",
    "features": ["Sweat resistant (IPX5)", "8 hours battery"],
    "specifications": {"Weight": "6 g", "Charging": "USB-C"},
    "price": "79.99",
    "stock_status": "in_stock",
    "stock_quantity": 12,
    "faqs": [{"question": "Can I swim with them?", "answer": "No, they are not waterproof."}],
    "limitations": ["No active noise cancelling"],
}


def _chunks(product_id: str) -> list[KnowledgeChunk]:
    with get_sessionmaker()() as session:
        return list(session.scalars(select(KnowledgeChunk).where(KnowledgeChunk.product_id == product_id)).all())


def test_add_product_stores_it_and_generates_embeddings(kb: KB) -> None:
    r = kb.client.post("/api/v1/products", json=AERO)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["price"] == "79.99" and body["currency"] == "USD"  # default currency
    assert body["price_updated_at"] is not None and body["stock_updated_at"] is not None
    assert body["specifications"] == [{"name": "Weight", "value": "6 g"}, {"name": "Charging", "value": "USB-C"}]
    assert body["index"] == {"chunks": 5, "embedded": 5, "pending": 0}
    chunks = _chunks(body["id"])
    assert {c.kind.value for c in chunks} == {"overview", "features", "specifications", "faq", "limitations"}
    assert all(c.embedding_model == HashEmbedder.model and len(c.embedding or []) == 256 for c in chunks)
    assert all("79.99" not in c.text for c in chunks)  # price is never embedded

    assert kb.client.get(f"/api/v1/products/{body['id']}").json()["name"] == AERO["name"]
    listed = kb.client.get("/api/v1/products", params={"q": "kbtest aero"}).json()
    assert [p["id"] for p in listed["items"]] == [body["id"]]


def test_duplicate_and_invalid_products_are_rejected(kb: KB) -> None:
    assert kb.client.post("/api/v1/products", json=AERO).status_code == 201
    dup = kb.client.post("/api/v1/products", json={"name": AERO["name"].upper()})
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "product_exists"
    sku = kb.client.post("/api/v1/products", json={"name": f"{PREFIX} Other", "sku": "KBT-AR1"})
    assert sku.status_code == 409 and "SKU" in sku.json()["error"]["message"]
    for bad in (
        {"name": ""},
        {"name": f"{PREFIX} X", "price": "-1"},
        {"name": f"{PREFIX} X", "price": "1.234"},
        {"name": f"{PREFIX} X", "currency": "dollars"},
        {"name": f"{PREFIX} X", "stock_status": "lots"},
        {"name": f"{PREFIX} X", "price_updated_at": (datetime.now(UTC) + timedelta(days=2)).isoformat()},
        {"name": f"{PREFIX} X", "surprise": 1},
    ):
        assert kb.client.post("/api/v1/products", json=bad).status_code == 422, bad
    assert kb.client.get("/api/v1/products/00000000-0000-0000-0000-000000000000").status_code == 404


def test_update_changes_price_and_rebuilds_chunks_only_for_content(kb: KB) -> None:
    created = kb.client.post("/api/v1/products", json=AERO).json()
    old_chunks = {c.id for c in _chunks(created["id"])}
    calls = len(kb.embedder.calls)

    r = kb.client.put(f"/api/v1/products/{created['id']}", json={"price": "69.00", "stock_status": "low_stock"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["price"] == "69.00" and body["stock_status"] == "low_stock"
    assert body["price_updated_at"] > created["price_updated_at"]
    assert body["description"] == AERO["description"]  # untouched fields kept
    assert {c.id for c in _chunks(created["id"])} == old_chunks  # price is not indexed: no re-embedding
    assert len(kb.embedder.calls) == calls

    r = kb.client.put(f"/api/v1/products/{created['id']}", json={"description": "Now with a longer battery."})
    assert r.status_code == 200
    new_chunks = _chunks(created["id"])
    assert {c.id for c in new_chunks}.isdisjoint(old_chunks)
    assert any("longer battery" in c.text for c in new_chunks)

    assert kb.client.put(f"/api/v1/products/{created['id']}", json={"name": ""}).status_code == 422
    assert kb.client.delete(f"/api/v1/products/{created['id']}").status_code == 204
    assert _chunks(created["id"]) == []
    assert kb.client.delete(f"/api/v1/products/{created['id']}").status_code == 404


CSV = (
    "name,sku,category,description,features,price,stock_status,faqs\n"
    f"{PREFIX} AeroRun Earbuds,KBT-AR1,Audio,Sport earbuds for running,IPX5 | 8 hours battery,79.99,in_stock,"
    "Can I swim? => No\n"
    f"{PREFIX} StudioMax Headphones,KBT-SM2,Audio,Noise cancelling headphones for travel,30 hours battery,199,out_of_stock,\n"
)


def _upload(kb: KB, name: str, data: bytes, **fields: str):  # type: ignore[no-untyped-def]
    return kb.client.post("/api/v1/products/import", files={"file": (name, data)}, data=fields)


def test_csv_import_creates_then_updates_products(kb: KB) -> None:
    dry = _upload(kb, "kbtest.csv", CSV.encode(), dry_run="true")
    assert dry.status_code == 200 and dry.json()["created"] == 2 and dry.json()["dry_run"]
    assert kb.client.get("/api/v1/products", params={"q": PREFIX}).json()["total"] == 0

    r = _upload(kb, "kbtest.csv", CSV.encode())
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["created"], body["updated"], body["unchanged"]) == (2, 0, 0)
    assert body["embedded"] == body["chunks"] > 0 and body["pending"] == 0

    again = _upload(kb, "kbtest.csv", CSV.encode()).json()
    assert (again["created"], again["updated"], again["unchanged"]) == (0, 0, 2)

    changed = CSV.replace("79.99", "74.99")
    r = _upload(kb, "kbtest.csv", changed.encode()).json()
    assert (r["created"], r["updated"], r["unchanged"]) == (0, 1, 1)
    assert r["chunks"] == 0  # only the price changed: nothing to re-embed
    items = kb.client.get("/api/v1/products", params={"q": "KBT-AR1"}).json()["items"]
    assert items[0]["price"] == "74.99"


def test_invalid_import_stores_nothing_and_lists_every_problem(kb: KB) -> None:
    bad = CSV + f"{PREFIX} Broken,,,,,-5,maybe,\n"
    r = _upload(kb, "kbtest.csv", bad.encode())
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "import_validation_failed"
    assert {(e["row"], e["field"]) for e in err["details"]["errors"]} == {(3, "price"), (3, "stock_status")}
    assert kb.client.get("/api/v1/products", params={"q": PREFIX}).json()["total"] == 0

    assert _upload(kb, "kbtest.exe", b"MZ").status_code == 415
    assert _upload(kb, "kbtest.json", b"{not json").status_code == 422
    assert _upload(kb, "kbtest.csv", b"").status_code == 422
    assert kb.client.post("/api/v1/products/import", json={}).status_code == 422


def test_json_import(kb: KB) -> None:
    payload = {"products": [AERO, {"name": f"{PREFIX} Cable", "price": 9}]}
    r = _upload(kb, "kbtest.json", json.dumps(payload).encode())
    assert r.status_code == 200 and r.json()["created"] == 2


def test_import_too_large_is_413(kb: KB) -> None:
    limit = int(get_settings().knowledge_max_import_mb * 1024 * 1024)
    r = _upload(kb, "kbtest.txt", b"a" * (limit + 10))
    assert r.status_code == 413 and r.json()["error"]["code"] == "file_too_large"


def test_pdf_import_is_chunked_attached_and_searchable(kb: KB) -> None:
    product = kb.client.post("/api/v1/products", json=AERO).json()
    pdf = make_pdf(
        [
            ["AeroRun quick start guide.", "Charge the case for two hours before first use."],
            ["Pairing: hold both earbuds for five seconds until the light blinks.", "Replacement tips cost $9.99."],
        ]
    )
    r = _upload(kb, "kbtest-guide.pdf", pdf, product_id=product["id"], title="Kbtest quick start")
    assert r.status_code == 200, r.text
    doc = r.json()["document"]
    assert doc["doc_type"] == "pdf" and doc["pages"] == 2 and doc["product_id"] == product["id"]
    assert doc["index"]["chunks"] == 2 and doc["index"]["pending"] == 0
    assert _upload(kb, "kbtest-guide.pdf", pdf, product_id=product["id"]).json()["unchanged"] == 1

    hits = kb.client.post("/api/v1/knowledge/search", json={"query": "how do I pair the earbuds"}).json()["hits"]
    top = hits[0]
    assert top["document_id"] == doc["id"] and top["page"] == 2 and top["product_id"] == product["id"]
    assert top["source"] == f"document:{doc['id']}#p2"

    docs = kb.client.get("/api/v1/knowledge/documents", params={"product_id": product["id"]}).json()
    assert docs["total"] == 1
    assert _upload(kb, "kbtest.pdf", pdf, product_id="00000000-0000-0000-0000-000000000000").status_code == 404
    assert kb.client.delete(f"/api/v1/knowledge/documents/{doc['id']}").status_code == 204
    assert kb.client.get("/api/v1/knowledge/documents", params={"product_id": product["id"]}).json()["total"] == 0


def test_docx_and_text_documents_import(kb: KB) -> None:
    docx = make_docx(["Kbtest returns policy", "Unused items can be returned within 30 days."])
    r = _upload(kb, "kbtest-returns.docx", docx)
    assert r.status_code == 200 and r.json()["document"]["doc_type"] == "docx"
    r = _upload(kb, "kbtest-notes.txt", b"Kbtest delivery takes three to five working days.")
    assert r.status_code == 200 and r.json()["document"]["doc_type"] == "text"
    hits = kb.client.post("/api/v1/knowledge/search", json={"query": "returns within days"}).json()["hits"]
    assert hits and "returned within 30 days" in hits[0]["text"]


def test_search_finds_the_relevant_product_and_its_live_facts(kb: KB) -> None:
    aero = kb.client.post("/api/v1/products", json=AERO).json()
    studio = kb.client.post(
        "/api/v1/products",
        json={"name": f"{PREFIX} StudioMax Headphones", "description": "Over-ear headphones with noise cancelling for travel.",
              "price": "199", "stock_status": "out_of_stock"},
    ).json()
    r = kb.client.post("/api/v1/knowledge/search", json={"query": "earbuds for jogging"}).json()
    assert r["mode"] == "vector" and r["embedding_model"] == HashEmbedder.model
    assert r["hits"][0]["product_id"] == aero["id"]
    assert r["products"][0]["name"] == AERO["name"] and "$79.99" in r["products"][0]["text"]
    assert set(r["timing_ms"]) == {"index_ms", "embedding_ms", "search_ms", "total_ms"}

    r = kb.client.post("/api/v1/knowledge/search", json={"query": "noise cancelling for a flight"}).json()
    assert r["hits"][0]["product_id"] == studio["id"]
    assert "Stock: out of stock" in r["products"][0]["text"]

    only = kb.client.post("/api/v1/knowledge/search", json={"query": "battery", "product_id": studio["id"]}).json()
    assert all(h["product_id"] == studio["id"] for h in only["hits"])
    assert kb.client.post("/api/v1/knowledge/search", json={"query": ""}).status_code == 422


def test_inactive_products_are_not_searched(kb: KB) -> None:
    aero = kb.client.post("/api/v1/products", json=AERO | {"is_active": False}).json()
    hits = kb.client.post("/api/v1/knowledge/search", json={"query": "earbuds running"}).json()["hits"]
    assert all(h["product_id"] != aero["id"] for h in hits)


def test_embedding_outage_saves_data_and_reindex_completes_it(kb: KB) -> None:
    kb.embedder.available = False
    created = kb.client.post("/api/v1/products", json=AERO)
    assert created.status_code == 201
    assert created.json()["index"]["pending"] == 5
    health = kb.client.get("/api/v1/knowledge/health")
    assert health.status_code == 503 and health.json()["embedding_reachable"] is False
    assert health.json()["pending_chunks"] >= 5

    # Search still works (keyword mode) while embeddings are down.
    r = kb.client.post("/api/v1/knowledge/search", json={"query": "Kbtest AeroRun swim"}).json()
    assert r["mode"] == "keyword" and r["hits"]

    kb.embedder.available = True
    result = kb.client.post("/api/v1/knowledge/reindex", json={"product_id": created.json()["id"]}).json()
    assert result["embedded"] == result["chunks"] >= 5 and result["pending"] == 0
    assert kb.client.get(f"/api/v1/products/{created.json()['id']}").json()["index"]["pending"] == 0
    forced = kb.client.post("/api/v1/knowledge/reindex", json={"product_id": created.json()["id"], "force": True}).json()
    assert forced["products"] == 1
    assert kb.client.post(
        "/api/v1/knowledge/reindex", json={"product_id": "00000000-0000-0000-0000-000000000000"}
    ).status_code == 404
