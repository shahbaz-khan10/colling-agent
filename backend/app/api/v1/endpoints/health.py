from fastapi import APIRouter, Response, status

from app.api.deps import SettingsDep
from app.schemas.health import HealthResponse
from app.services.health_service import build_health_report

router = APIRouter(tags=["health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Application and database health",
    responses={503: {"model": HealthResponse, "description": "Database unreachable"}},
)
def health(settings: SettingsDep, response: Response) -> HealthResponse:
    report = build_health_report(settings)
    if report.status != "ok":
        # Non-2xx so load balancers and Docker health checks see the failure.
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return report
