"""Cleaning, chunking and keyword helpers for product knowledge."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from app.models import ChunkKind

# --- cleaning ------------------------------------------------------------------

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HYPHEN_BREAK = re.compile(r"(\w)-\n(\w)")
_SPACES = re.compile(r"[ \t ]+")
_MANY_NEWLINES = re.compile(r"\n{3,}")
_PAGE_NUMBER = re.compile(r"^\s*(?:page\s+)?\d{1,4}(?:\s*(?:/|of)\s*\d{1,4})?\s*$", re.I)


def clean_text(text: str) -> str:
    """Normalize extracted text: unicode, control characters, broken lines, page numbers."""
    text = unicodedata.normalize("NFKC", text).replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL.sub("", text)
    text = _HYPHEN_BREAK.sub(r"\1\2", text)
    lines = [_SPACES.sub(" ", line).strip() for line in text.split("\n")]
    lines = [line for line in lines if not _PAGE_NUMBER.match(line)]
    text = "\n".join(lines)
    # Single line breaks inside a paragraph (PDF line wrapping) become spaces.
    text = re.sub(r"(?<![.!?:;\n])\n(?!\n|[-•*]\s|\d+[.)]\s)", " ", text)
    return _MANY_NEWLINES.sub("\n\n", text).strip()


def content_hash(payload: Any) -> str:
    raw = payload if isinstance(payload, str) else json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def name_key(name: str) -> str:
    return " ".join(name.lower().split())


# --- chunking ------------------------------------------------------------------

_SENTENCE = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class ChunkDraft:
    kind: ChunkKind
    text: str
    page: int | None = None


def _pack(pieces: list[str], *, max_chars: int, joiner: str) -> list[str]:
    """Join pieces into groups up to max_chars; split pieces that are longer."""
    out: list[str] = []
    current = ""
    for piece in pieces:
        piece = piece.strip()
        if not piece:
            continue
        if len(piece) > max_chars:
            if current:
                out.append(current)
                current = ""
            out.extend(_split_long(piece, max_chars))
            continue
        candidate = f"{current}{joiner}{piece}" if current else piece
        if len(candidate) > max_chars and current:
            out.append(current)
            current = piece
        else:
            current = candidate
    if current:
        out.append(current)
    return out


def _split_long(text: str, max_chars: int) -> list[str]:
    sentences = _SENTENCE.split(text)
    if len(sentences) > 1:
        return _pack(sentences, max_chars=max_chars, joiner=" ")
    words = text.split()
    return _pack(words, max_chars=max_chars, joiner=" ")


def product_chunks(product: dict[str, Any], *, max_chars: int) -> list[ChunkDraft]:
    """Descriptive chunks for one product. Price, stock and offers are left out on
    purpose: they are read live from the catalogue, never from the index."""
    name = product["name"]
    label = f"{name} ({product['category']})" if product.get("category") else name
    chunks: list[ChunkDraft] = []
    body = max_chars - len(label) - 20
    if product.get("description"):
        for part in _split_long(clean_text(product["description"]), body):
            chunks.append(ChunkDraft(ChunkKind.OVERVIEW, f"{label}: {part}"))
    else:
        chunks.append(ChunkDraft(ChunkKind.OVERVIEW, label))
    if product.get("features"):
        for part in _pack(product["features"], max_chars=body, joiner="; "):
            chunks.append(ChunkDraft(ChunkKind.FEATURES, f"{name} features: {part}."))
    specs = [f"{s['name']}: {s['value']}" for s in product.get("specifications") or []]
    for part in _pack(specs, max_chars=body, joiner="; "):
        chunks.append(ChunkDraft(ChunkKind.SPECIFICATIONS, f"{name} specifications: {part}."))
    for faq in product.get("faqs") or []:
        text = f"{name} question: {faq['question']} Answer: {faq['answer']}"
        for part in _split_long(text, max_chars):
            chunks.append(ChunkDraft(ChunkKind.FAQ, part))
    if product.get("limitations"):
        for part in _pack(product["limitations"], max_chars=body, joiner="; "):
            chunks.append(ChunkDraft(ChunkKind.LIMITATIONS, f"{name} limitations: {part}."))
    for field, kind, title in (("benefits", ChunkKind.FEATURES, "benefits for the customer"),
                               ("target_audience", ChunkKind.OVERVIEW, "is meant for"),
                               ("terms", ChunkKind.LIMITATIONS, "terms and conditions")):
        if product.get(field):
            for part in _pack(product[field], max_chars=body, joiner="; "):
                chunks.append(ChunkDraft(kind, f"{name} {title}: {part}."))
    return chunks


def document_chunks(
    pages: list[str], *, title: str, max_chars: int, product_name: str | None = None
) -> list[ChunkDraft]:
    """Paragraph-based chunks with the page number they start on (1-based)."""
    prefix = f"{product_name} - {title}" if product_name else title
    body = max_chars - len(prefix) - 4
    chunks: list[ChunkDraft] = []
    for page_no, page_text in enumerate(pages, start=1):
        paragraphs = [p for p in clean_text(page_text).split("\n\n") if p.strip()]
        for part in _pack(paragraphs, max_chars=body, joiner="\n"):
            chunks.append(ChunkDraft(ChunkKind.DOCUMENT, f"{prefix}: {part}", page_no if len(pages) > 1 else None))
    return chunks


# --- money in free text --------------------------------------------------------

_MONEY = re.compile(
    r"(?:[$£€₹]|\b(?:rs\.?|pkr|usd|gbp|eur|inr)\s?)\s?\d[\d,]*(?:\.\d+)?"
    r"|\b\d[\d,]*(?:\.\d+)?\s?(?:dollars?|pounds?|euros?|rupees?|usd|gbp|eur|pkr|inr)\b",
    re.I,
)


def mask_money(text: str) -> str:
    """Document text is not authoritative for prices: hide amounts before the AI sees them."""
    return _MONEY.sub("[price: see catalogue]", text)


# --- keyword search ------------------------------------------------------------

_TOKEN = re.compile(r"[a-z0-9]+(?:[-.][a-z0-9]+)*")
STOPWORDS = frozenset(
    """a an and are as at be but by can could do does did for from has have how i if in into is it its
    me my of on or our so than that the their them then there these they this to was we what when where
    which who why will with you your yours about any some much many more most very also just please tell
    want need would like know there's it's what's i'm you're one ones""".split()
)


def tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in STOPWORDS and len(t) > 1]
