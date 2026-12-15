"""Test doubles and file builders for product knowledge tests."""

from __future__ import annotations

import hashlib
import io
import math
import re

from app.knowledge.embeddings import EmbeddingError

_WORD = re.compile(r"[a-z0-9]+")
_SYNONYMS = {"jogging": "running", "run": "running", "runs": "running", "jog": "running", "gym": "workout",
             "flight": "travel", "flights": "travel", "plane": "travel", "cost": "price", "costs": "price"}


class HashEmbedder:
    """Deterministic bag-of-words vectors: texts sharing words are similar.

    A few synonyms are folded together so "jogging" finds "running", which is
    enough to test the retrieval logic without a real model.
    """

    model = "test-hash-embedder"

    def __init__(self, dims: int = 256) -> None:
        self.dims = dims
        self.calls: list[list[str]] = []
        self.available = True

    def _vector(self, text: str) -> list[float]:
        vec = [0.0] * self.dims
        for word in _WORD.findall(text.lower()):
            word = _SYNONYMS.get(word, word)
            if len(word) < 3:
                continue
            h = int(hashlib.md5(word.encode()).hexdigest(), 16)
            vec[h % self.dims] += 1.0
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        if norm == 1.0 and not any(vec):
            vec[0] = 1.0
        return [x / norm for x in vec]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not self.available:
            raise EmbeddingError("Cannot reach Ollama for embeddings: ConnectError.")
        self.calls.append(list(texts))
        return [self._vector(t) for t in texts]

    async def aclose(self) -> None:
        return None


def _pdf_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(pages: list[list[str]]) -> bytes:
    """A minimal valid PDF with real text (Helvetica), one list of lines per page."""
    objects: list[bytes] = []
    n_pages = len(pages)
    page_ids = [3 + i * 2 for i in range(n_pages)]
    font_id = 3 + n_pages * 2
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {n_pages} >>".encode())
    for i, lines in enumerate(pages):
        content_id = page_ids[i] + 1
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content_id} 0 R "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> >>".encode()
        )
        body = "BT /F1 11 Tf 14 TL 72 740 Td " + " ".join(f"({_pdf_escape(line)}) Tj T*" for line in lines) + " ET"
        stream = body.encode("latin-1")
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def make_docx(paragraphs: list[str], table: list[list[str]] | None = None) -> bytes:
    import docx

    document = docx.Document()
    for p in paragraphs:
        document.add_paragraph(p)
    if table:
        t = document.add_table(rows=len(table), cols=len(table[0]))
        for r, row in enumerate(table):
            for c, value in enumerate(row):
                t.cell(r, c).text = value
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()
