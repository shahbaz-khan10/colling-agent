from fastapi import APIRouter

from app.api.v1.endpoints import (
    ai,
    analytics,
    auth,
    calls,
    crm,
    health,
    knowledge,
    products,
    realtime,
    sales,
    stt,
    system,
    telephony,
    tts,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(system.router)
api_router.include_router(ai.router)
api_router.include_router(stt.router)
api_router.include_router(tts.router)
api_router.include_router(realtime.router)
api_router.include_router(products.router)
api_router.include_router(knowledge.router)
api_router.include_router(calls.webhooks)
api_router.include_router(calls.secured)
api_router.include_router(telephony.router)
api_router.include_router(sales.router)
api_router.include_router(auth.router)
api_router.include_router(crm.router)
api_router.include_router(analytics.router)

# Future phases register their routers here.
