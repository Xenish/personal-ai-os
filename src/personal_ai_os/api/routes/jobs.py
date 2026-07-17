from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from pydantic import BaseModel, Field

from personal_ai_os.api.dependencies import (
    get_job_leasing_service,
    require_admin_token,
    require_current_worker,
)
from personal_ai_os.application.errors import (
    AuthorizationError,
    CodedConflictError,
    ConflictError,
    InvalidRequestError,
    NotFoundError,
)
from personal_ai_os.application.services.jobs import (
    AttemptLeaseRenewalResult,
    AttemptTerminalResult,
    ClaimedJob,
    CreatedJob,
    JobDetail,
    JobLeasingService,
)
from personal_ai_os.domain.jobs.types import JobAttemptState, JobState
from personal_ai_os.domain.workers.types import TrustLevel
from personal_ai_os.persistence.models.workers import Worker


class CreateJobRequest(BaseModel):
    job_type: str = Field(min_length=1, max_length=100)
    priority: int = 0
    payload: dict[str, Any] = Field(default_factory=dict)
    required_capabilities: list[str] = Field(default_factory=list)
    required_trust_level: TrustLevel = TrustLevel.STANDARD
    max_attempts: int = Field(default=3, ge=1)
    available_at: datetime | None = None


class CreateJobResponse(BaseModel):
    job_id: uuid.UUID
    state: JobState
    job_type: str
    priority: int
    available_at: datetime
    created_at: datetime


class JobDetailResponse(BaseModel):
    job_id: uuid.UUID
    job_type: str
    state: JobState
    priority: int
    payload: dict[str, Any]
    result: dict[str, Any] | None
    execution_profile: str | None
    required_capabilities: list[str]
    required_trust_level: TrustLevel
    max_attempts: int
    available_at: datetime
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class EnqueuePythonScriptJobRequest(BaseModel):
    schema_version: int = Field(ge=1)
    script_artifact_id: uuid.UUID
    arguments: list[str] = Field(default_factory=list)


class ClaimJobResponse(BaseModel):
    job_id: uuid.UUID
    attempt_id: uuid.UUID
    job_type: str
    payload: dict[str, Any]
    lease_token: str
    lease_expires_at: datetime
    attempt_number: int


class AttemptLeaseRenewalRequest(BaseModel):
    lease_extension_seconds: int | None = Field(default=None, ge=1)
    payload: dict[str, Any] = Field(default_factory=dict)


class AttemptLeaseRenewalResponse(BaseModel):
    attempt_id: uuid.UUID
    state: JobAttemptState
    lease_expires_at: datetime


class AttemptCompleteRequest(BaseModel):
    result: dict[str, Any]


class AttemptFailRequest(BaseModel):
    error_code: str = Field(min_length=1, max_length=100)
    error_message: str = Field(min_length=1)
    retryable: bool = True
    result: dict[str, Any] | None = None


class AttemptTerminalResponse(BaseModel):
    job_id: uuid.UUID
    attempt_id: uuid.UUID
    job_state: JobState
    attempt_state: JobAttemptState


router = APIRouter(prefix="/api/v1", tags=["jobs"])


@router.post(
    "/jobs",
    response_model=CreateJobResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin_token)],
)
async def create_job(
    payload: CreateJobRequest,
    service: Annotated[JobLeasingService, Depends(get_job_leasing_service)],
) -> CreateJobResponse:
    try:
        result = await service.create_job(
            job_type=payload.job_type,
            priority=payload.priority,
            payload=payload.payload,
            required_capabilities=payload.required_capabilities,
            required_trust_level=payload.required_trust_level,
            max_attempts=payload.max_attempts,
            available_at=payload.available_at,
        )
    except InvalidRequestError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_conflict_detail(exc),
        ) from exc
    return _create_job_response(result)


