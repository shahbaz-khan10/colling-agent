"""Wiring for product knowledge: built at startup, exposed as dependencies."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Request

from app.core.config import Settings
from app.database.session import get_sessionmaker
from app.knowledge.embeddings import Embedder, OllamaEmbedder
from app.knowledge.retriever import ProductKnowledgeRetriever
from app.knowledge.service import KnowledgeService


@dataclass
class KnowledgeRuntime:
    service: KnowledgeService
    retriever: ProductKnowledgeRetriever
    preload_task: asyncio.Task[Any] | None = None

    async def aclose(self) -> None:
        if self.preload_task and not self.preload_task.done():
            self.preload_task.cancel()
        await self.service.embedder.aclose()


def build_knowledge_runtime(settings: Settings, embedder: Embedder | None = None) -> KnowledgeRuntime:
    embedder = embedder or OllamaEmbedder(
        base_url=settings.ollama_base_url,
        model=settings.knowledge_embedding_model,
        timeout=settings.knowledge_embedding_timeout,
        batch_size=settings.knowledge_embedding_batch,
        keep_alive=settings.ollama_keep_alive,
        api_key=settings.ollama_api_key.get_secret_value() if settings.ollama_api_key else None,
    )
    service = KnowledgeService(settings=settings, embedder=embedder, session_factory=lambda: get_sessionmaker()())
    return KnowledgeRuntime(service=service, retriever=ProductKnowledgeRetriever(service, settings))


async def start_knowledge_runtime(app: FastAPI, settings: Settings) -> KnowledgeRuntime:
    runtime = build_knowledge_runtime(settings)
    app.state.knowledge = runtime
    if settings.ai_preload_model and settings.knowledge_enabled:
        # Background, like the language model: the first question should not wait for it.
        runtime.preload_task = asyncio.create_task(runtime.service.embed_texts(["hello"]))
    return runtime


def get_knowledge_service(request: Request) -> KnowledgeService:
    return request.app.state.knowledge.service  # type: ignore[no-any-return]


KnowledgeServiceDep = Annotated[KnowledgeService, Depends(get_knowledge_service)]


async def product_names(service: KnowledgeService, limit: int = 30) -> list[str]:
    """The names of the products on sale, for speech recognition."""
    index = await service.index()
    return sorted({p.name for p in index.products.values()})[:limit]
