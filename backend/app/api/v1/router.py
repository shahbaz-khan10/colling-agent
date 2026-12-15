from fastapi import APIRouter

from app.api.v1.endpoints import ai, health, knowledge, products, realtime, stt, system, tts

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(system.router)
api_router.include_router(ai.router)
api_router.include_router(stt.router)
api_router.include_router(tts.router)
api_router.include_router(realtime.router)
api_router.include_router(products.router)
api_router.include_router(knowledge.router)

# Future phases register their routers here.
