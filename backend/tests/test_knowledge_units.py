"""Product knowledge pieces without a database: parsing, chunking, facts, guardrails, index."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.ai.knowledge import KnowledgeSnippet
from app.ai.prompts import Persona, ResponseLimits, build_system_prompt
from app.ai.safety import ResponseShaper, VerifiedFacts, check_sentence, money_amounts
from app.knowledge.facts import build_fact_sheet
from app.knowledge.importers import (
    ImportContentError,
    ImportFormatError,
    detect_kind,
    parse_csv_products,
    parse_document,
    parse_json_products,
)
from app.knowledge.index import IndexedChunk, ProductEntry, VectorIndex, product_aliases
from app.knowledge.text import clean_text, document_chunks, mask_money, product_chunks, tokens
from app.models import ChunkKind, DocumentType, Product, StockStatus
from tests.knowledge_fakes import make_docx, make_pdf

NOW = datetime(2026, 12, 15, 12, tzinfo=UTC)
CSV = (
    "name,sku,category,description,features,specifications,price,currency,stock_status,stock_quantity,"
    "faqs,limitations,related,offer_title,offer_discount_percent,offer_valid_until,colour\n"
    'AeroRun Earbuds,AR-1,Audio,"Sport earbuds, for running",IPX5 | 8 hours battery,Weight: 6 g | Charging: USB-C,'
    "79.99,usd,in_stock,12,Can I swim? => No | Is there a case? => Yes,No noise cancelling,StudioMax,"
    "Winter sale,10,2027-01-31,red\n"
    "StudioMax,SM-2,Audio,Over-ear headphones,,,1299.00,,out_of_stock,,,,,,,,black\n"
)


# --- importers ---------------------------------------------------------------------


def test_csv_rows_are_parsed_into_products() -> None:
    parsed = parse_csv_products(CSV.encode(), max_rows=100)
    assert parsed.errors == []
    assert parsed.warnings == ["Ignored unknown columns: colour"]
    aero, studio = parsed.rows
    assert aero.features == ["IPX5", "8 hours battery"]
    assert [(s.name, s.value) for s in aero.specifications] == [("Weight", "6 g"), ("Charging", "USB-C")]
    assert aero.price == Decimal("79.99") and aero.currency == "USD"
    assert aero.stock_status is StockStatus.IN_STOCK and aero.stock_quantity == 12
    assert [f.question for f in aero.faqs] == ["Can I swim?", "Is there a case?"]
    assert aero.offers[0].discount_percent == Decimal(10)
    assert aero.offers[0].valid_until is not None and aero.offers[0].valid_until.tzinfo is not None
    assert studio.price == Decimal("1299.00") and studio.features == []


def test_invalid_csv_rows_are_all_reported_with_row_and_field() -> None:
    bad = (
        "name,price,stock_status,faqs\n"
        "Good one,10,in_stock,\n"
        ",5,,\n"  # missing name
        "Bad price,-3,,\n"
        "Bad stock,4,maybe,\n"
        "Bad faq,4,,no separator here\n"
        "good ONE,1,,\n"  # duplicate name (case-insensitive)
    )
    parsed = parse_csv_products(bad.encode(), max_rows=100)
    problems = {(e.row, e.field) for e in parsed.errors}
    assert (2, "name") in problems
    assert (3, "price") in problems
    assert (4, "stock_status") in problems
    assert (5, "faqs") in problems
    assert (6, "name") in problems
    assert len(parsed.rows) == 2  # rows 1 and 5 parsed; caller rejects the whole file


def test_csv_needs_a_name_column_and_semicolons_work() -> None:
    with pytest.raises(ImportContentError, match="name"):
        parse_csv_products(b"title_x,price\nA,1\n", max_rows=10)
    parsed = parse_csv_products("name;price\nWidget;12,50\n".encode(), max_rows=10)
    assert parsed.rows[0].price == Decimal("1250")  # thousands separator stripped, not a decimal comma


def test_json_accepts_list_object_or_wrapper() -> None:
    one = parse_json_products(b'{"name": "A", "specifications": {"Size": "M"}}', max_rows=10)
    assert one.rows[0].specifications[0].name == "Size"
    wrapped = parse_json_products(b'{"products": [{"name": "A"}, {"name": "B", "price": 3}]}', max_rows=10)
    assert [r.name for r in wrapped.rows] == ["A", "B"]
    errors = parse_json_products(b'[{"name": "A", "unknown": 1}, 5]', max_rows=10).errors
    assert {(e.row, e.field) for e in errors} == {(1, "unknown"), (2, None)}
    with pytest.raises(ImportContentError, match="Invalid JSON"):
        parse_json_products(b"[{", max_rows=10)
    with pytest.raises(ImportContentError, match="Too many"):
        parse_json_products(b'[{"name":"a"},{"name":"b"}]', max_rows=1)


def test_offer_validation() -> None:
    parsed = parse_json_products(
        b'[{"name":"A","offers":[{"title":"x","discount_percent":10,"discount_amount":5}]},'
        b'{"name":"B","offers":[{"title":"y","valid_from":"2027-01-02","valid_until":"2027-01-01"}]},'
        b'{"name":"C","offers":[{"title":"z","discount_percent":150}]}]',
        max_rows=10,
    )
    assert {e.row for e in parsed.errors} == {1, 2, 3}


def test_pdf_docx_and_text_documents_are_read() -> None:
    pdf = make_pdf([["AeroRun user guide", "Charge for 2 hours before first use."], ["Warranty: 1 year."]])
    doc = parse_document(detect_kind("guide.pdf", pdf), pdf)
    assert doc.doc_type is DocumentType.PDF and len(doc.pages) == 2
    assert "Charge for 2 hours" in doc.pages[0] and "Warranty" in doc.pages[1]

    docx = make_docx(["Return policy", "Returns are accepted within 30 days."], table=[["Size", "M"], ["Colour", "Red"]])
    doc = parse_document(detect_kind("policy.docx", docx), docx)
    assert "30 days" in doc.text and "Size | M" in doc.text

    doc = parse_document(detect_kind("notes.md", b"Line one\nline two\n\nNew paragraph"), b"Line one\nline two\n\nNew paragraph")
    assert doc.pages == ["Line one line two\n\nNew paragraph"]


def test_bad_documents_are_rejected_clearly() -> None:
    with pytest.raises(ImportFormatError):
        detect_kind("photo.png", b"\x89PNG")
    with pytest.raises(ImportContentError, match="not a PDF"):
        detect_kind("fake.pdf", b"hello")
    with pytest.raises(ImportContentError, match="not a Word"):
        detect_kind("fake.docx", b"hello")
    blank = make_pdf([[""]])
    with pytest.raises(ImportContentError, match="OCR"):
        parse_document("pdf", blank)
    with pytest.raises(ImportContentError, match="could not be read"):
        parse_document("pdf", b"%PDF-1.4 broken")


# --- text ------------------------------------------------------------------------


def test_clean_text_joins_wrapped_lines_and_drops_page_numbers() -> None:
    raw = "Battery life is up to eight\nhours of play-\nback.\n\n12\n\nPage 3 of 9\nNext para."
    assert clean_text(raw) == "Battery life is up to eight hours of playback.\n\nNext para."


def test_product_chunks_never_contain_price_stock_or_offers() -> None:
    product = {
        "name": "AeroRun",
        "category": "Audio",
        "description": "Sport earbuds. " * 80,
        "features": ["IPX5"],
        "specifications": [{"name": "Weight", "value": "6 g"}],
        "faqs": [{"question": "Swim?", "answer": "No."}],
        "limitations": ["No ANC"],
        "price": "79.99",
        "stock_status": "in_stock",
        "offers": [{"title": "Winter sale"}],
    }
    chunks = product_chunks(product, max_chars=300)
    kinds = [c.kind for c in chunks]
    assert kinds.count(ChunkKind.OVERVIEW) > 1  # long description split
    assert {ChunkKind.FEATURES, ChunkKind.SPECIFICATIONS, ChunkKind.FAQ, ChunkKind.LIMITATIONS} <= set(kinds)
    assert all(len(c.text) <= 300 for c in chunks)
    assert all(c.text.startswith("AeroRun") for c in chunks)
    joined = " ".join(c.text for c in chunks)
    assert "79.99" not in joined and "in_stock" not in joined and "Winter" not in joined


def test_document_chunks_keep_page_numbers_and_mask_money() -> None:
    chunks = document_chunks(["Intro text.", "Costs $49.99 or 50 dollars, Rs 1,200."], title="Guide", max_chars=200)
    assert [c.page for c in chunks] == [1, 2]
    masked = mask_money(chunks[1].text)
    assert "49" not in masked and "50" not in masked and "1,200" not in masked
    assert masked.count("[price: see catalogue]") == 3


def test_tokens_drop_stopwords() -> None:
    assert tokens("What is the price of the AeroRun-X earbuds?") == ["price", "aerorun-x", "earbuds"]


# --- facts -----------------------------------------------------------------------


def _product(**kw: object) -> Product:
    base: dict[str, object] = dict(
        id=uuid.uuid4(),
        name="AeroRun Earbuds",
        sku="AR-1",
        category="Audio",
        description="Sport earbuds",
        features=["IPX5"],
        specifications=[],
        price=Decimal("79.99"),
        currency="USD",
        price_updated_at=NOW - timedelta(days=3),
        offers=[],
        stock_status=StockStatus.IN_STOCK,
        stock_quantity=12,
        stock_updated_at=NOW - timedelta(days=1),
        faqs=[],
        limitations=["No noise cancelling"],
        related=[],
        is_active=True,
    )
    base.update(kw)
    return Product(**base)


def _sheet(product: Product):  # type: ignore[no-untyped-def]
    return build_fact_sheet(
        product,
        now=NOW,
        price_max_age=timedelta(days=90),
        stock_max_age=timedelta(days=7),
        default_currency="USD",
        related_names=["StudioMax"],
    )


def test_fact_sheet_states_current_price_offer_and_stock() -> None:
    offers = [
        {"title": "Winter sale", "discount_percent": "10", "valid_until": "2027-01-31T00:00:00Z"},
        {"title": "Old sale", "discount_percent": "50", "valid_until": "2026-01-01T00:00:00Z"},
        {"title": "Future", "discount_amount": "5", "valid_from": "2027-06-01T00:00:00Z"},
    ]
    sheet = _sheet(_product(offers=offers))
    assert "Price: $79.99 (confirmed 2026-12-12)" in sheet.text
    assert '"Winter sale", 10% off, price after the offer $71.99, until 2027-01-31' in sheet.text
    assert "Old sale" not in sheet.text and "Future" not in sheet.text
    assert "Stock: in stock, 12 units" in sheet.text
    assert "Related products: StudioMax" in sheet.text
    assert set(sheet.prices) == {Decimal("79.99"), Decimal("71.99")}
    assert sheet.discounts == [Decimal(10)] and sheet.in_stock


def test_missing_or_outdated_data_is_flagged_not_quoted() -> None:
    sheet = _sheet(_product(price=None, stock_status=StockStatus.NOT_TRACKED))
    assert "Price: not in the catalogue" in sheet.text and sheet.prices == []
    assert "Stock: not tracked" in sheet.text and not sheet.in_stock

    stale = _sheet(_product(price_updated_at=NOW - timedelta(days=200), stock_updated_at=NOW - timedelta(days=30)))
    assert "out of date. Do not quote it" in stale.text and "79.99" not in stale.text
    assert stale.prices == [] and not stale.price_quotable
    assert "stock information is out of date" in stale.text and not stale.in_stock
    assert "none current. Do not offer" in stale.text


# --- guardrails with catalogue facts ---------------------------------------------


FACTS = VerifiedFacts(
    prices=frozenset({Decimal("79.99"), Decimal("71.99")}), discounts=frozenset({Decimal(10)}), in_stock=True,
    text="warranty: 1 year",
)


@pytest.mark.parametrize(
    ("sentence", "rules"),
    [
        ("The AeroRun costs $79.99.", []),
        ("With the winter sale it's $71.99, that's 10% off.", []),
        ("It is seventy-nine dollars and ninety-nine cents.", []),
        ("It is only $59 today.", ["price"]),
        ("It's about 80 dollars.", ["price"]),
        ("There's 25% off this week.", ["discount"]),
        ("I can give you a special discount.", ["discount"]),
        ("It has a 1-year warranty.", []),
        ("It has a 3 year warranty.", ["warranty"]),
        ("Yes, it's in stock.", []),
        ("It's 100% sweat proof.", []),
    ],
)
def test_claims_must_match_catalogue_values(sentence: str, rules: list[str]) -> None:
    assert check_sentence(sentence, has_verified_knowledge=True, facts=FACTS) == rules


def test_without_current_offers_or_stock_such_claims_are_blocked() -> None:
    facts = VerifiedFacts(prices=frozenset({Decimal("199")}))
    assert check_sentence("There is a discount on it this week.", has_verified_knowledge=True, facts=facts) == ["discount"]
    assert check_sentence("There is no discount right now.", has_verified_knowledge=True, facts=facts) == []
    assert check_sentence("It's in stock.", has_verified_knowledge=True, facts=facts) == ["stock"]
    assert check_sentence("It's out of stock at the moment.", has_verified_knowledge=True, facts=facts) == []


def test_money_amounts_reads_digits_and_words() -> None:
    assert money_amounts("It's $1,299 or 49.50 dollars, or twelve dollars and fifty cents.") == [
        Decimal("1299"), Decimal("49.50"), Decimal("12.50")
    ]


def test_shaper_replaces_invented_price_with_catalogue_facts() -> None:
    shaper = ResponseShaper(max_sentences=3, max_chars=400, has_verified_knowledge=True, facts=FACTS)
    outcome = shaper.shape("Great choice. It costs $65 right now. Anything else?")
    assert outcome.triggered_rules == ["price"]
    assert outcome.text.startswith("Great choice.") and "$65" not in outcome.text


def test_prompt_separates_catalogue_facts_excerpts_and_notes() -> None:
    snippets = [
        KnowledgeSnippet(text="PRODUCT: AeroRun\n- Price: $79.99", source="product:1", product_id="1"),
        KnowledgeSnippet(text="AeroRun question: Swim? Answer: No.", source="product:1#faq", kind="excerpt"),
        KnowledgeSnippet(text="Ask which one.", source="retrieval:ambiguous", kind="note"),
    ]
    prompt = build_system_prompt(
        persona=Persona(), mode="phone", limits=ResponseLimits(max_sentences=3, max_chars=350), knowledge=snippets
    )
    assert "VERIFIED INFORMATION from the product catalogue" in prompt
    assert "PRODUCT: AeroRun\n- Price: $79.99" in prompt
    assert "RELATED PRODUCT TEXT" in prompt and "NOTES:\n- Ask which one." in prompt
    assert "Do not read out the whole description" in prompt


# --- index -----------------------------------------------------------------------


def _index() -> VectorIndex:
    a, b = uuid.uuid4(), uuid.uuid4()
    names = ["AeroRun Earbuds", "StudioMax Pro Headphones"]
    chunk = lambda pid, text: (  # noqa: E731
        IndexedChunk(uuid.uuid4(), ChunkKind.OVERVIEW, text, pid, None, None, None, frozenset(tokens(text))),
        None,
    )
    return VectorIndex.build(
        model="m",
        signature=(),
        chunks=[chunk(a, "AeroRun Earbuds: sport earbuds for running"), chunk(b, "StudioMax: noise cancelling headphones")],
        products=[
            ProductEntry(a, names[0], "AR-1", product_aliases(names[0], "AR-1", names)),
            ProductEntry(b, names[1], None, product_aliases(names[1], None, names)),
        ],
    )


def test_products_are_found_by_name_sku_or_distinctive_word() -> None:
    index = _index()
    a, b = list(index.products)
    assert index.named_products("how much is the aerorun?") == [a]
    assert index.named_products("Is AR-1 waterproof") == [a]
    assert index.named_products("compare studiomax and aerorun") == [b, a]
    assert index.named_products("do you sell pro headphones") == []  # generic words only


def test_a_describing_word_in_a_product_name_does_not_name_it() -> None:
    names = ["Demo Motors Family 7-Seater MPV", "Demo Motors Breeze 1.0 Hatchback"]
    aliases = product_aliases(names[0], None, names)
    assert "family" not in aliases  # "good for family trips" is not about the MPV
    assert "breeze" in product_aliases(names[1], None, names)


def test_keyword_search_works_without_embeddings() -> None:
    hits = _index().search("noise cancelling headphones", None, limit=5, min_score=0.5)
    assert len(hits) == 1 and "StudioMax" in hits[0].chunk.text and hits[0].vector_score is None


def test_rupee_prices_are_given_ready_to_say() -> None:
    from decimal import Decimal

    from app.knowledge.facts import priced, spoken_money

    assert spoken_money(Decimal(3890000), "PKR") == "Rs 38 lakh 90 thousand"
    assert spoken_money(Decimal(13500000), "PKR") == "Rs 1 crore 35 lakh"
    assert spoken_money(Decimal(250), "PKR") is None
    assert spoken_money(Decimal(3890000), "USD") is None
    assert priced(Decimal(2650000), "PKR") == "Rs 2,650,000 (say: Rs 26 lakh 50 thousand)"
    assert priced(Decimal("71.99"), "USD") == "$71.99"
