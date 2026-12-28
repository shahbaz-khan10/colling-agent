from fastapi import APIRouter

from app.api.v1.endpoints import (
    ai,
    analytics,
    auth,
    calls,
    crm,
    health,
    campaigns,
    intelligence,
    knowledge,
    products,
    realtime,
    sales,
    stt,
    system,
    telephony,
    tts,
    workspace,
)
from app.auth.access import Access

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(system.router)
api_router.include_router(ai.router, dependencies=[Access])
api_router.include_router(stt.router, dependencies=[Access])
api_router.include_router(tts.router, dependencies=[Access])
api_router.include_router(realtime.router, dependencies=[Access])
api_router.include_router(products.router, dependencies=[Access])
api_router.include_router(knowledge.router, dependencies=[Access])
api_router.include_router(calls.webhooks)
api_router.include_router(calls.secured)
api_router.include_router(telephony.router)
api_router.include_router(sales.router)
api_router.include_router(auth.router)
api_router.include_router(crm.router)
api_router.include_router(workspace.router)
api_router.include_router(analytics.router)
api_router.include_router(intelligence.router)
api_router.include_router(campaigns.router)

# Future phases register their routers here.