@router.post(
    "/jobs/{job_id}/enqueue",
    response_model=JobDetailResponse,
    dependencies=[Depends(require_admin_token)],
)
async def enqueue_python_script_job(
    job_id: uuid.UUID,
    payload: EnqueuePythonScriptJobRequest,
    service: Annotated[JobLeasingService, Depends(get_job_leasing_service)],
) -> JobDetailResponse:
    try:
        result = await service.enqueue_python_script_job(
            job_id=job_id,
            script_artifact_id=payload.script_artifact_id,
            schema_version=payload.schema_version,
            arguments=payload.arguments,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidRequestError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except (ConflictError, AuthorizationError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_conflict_detail(exc),
        ) from exc
    return _job_detail_response(result)


@router.get(
    "/jobs/{job_id}",
    response_model=JobDetailResponse,
    dependencies=[Depends(require_admin_token)],
)
async def get_job(
    job_id: uuid.UUID,
    service: Annotated[JobLeasingService, Depends(get_job_leasing_service)],
) -> JobDetailResponse:
    try:
        result = await service.get_job(job_id=job_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return _job_detail_response(result)


@router.post("/workers/me/jobs/claim", response_model=ClaimJobResponse)
async def claim_job(
    response: Response,
    worker: Annotated[Worker, Depends(require_current_worker)],
    service: Annotated[JobLeasingService, Depends(get_job_leasing_service)],
) -> ClaimJobResponse | Response:
    try:
        result = await service.claim_job(worker=worker)
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if result is None:
        response.status_code = status.HTTP_204_NO_CONTENT
        return response
    return _claim_job_response(result)


@router.post("/job-attempts/{attempt_id}/renew-lease", response_model=AttemptLeaseRenewalResponse)
async def renew_attempt_lease(
    attempt_id: uuid.UUID,
    payload: AttemptLeaseRenewalRequest,
    worker: Annotated[Worker, Depends(require_current_worker)],
    service: Annotated[JobLeasingService, Depends(get_job_leasing_service)],
    x_lease_token: Annotated[str | None, Header()] = None,
) -> AttemptLeaseRenewalResponse:
    if x_lease_token is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="missing lease token")
    try:
        result = await service.renew_attempt_lease(
            attempt_id=attempt_id,
            worker=worker,
            lease_token=x_lease_token,
            lease_extension_seconds=payload.lease_extension_seconds,
            payload=payload.payload,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return _attempt_lease_renewal_response(result)


@router.post("/job-attempts/{attempt_id}/complete", response_model=AttemptTerminalResponse)
async def complete_attempt(
    attempt_id: uuid.UUID,
    payload: AttemptCompleteRequest,
    worker: Annotated[Worker, Depends(require_current_worker)],
    service: Annotated[JobLeasingService, Depends(get_job_leasing_service)],
    x_lease_token: Annotated[str | None, Header()] = None,
) -> AttemptTerminalResponse:
    if x_lease_token is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="missing lease token")
    try:
        result = await service.complete_attempt(
            attempt_id=attempt_id,
            worker=worker,
            lease_token=x_lease_token,
            result=payload.result,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return _attempt_terminal_response(result)


@router.post("/job-attempts/{attempt_id}/fail", response_model=AttemptTerminalResponse)
async def fail_attempt(
    attempt_id: uuid.UUID,
    payload: AttemptFailRequest,
    worker: Annotated[Worker, Depends(require_current_worker)],
    service: Annotated[JobLeasingService, Depends(get_job_leasing_service)],
    x_lease_token: Annotated[str | None, Header()] = None,
) -> AttemptTerminalResponse:
    if x_lease_token is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="missing lease token")
    try:
        result = await service.fail_attempt(
            attempt_id=attempt_id,
            worker=worker,
            lease_token=x_lease_token,
            error_code=payload.error_code,
            error_message=payload.error_message,
            retryable=payload.retryable,
            result=payload.result,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return _attempt_terminal_response(result)


def _create_job_response(result: CreatedJob) -> CreateJobResponse:
    return CreateJobResponse(
        job_id=result.job_id,
        state=result.state,
        job_type=result.job_type,
        priority=result.priority,
        available_at=result.available_at,
        created_at=result.created_at,
    )


def _job_detail_response(result: JobDetail) -> JobDetailResponse:
    return JobDetailResponse(
        job_id=result.job_id,
        job_type=result.job_type,
        state=result.state,
        priority=result.priority,
        payload=result.payload,
        result=result.result,
        execution_profile=result.execution_profile,
        required_capabilities=result.required_capabilities,
        required_trust_level=result.required_trust_level,
        max_attempts=result.max_attempts,
        available_at=result.available_at,
        created_at=result.created_at,
        started_at=result.started_at,
        completed_at=result.completed_at,
    )


def _claim_job_response(result: ClaimedJob) -> ClaimJobResponse:
    return ClaimJobResponse(
        job_id=result.job_id,
        attempt_id=result.attempt_id,
        job_type=result.job_type,
        payload=result.payload,
        lease_token=result.lease_token,
        lease_expires_at=result.lease_expires_at,
        attempt_number=result.attempt_number,
    )


def _attempt_lease_renewal_response(
    result: AttemptLeaseRenewalResult,
) -> AttemptLeaseRenewalResponse:
    return AttemptLeaseRenewalResponse(
        attempt_id=result.attempt_id,
        state=result.state,
        lease_expires_at=result.lease_expires_at,
    )


def _attempt_terminal_response(result: AttemptTerminalResult) -> AttemptTerminalResponse:
    return AttemptTerminalResponse(
        job_id=result.job_id,
        attempt_id=result.attempt_id,
        job_state=result.job_state,
        attempt_state=result.attempt_state,
    )


def _conflict_detail(exc: ConflictError | AuthorizationError) -> str | dict[str, str]:
    if isinstance(exc, CodedConflictError):
        return {"code": exc.error_code, "message": str(exc)}
    return str(exc)
