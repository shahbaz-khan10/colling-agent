"""Product catalogue endpoints (Phase 6)."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, Response, status
from starlette.datastructures import UploadFile

from app.auth.access import Editor
from app.api.deps import SettingsDep
from app.core.exceptions import AppError
from app.knowledge.importers import SUPPORTED_EXTENSIONS
from app.knowledge.runtime import KnowledgeServiceDep
from app.knowledge.schemas import ImportResult, ProductCreate, ProductList, ProductRead, ProductUpdate

router = APIRouter(prefix="/products", tags=["products"])

_ERRORS: dict[int | str, dict[str, Any]] = {
    404: {"description": "Product not found"},
    409: {"description": "Another product already has this name or SKU"},
    422: {"description": "Invalid product data"},
}


class ImportRequestError(AppError):
    status_code = 422
    code = "validation_error"


class ImportTooLargeError(AppError):
    status_code = 413
    code = "file_too_large"


@router.post("", response_model=ProductRead, dependencies=[Editor], status_code=status.HTTP_201_CREATED, summary="Add a product", responses=_ERRORS)
async def create_product(body: ProductCreate, service: KnowledgeServiceDep) -> ProductRead:
    return await service.create_product(body)


@router.get("", response_model=ProductList, summary="List products")
async def list_products(
    service: KnowledgeServiceDep,
    q: Annotated[str | None, Query(max_length=200, description="Search name, SKU or category")] = None,
    category: Annotated[str | None, Query(max_length=100)] = None,
    active: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ProductList:
    return await service.list_products(q=q, category=category, active=active, limit=limit, offset=offset)


_IMPORT_SCHEMA = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {
                        "file": {
                            "type": "string",
                            "format": "binary",
                            "description": f"One of: {', '.join(SUPPORTED_EXTENSIONS)}. JSON/CSV = products; "
                            "PDF/DOCX/text = a knowledge document.",
                        },
                        "product_id": {"type": "string", "format": "uuid", "description": "Documents only: the product it is about"},
                        "title": {"type": "string", "description": "Documents only: title (default: file name)"},
                        "dry_run": {"type": "boolean", "default": False, "description": "Validate and report without saving"},
                    },
                }
            }
        },
    }
}


@router.post(
    "/import",
    dependencies=[Editor],
    response_model=ImportResult,
    summary="Import products (JSON, CSV) or a product document (PDF, DOCX, TXT, MD)",
    openapi_extra=_IMPORT_SCHEMA,
    responses={
        404: {"description": "product_id not found"},
        413: {"description": "File too large"},
        415: {"description": "Unsupported file type"},
        422: {"description": "Invalid rows (nothing imported), unreadable file, or bad fields"},
    },
)
async def import_products(request: Request, service: KnowledgeServiceDep, settings: SettingsDep) -> ImportResult:
    limit = int(settings.knowledge_max_import_mb * 1024 * 1024)
    too_large = f"The file is larger than the {settings.knowledge_max_import_mb:g} MB limit."
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit + 64 * 1024:
        raise ImportTooLargeError(too_large)
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise ImportRequestError("Send the file as multipart/form-data with a 'file' field.")
    async with request.form(max_files=1, max_fields=10) as form:
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise ImportRequestError("The 'file' field is required.")
        data = await upload.read(limit + 1)
        if len(data) > limit:
            raise ImportTooLargeError(too_large)
        if not data:
            raise ImportRequestError("The file is empty.")
        product_id = None
        if (raw := form.get("product_id")) not in (None, ""):
            try:
                product_id = uuid.UUID(str(raw))
            except ValueError:
                raise ImportRequestError("'product_id' must be a UUID.") from None
        dry_run = str(form.get("dry_run") or "false").strip().lower()
        if dry_run not in ("true", "false", "1", "0", "yes", "no"):
            raise ImportRequestError("'dry_run' must be true or false.")
        title = form.get("title")
        return await service.import_file(
            filename=upload.filename or "",
            data=data,
            product_id=product_id,
            title=str(title) if title else None,
            dry_run=dry_run in ("true", "1", "yes"),
        )


@router.get("/{product_id}", response_model=ProductRead, summary="Get a product", responses={404: _ERRORS[404]})
async def get_product(product_id: uuid.UUID, service: KnowledgeServiceDep) -> ProductRead:
    return await service.get_product(product_id)


@router.put(
    "/{product_id}",
    dependencies=[Editor],
    response_model=ProductRead,
    summary="Update a product (fields left out keep their value)",
    responses=_ERRORS,
)
async def update_product(product_id: uuid.UUID, body: ProductUpdate, service: KnowledgeServiceDep) -> ProductRead:
    return await service.update_product(product_id, body)


@router.delete(
    "/{product_id}", dependencies=[Editor], status_code=status.HTTP_204_NO_CONTENT, summary="Delete a product", responses={404: _ERRORS[404]}
)
async def delete_product(product_id: uuid.UUID, service: KnowledgeServiceDep) -> Response:
    await service.delete_product(product_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
