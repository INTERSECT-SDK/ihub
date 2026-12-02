from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from starlette import status

from ihub_server.api.deps import get_healthcheck_service

if TYPE_CHECKING:
    from ihub_server.services.healthcheck import HealthcheckService

router = APIRouter()

healthcheck_service_dep = Depends(get_healthcheck_service)


@router.get(
    "/healthcheck/live",
    tags=["Healthcheck"],
    description="Liveness probe: the process is up; does not check dependencies",
)
async def healthcheck_live() -> dict[str, str]:
    """Kubernetes liveness probe; use /healthcheck for readiness.

    /healthcheck fails when dependencies are down, like the database,
    which would signal that ihub is not live when the database is down.

    Thus, need this separate liveness probe endpoint
    that only checks if the process is running.
    """
    return {"status": "ok"}


@router.get(
    "/healthcheck",
    tags=["Healthcheck"],
    description="Application healthcheck",
    response_description=(
        "Array of errors explaining why the service won't work (if empty array: all OK)"
    ),
    response_model=list[str],
)
async def healthcheck(
    req: Request,
    healthcheck_service: "HealthcheckService" = healthcheck_service_dep,
):
    """Kubernetes readiness probe: 503 until PostgreSQL and Redis respond."""
    errors = await healthcheck_service.check(req.app.state.redis)
    code = status.HTTP_503_SERVICE_UNAVAILABLE if errors else status.HTTP_200_OK
    return JSONResponse({"errors": errors}, status_code=code)
