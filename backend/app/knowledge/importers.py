"""Parse imported files: JSON/CSV → products, PDF/DOCX/text → a document.

Nothing here touches the database. Product rows are validated with the same
schema as the API; every problem is reported with its row and field so the
whole file can be fixed in one go.
"""

from __future__ import annotations

import csv
import io
import json
import zipfile
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Any, Literal

from pydantic import ValidationError

from app.core.exceptions import AppError
from app.knowledge.schemas import ImportRowError, ProductCreate
from app.knowledge.text import clean_text, name_key
from app.models import DocumentType


class ImportFormatError(AppError):
    status_code = 415
    code = "unsupported_import_format"


class ImportContentError(AppError):
    status_code = 422
    code = "invalid_import_file"


class ImportValidationError(AppError):
    """One or more rows are invalid; nothing was stored."""

    status_code = 422
    code = "import_validation_failed"


FileKind = Literal["json", "csv", "pdf", "docx", "text"]

_EXTENSIONS: dict[str, FileKind] = {
    ".json": "json",
    ".csv": "csv",
    ".pdf": "pdf",
    ".docx": "docx",
    ".txt": "text",
    ".md": "text",
    ".markdown": "text",
}
SUPPORTED_EXTENSIONS = tuple(_EXTENSIONS)


def detect_kind(filename: str, data: bytes) -> FileKind:
    ext = PurePath(filename or "").suffix.lower()
    kind = _EXTENSIONS.get(ext)
    if kind is None:
        raise ImportFormatError(
            f"Unsupported file type '{ext or filename}'. Use one of: {', '.join(SUPPORTED_EXTENSIONS)}.",
            details={"supported": list(SUPPORTED_EXTENSIONS)},
        )
    # The content must match the extension (a renamed file is rejected clearly).
    if kind == "pdf" and not data.lstrip()[:5].startswith(b"%PDF-"):
        raise ImportContentError("The file is named .pdf but is not a PDF.")
    if kind == "docx" and not data.startswith(b"PK"):
        raise ImportContentError("The file is named .docx but is not a Word document.")
    return kind


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ImportContentError("The file is not readable text (unknown encoding).")


# --- products ----------------------------------------------------------------------


@dataclass
class ParsedProducts:
    rows: list[ProductCreate] = field(default_factory=list)
    errors: list[ImportRowError] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _validate_rows(raw_rows: list[tuple[int, dict[str, Any]]], parsed: ParsedProducts) -> None:
    seen_names: dict[str, int] = {}
    seen_skus: dict[str, int] = {}
    for row_no, raw in raw_rows:
        try:
            product = ProductCreate.model_validate(raw)
        except ValidationError as exc:
            for err in exc.errors():
                loc = ".".join(str(p) for p in err["loc"]) or None
                parsed.errors.append(ImportRowError(row=row_no, field=loc, message=err["msg"]))
            continue
        key = name_key(product.name)
        if key in seen_names:
            parsed.errors.append(
                ImportRowError(row=row_no, field="name", message=f"duplicate of row {seen_names[key]}")
            )
            continue
        seen_names[key] = row_no
        if product.sku:
            if product.sku in seen_skus:
                parsed.errors.append(
                    ImportRowError(row=row_no, field="sku", message=f"duplicate of row {seen_skus[product.sku]}")
                )
                continue
            seen_skus[product.sku] = row_no
        parsed.rows.append(product)


def parse_json_products(data: bytes, *, max_rows: int) -> ParsedProducts:
    try:
        payload = json.loads(_decode(data))
    except json.JSONDecodeError as exc:
        raise ImportContentError(f"Invalid JSON: {exc.msg} (line {exc.lineno}).") from exc
    if isinstance(payload, dict) and isinstance(payload.get("products"), list):
        payload = payload["products"]
    elif isinstance(payload, dict):
        payload = [payload]
    if not isinstance(payload, list):
        raise ImportContentError('JSON must be a product object, a list of products, or {"products": [...]}.')
    if not payload:
        raise ImportContentError("The file contains no products.")
    if len(payload) > max_rows:
        raise ImportContentError(f"Too many products ({len(payload)}). The limit is {max_rows} per file.")
    parsed = ParsedProducts()
    raw_rows: list[tuple[int, dict[str, Any]]] = []
    for i, item in enumerate(payload, start=1):
        if not isinstance(item, dict):
            parsed.errors.append(ImportRowError(row=i, field=None, message="must be an object"))
        else:
            raw_rows.append((i, item))
    _validate_rows(raw_rows, parsed)
    return parsed


# CSV: one product per row. Lists use "|" between items.
_CSV_ALIASES = {
    "product": "name",
    "product_name": "name",
    "title": "name",
    "specs": "specifications",
    "faq": "faqs",
    "stock": "stock_status",
    "quantity": "stock_quantity",
    "related_products": "related",
    "active": "is_active",
}
_CSV_LIST_FIELDS = {"features", "limitations", "related", "benefits", "target_audience", "terms"}
_CSV_FIELDS = set(ProductCreate.model_fields) | {
    "offer_title",
    "offer_description",
    "offer_discount_percent",
    "offer_discount_amount",
    "offer_valid_from",
    "offer_valid_until",
}
_CSV_FIELDS.discard("offers")
_TRUE = {"true", "yes", "y", "1"}
_FALSE = {"false", "no", "n", "0"}


