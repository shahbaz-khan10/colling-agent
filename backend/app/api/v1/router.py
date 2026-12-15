from fastapi import APIRouter

from app.api.v1.endpoints import ai, health, stt, system

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(system.router)
api_router.include_router(ai.router)
api_router.include_router(stt.router)

# Future phases register their routers here, e.g.:
# api_router.include_router(products.router)
