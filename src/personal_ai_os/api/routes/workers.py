from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from personal_ai_os.api.dependencies import (
    get_worker_registry_service,
    require_admin_token,
    require_current_worker,
    require_worker_auth,
)
from personal_ai_os.application.errors import ConflictError, NotFoundError
from personal_ai_os.application.services.workers import WorkerRegistryService
from personal_ai_os.domain.workers.types import TrustLevel, WorkerState


class WorkerEnrollRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=255)
    public_key: str | None = None
    capabilities: list[str]
    allowed_job_types: list[str] = Field(default_factory=list)
    max_concurrent_jobs: int = Field(default=1, ge=1)


class WorkerEnrollResponse(BaseModel):
    worker_id: uuid.UUID
    state: WorkerState
    created_at: datetime


class WorkerApproveRequest(BaseModel):
    trust_level: TrustLevel
    allowed_job_types: list[str]
    max_concurrent_jobs: int = Field(ge=1)


class WorkerHeartbeatRequest(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict)


class WorkerSummaryResponse(BaseModel):
    worker_id: uuid.UUID
    display_name: str
    state: WorkerState
    trust_level: TrustLevel
    capabilities: list[str]
    approved_capabilities: list[str] = Field(default_factory=list)
    effective_capabilities: list[str] = Field(default_factory=list)
    allowed_job_types: list[str]
    max_concurrent_jobs: int
    public_key: str | None
    last_heartbeat_at: datetime | None
    created_at: datetime
    approved_at: datetime | None
    disabled_at: datetime | None
    agent_version: str | None = None


class WorkerApproveResponse(BaseModel):
    worker: WorkerSummaryResponse
    credential_token: str
    credential_issued_at: datetime


class WorkerHeartbeatResponse(BaseModel):
    worker_id: uuid.UUID
    state: WorkerState
    last_heartbeat_at: datetime


router = APIRouter(prefix="/api/v1/workers", tags=["workers"])


@router.post("/enroll", response_model=WorkerEnrollResponse, status_code=status.HTTP_201_CREATED)
async def enroll_worker(
    payload: WorkerEnrollRequest,
    service: Annotated[WorkerRegistryService, Depends(get_worker_registry_service)],
) -> WorkerEnrollResponse:
    result = await service.enroll_worker(
        display_name=payload.display_name,
        public_key=payload.public_key,
        capabilities=payload.capabilities,
        allowed_job_types=payload.allowed_job_types,
        max_concurrent_jobs=payload.max_concurrent_jobs,
    )
    return WorkerEnrollResponse(
        worker_id=result.worker_id,
        state=result.state,
        created_at=result.created_at,
    )


@router.post(
    "/{worker_id}/approve",
    response_model=WorkerApproveResponse,
    dependencies=[Depends(require_admin_token)],
)
async def approve_worker(
    worker_id: uuid.UUID,
    payload: WorkerApproveRequest,
    service: Annotated[WorkerRegistryService, Depends(get_worker_registry_service)],
) -> WorkerApproveResponse:
    try:
        result = await service.approve_worker(
            worker_id=worker_id,
            trust_level=payload.trust_level,
            allowed_job_types=payload.allowed_job_types,
            max_concurrent_jobs=payload.max_concurrent_jobs,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return WorkerApproveResponse(
        worker=_worker_summary_response(result.worker),
        credential_token=result.credential_token,
        credential_issued_at=result.credential_issued_at,
    )


@router.post(
    "/{worker_id}/heartbeat",
    response_model=WorkerHeartbeatResponse,
    dependencies=[Depends(require_worker_auth)],
)
async def heartbeat_worker(
    worker_id: uuid.UUID,
    payload: WorkerHeartbeatRequest,
    service: Annotated[WorkerRegistryService, Depends(get_worker_registry_service)],
) -> WorkerHeartbeatResponse:
    try:
        result = await service.record_heartbeat(worker_id=worker_id, payload=payload.payload)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return WorkerHeartbeatResponse(
        worker_id=result.worker_id,
        state=result.state,
        last_heartbeat_at=result.last_heartbeat_at,
    )


@router.get("/me", response_model=WorkerSummaryResponse)
async def get_current_worker(
    worker: Annotated[Any, Depends(require_current_worker)],
) -> WorkerSummaryResponse:
    return _worker_summary_response(worker)


@router.get(
    "",
    response_model=list[WorkerSummaryResponse],
    dependencies=[Depends(require_admin_token)],
)
async def list_workers(
    service: Annotated[WorkerRegistryService, Depends(get_worker_registry_service)],
    state: Annotated[WorkerState | None, Query()] = None,
    trust_level: Annotated[TrustLevel | None, Query()] = None,
) -> list[WorkerSummaryResponse]:
    workers = await service.list_workers(state=state, trust_level=trust_level)
    return [_worker_summary_response(worker) for worker in workers]


@router.get(
    "/{worker_id}",
    response_model=WorkerSummaryResponse,
    dependencies=[Depends(require_admin_token)],
)
async def get_worker(
    worker_id: uuid.UUID,
    service: Annotated[WorkerRegistryService, Depends(get_worker_registry_service)],
) -> WorkerSummaryResponse:
    try:
        worker = await service.get_worker(worker_id=worker_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return _worker_summary_response(worker)


@router.post(
    "/{worker_id}/drain",
    response_model=WorkerSummaryResponse,
    dependencies=[Depends(require_admin_token)],
)
async def drain_worker(
    worker_id: uuid.UUID,
    service: Annotated[WorkerRegistryService, Depends(get_worker_registry_service)],
) -> WorkerSummaryResponse:
    try:
        worker = await service.drain_worker(worker_id=worker_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return _worker_summary_response(worker)


@router.post(
    "/{worker_id}/revoke",
    response_model=WorkerSummaryResponse,
    dependencies=[Depends(require_admin_token)],
)
async def revoke_worker(
    worker_id: uuid.UUID,
    service: Annotated[WorkerRegistryService, Depends(get_worker_registry_service)],
) -> WorkerSummaryResponse:
    try:
        worker = await service.revoke_worker(worker_id=worker_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return _worker_summary_response(worker)


def _worker_summary_response(worker: Any) -> WorkerSummaryResponse:
    worker_identifier = getattr(worker, "worker_id", None)
    if worker_identifier is None:
        worker_identifier = worker.id
    capabilities = getattr(worker, "reported_capabilities", None)
    if capabilities is None:
        capabilities = worker.capabilities
    effective_capabilities = getattr(worker, "effective_capabilities", None)
    if effective_capabilities is None:
        effective_capabilities = worker.approved_capabilities
    return WorkerSummaryResponse(
        worker_id=worker_identifier,
        display_name=worker.display_name,
        state=worker.state,
        trust_level=worker.trust_level,
        capabilities=list(capabilities),
        approved_capabilities=list(worker.approved_capabilities),
        effective_capabilities=list(effective_capabilities),
        allowed_job_types=list(worker.allowed_job_types),
        max_concurrent_jobs=worker.max_concurrent_jobs,
        public_key=worker.public_key,
        last_heartbeat_at=worker.last_heartbeat_at,
        created_at=worker.created_at,
        approved_at=worker.approved_at,
        disabled_at=worker.disabled_at,
        agent_version=worker.agent_version,
    )