def _split_items(value: str) -> list[str]:
    return [v.strip() for v in value.split("|") if v.strip()]


def _csv_row(row: dict[str, str], row_no: int, errors: list[ImportRowError]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    offer: dict[str, Any] = {}
    for key, value in row.items():
        value = (value or "").strip()
        if not value:
            continue
        if key in _CSV_LIST_FIELDS:
            out[key] = _split_items(value)
        elif key == "specifications":
            specs = []
            for item in _split_items(value):
                name, sep, val = item.partition(":")
                if not sep:
                    errors.append(ImportRowError(row=row_no, field=key, message=f"'{item}' must look like 'Name: value'"))
                    continue
                specs.append({"name": name.strip(), "value": val.strip()})
            out[key] = specs
        elif key == "faqs":
            faqs = []
            for item in _split_items(value):
                question, sep, answer = item.partition("=>")
                if not sep:
                    errors.append(
                        ImportRowError(row=row_no, field=key, message=f"'{item}' must look like 'Question? => Answer'")
                    )
                    continue
                faqs.append({"question": question.strip(), "answer": answer.strip()})
            out[key] = faqs
        elif key == "is_active":
            if value.lower() in _TRUE:
                out[key] = True
            elif value.lower() in _FALSE:
                out[key] = False
            else:
                errors.append(ImportRowError(row=row_no, field=key, message="must be true or false"))
        elif key.startswith("offer_"):
            offer[key.removeprefix("offer_")] = value
        elif key == "price":
            out[key] = value.replace(",", "")
        else:
            out[key] = value
    if offer:
        out["offers"] = [offer]
    return out


def parse_csv_products(data: bytes, *, max_rows: int) -> ParsedProducts:
    text = _decode(data)
    if not text.strip():
        raise ImportContentError("The file is empty.")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel  # type: ignore[assignment]
    reader = csv.reader(io.StringIO(text), dialect)
    try:
        header = next(reader)
    except StopIteration as exc:
        raise ImportContentError("The file is empty.") from exc
    columns = [_CSV_ALIASES.get(h.strip().lower().replace(" ", "_"), h.strip().lower().replace(" ", "_")) for h in header]
    if "name" not in columns:
        raise ImportContentError("The CSV needs a 'name' column (the first row must be the column names).")
    parsed = ParsedProducts()
    unknown = [header[i] for i, c in enumerate(columns) if c not in _CSV_FIELDS]
    if unknown:
        parsed.warnings.append(f"Ignored unknown columns: {', '.join(unknown)}")
    raw_rows: list[tuple[int, dict[str, Any]]] = []
    for row_no, values in enumerate(reader, start=1):
        if not any(v.strip() for v in values):
            continue
        if len(raw_rows) >= max_rows:
            raise ImportContentError(f"Too many rows. The limit is {max_rows} per file.")
        if len(values) > len(columns):
            parsed.errors.append(ImportRowError(row=row_no, field=None, message="more values than columns"))
            continue
        row = {c: v for c, v in zip(columns, values, strict=False) if c in _CSV_FIELDS}
        raw_rows.append((row_no, _csv_row(row, row_no, parsed.errors)))
    if not raw_rows and not parsed.errors:
        raise ImportContentError("The file contains no products.")
    _validate_rows(raw_rows, parsed)
    return parsed


# --- documents ---------------------------------------------------------------------


@dataclass
class ParsedDocument:
    doc_type: DocumentType
    pages: list[str]

    @property
    def text(self) -> str:
        return "\n\n".join(self.pages)


def _pdf_pages(data: bytes) -> list[str]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ImportContentError("The PDF is password-protected.")
        return [page.extract_text() or "" for page in reader.pages]
    except ImportContentError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError) as exc:
        raise ImportContentError(f"The PDF could not be read: {exc}.") from exc


def _docx_text(data: bytes) -> str:
    import docx
    from docx.opc.exceptions import PackageNotFoundError

    try:
        document = docx.Document(io.BytesIO(data))
    except (PackageNotFoundError, zipfile.BadZipFile, KeyError, ValueError) as exc:
        raise ImportContentError("The Word document could not be read.") from exc
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(dict.fromkeys(cells)))
    return "\n\n".join(parts)


def parse_document(kind: FileKind, data: bytes) -> ParsedDocument:
    if kind == "pdf":
        doc = ParsedDocument(DocumentType.PDF, _pdf_pages(data))
    elif kind == "docx":
        doc = ParsedDocument(DocumentType.DOCX, [_docx_text(data)])
    elif kind == "text":
        doc = ParsedDocument(DocumentType.TEXT, [_decode(data)])
    else:  # pragma: no cover - callers route json/csv elsewhere
        raise ImportFormatError(f"{kind} is not a document format.")
    doc.pages = [clean_text(p) for p in doc.pages]
    if not any(p.strip() for p in doc.pages):
        hint = " It may be a scanned image; text recognition (OCR) is not supported." if kind == "pdf" else ""
        raise ImportContentError(f"The document contains no readable text.{hint}")
    return doc
