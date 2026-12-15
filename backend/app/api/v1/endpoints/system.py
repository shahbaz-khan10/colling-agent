from fastapi import APIRouter

from app.api.deps import SettingsDep
from app.schemas.system import SystemInfoResponse
from app.services.system_service import build_system_info

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/info", response_model=SystemInfoResponse, summary="Public service information")
def system_info(settings: SettingsDep) -> SystemInfoResponse:
    return build_system_info(settings)
