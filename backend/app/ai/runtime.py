"""Wiring for the AI brain: builds services at startup, exposes them as
FastAPI dependencies, and maps provider errors to HTTP responses."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from app.ai.knowledge import KnowledgeRetriever, NoKnowledgeRetriever
from app.ai.providers import LLMError, LLMProvider, create_provider
from app.ai.services import ConversationService, ConversationStore, LLMService
from app.core.config import Settings
from app.core.exceptions import error_response
from app.core.logging import get_logger
from app.database.session import get_sessionmaker
from app.knowledge.retriever import ProductKnowledgeRetriever
from app.sales.advisor import SalesAdvisor
from app.sales.playbook import load_playbook
from app.sales.closing import ClosingConfig
from app.sales.language import Language
from app.sales.service import SalesService
from app.sales.store import SalesStore

logger = get_logger(__name__)

_STATUS_BY_CODE = {
    "llm_unavailable": 503,
    "model_not_available": 503,
    "model_not_supported": 503,
    "llm_timeout": 504,
    "llm_bad_response": 502,
}


@dataclass
class AIRuntime:
    provider: LLMProvider
    llm: LLMService
    conversations: ConversationService
    preload_task: asyncio.Task[None] | None = None

    async def aclose(self) -> None:
        if self.preload_task and not self.preload_task.done():
            self.preload_task.cancel()
        await self.provider.aclose()


def build_runtime(
    settings: Settings, provider: LLMProvider | None = None, knowledge: KnowledgeRetriever | None = None
) -> AIRuntime:
    provider = provider or create_provider(settings)
    llm = LLMService(provider, settings)
    store = ConversationStore(lambda: get_sessionmaker()())
    sales = None
    if settings.sales_enabled:
        # Products are only recommended when there is a catalogue behind the retriever.
        catalogue = knowledge.service if isinstance(knowledge, ProductKnowledgeRetriever) else None
        sales = SalesService(
            store=SalesStore(lambda: get_sessionmaker()()),
            playbook=load_playbook(settings.sales_playbook_file),
            advisor=SalesAdvisor(catalogue, max_products=settings.knowledge_max_products)
            if catalogue and settings.knowledge_enabled
            else None,
            default_currency=settings.knowledge_default_currency,
            closing=ClosingConfig(
                label=settings.sales_visit_label, hours=settings.sales_visit_hours,
                slots_per_hour=settings.sales_visit_slots_per_hour, timezone=settings.telephony_timezone,
            ) if settings.sales_closing_enabled else None,
            start_language=Language(settings.ai_call_language),
        )
    conversations = ConversationService(
        llm=llm, store=store, knowledge=knowledge or NoKnowledgeRetriever(), settings=settings, sales=sales
    )
    return AIRuntime(provider=provider, llm=llm, conversations=conversations)


async def start_runtime(
    app: FastAPI, settings: Settings, knowledge: KnowledgeRetriever | None = None
) -> AIRuntime:
    runtime = build_runtime(settings, knowledge=knowledge)
    app.state.ai = runtime
    if settings.ai_preload_model:
        # Background: startup must not wait for (or fail on) the model.
        runtime.preload_task = asyncio.create_task(runtime.llm.preload())
    return runtime


def get_runtime(request: Request) -> AIRuntime:
    return request.app.state.ai  # type: ignore[no-any-return]


def get_llm_service(request: Request) -> LLMService:
    return get_runtime(request).llm


def get_conversation_service(request: Request) -> ConversationService:
    return get_runtime(request).conversations


LLMServiceDep = Annotated[LLMService, Depends(get_llm_service)]
ConversationServiceDep = Annotated[ConversationService, Depends(get_conversation_service)]


async def _llm_error_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, LLMError)
    return error_response(_STATUS_BY_CODE.get(exc.code, 502), exc.code, exc.message, exc.details)


def register_ai_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(LLMError, _llm_error_handler)
