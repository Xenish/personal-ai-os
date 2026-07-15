from __future__ import annotations

from typing import cast

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from personal_ai_os.application.services.health import HealthService


class HealthResponse(BaseModel):
    status: str
    checks: dict[str, str]


router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
@router.get("/health/live", response_model=HealthResponse)
async def get_liveness(request: Request) -> HealthResponse:
    service = cast(HealthService, request.app.state.health_service)
    health = service.get_liveness()
    return HealthResponse(status=health.status, checks=health.checks)


@router.get("/health/ready", response_model=HealthResponse)
async def get_readiness(request: Request) -> HealthResponse | JSONResponse:
    service = cast(HealthService, request.app.state.health_service)
    health = await service.get_readiness()
    if health.status != "ok":
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=HealthResponse(status=health.status, checks=health.checks).model_dump(),
        )
    return HealthResponse(status=health.status, checks=health.checks)
