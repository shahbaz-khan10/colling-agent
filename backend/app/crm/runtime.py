"""Wiring for the CRM: the object that enters calls, and its background pass."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from fastapi import FastAPI

from app.core.config import Settings
from app.crm.sync import CrmSync
from app.database.session import get_sessionmaker


@dataclass
class CrmRuntime:
    sync: CrmSync
    task: asyncio.Task[None] | None = None

    async def aclose(self) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)


async def start_crm_runtime(app: FastAPI, settings: Settings) -> CrmRuntime:
    runtime = CrmRuntime(CrmSync(settings, lambda: get_sessionmaker()()))
    if settings.crm_background:
        runtime.task = asyncio.create_task(runtime.sync.run_forever())
    app.state.crm = runtime
    return runtime
