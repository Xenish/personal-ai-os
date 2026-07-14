from typing import cast

from fastapi import APIRouter, Request
from pydantic import BaseModel

from personal_ai_os.application.services.health import HealthService


class HealthResponse(BaseModel):
    status: str


router = APIRouter()


@router.get("/health", response_model=HealthResponse)
async def get_health(request: Request) -> HealthResponse:
    service = cast(HealthService, request.app.state.health_service)
    return HealthResponse(status=service.get_health_status())
