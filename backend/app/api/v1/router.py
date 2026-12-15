from fastapi import APIRouter

from app.api.v1.endpoints import ai, health, system

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(system.router)
api_router.include_router(ai.router)

# Future phases register their routers here, e.g.:
# api_router.include_router(products.router)
