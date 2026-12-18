"""Product knowledge index endpoints (Phase 6)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Response, status

from app.auth.access import Editor
from app.knowledge.runtime import KnowledgeServiceDep
from app.knowledge.schemas import (
    DocumentList,
    KnowledgeHealth,
    ReindexRequest,
    ReindexResult,
    SearchRequest,
    SearchResponse,
)

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


@router.post("/search", response_model=SearchResponse, summary="Search product knowledge")
async def search(body: SearchRequest, service: KnowledgeServiceDep) -> SearchResponse:
    return await service.search(body.query, limit=body.limit, product_id=body.product_id)


@router.post(
    "/reindex",
    dependencies=[Editor],
    response_model=ReindexResult,
    summary="Rebuild changed chunks and embed pending ones",
    responses={404: {"description": "Product not found"}},
)
async def reindex(service: KnowledgeServiceDep, body: ReindexRequest | None = None) -> ReindexResult:
    body = body or ReindexRequest()
    return await service.reindex(product_id=body.product_id, force=body.force)


@router.get("/health", response_model=KnowledgeHealth, summary="Embedding model and index status")
async def health(service: KnowledgeServiceDep, response: Response) -> KnowledgeHealth:
    result = await service.health()
    if result.status == "degraded" and not result.embedding_reachable:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return result


@router.get("/documents", response_model=DocumentList, summary="List imported documents")
async def list_documents(service: KnowledgeServiceDep, product_id: uuid.UUID | None = None) -> DocumentList:
    return await service.list_documents(product_id=product_id)


@router.delete(
    "/documents/{document_id}",
    dependencies=[Editor],
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a document and its chunks",
    responses={404: {"description": "Document not found"}},
)
async def delete_document(document_id: uuid.UUID, service: KnowledgeServiceDep) -> Response:
    await service.delete_document(document_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
