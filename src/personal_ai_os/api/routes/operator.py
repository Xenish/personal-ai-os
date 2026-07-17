from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from personal_ai_os.api.dependencies import (
    get_artifact_service,
    get_operator_service,
    get_skill_registry_service,
    get_tool_registry_service,
    require_admin_token,
)
from personal_ai_os.api.schemas.operator import (
    ArtifactAggregateSummary,
    ArtifactSummaryResponse,
    AttemptListResponse,
    AttemptSummaryResponse,
    AuditEventListResponse,
    AuditEventResponse,
    JobDetailResponse,
    JobListResponse,
    JobStateSummary,
    JobSummaryResponse,
    OperatorSummaryResponse,
    RecentFailureResponse,
    SkillDetailResponse,
    SkillListResponse,
    SkillSummaryResponse,
    SkillVersionListResponse,
    SkillVersionResponse,
    ToolActivateVersionRequest,
    ToolDetailResponse,
    ToolListResponse,
    ToolSummaryResponse,
    ToolVersionListResponse,
    ToolVersionResponse,
    WorkerListResponse,
    WorkerPolicyUpdateRequest,
    WorkerStateSummary,
    WorkerSummaryResponse,
)
from personal_ai_os.application.errors import ConflictError, InvalidRequestError, NotFoundError
from personal_ai_os.application.services.artifacts import ArtifactService
from personal_ai_os.application.services.operator import OperatorService
from personal_ai_os.application.services.skill_registry import SkillRegistryService
from personal_ai_os.application.services.tool_registry import ToolRegistryService
from personal_ai_os.domain.jobs.types import JobState
from personal_ai_os.domain.workers.types import TrustLevel, WorkerState

router = APIRouter(
    prefix="/api/v1/operator",
    tags=["operator"],
    dependencies=[Depends(require_admin_token)],
)


@router.get("/summary", response_model=OperatorSummaryResponse)
async def get_summary(
    service: Annotated[OperatorService, Depends(get_operator_service)],
) -> OperatorSummaryResponse:
    summary = await service.get_summary()
    return OperatorSummaryResponse(
        workers=WorkerStateSummary(**summary.worker_counts),
        jobs=JobStateSummary(**summary.job_counts),
        artifacts=ArtifactAggregateSummary(
            count=summary.artifact_count,
            total_size_bytes=summary.artifact_total_size_bytes,
        ),
        recent_failures=[
            RecentFailureResponse(
                job_id=item.job_id,
                job_type=item.job_type,
                error_code=item.error_code,
                completed_at=item.completed_at,
            )
            for item in summary.recent_failures
        ],
        generated_at=summary.generated_at,
    )


@router.get("/tools", response_model=ToolListResponse)
async def list_tools(
    service: Annotated[ToolRegistryService, Depends(get_tool_registry_service)],
    cursor: str | None = None,
    limit: int | None = None,
) -> ToolListResponse:
    try:
        result = await service.list_tools(cursor=cursor, limit=limit)
    except InvalidRequestError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return ToolListResponse(
        items=[ToolSummaryResponse.model_validate(item) for item in result.items],
        next_cursor=result.next_cursor,
    )


@router.get("/tools/{tool_id}", response_model=ToolDetailResponse)
async def get_tool(
    tool_id: str,
    service: Annotated[ToolRegistryService, Depends(get_tool_registry_service)],
) -> ToolDetailResponse:
    try:
        item = await service.get_tool_detail(tool_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return ToolDetailResponse.model_validate(item)


@router.get("/tools/{tool_id}/versions", response_model=ToolVersionListResponse)
async def list_tool_versions(
    tool_id: str,
    service: Annotated[ToolRegistryService, Depends(get_tool_registry_service)],
) -> ToolVersionListResponse:
    try:
        items = await service.list_tool_versions(tool_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return ToolVersionListResponse(
        items=[ToolVersionResponse.model_validate(item) for item in items]
    )


@router.get("/skills", response_model=SkillListResponse)
async def list_skills(
    service: Annotated[SkillRegistryService, Depends(get_skill_registry_service)],
    cursor: str | None = None,
    limit: int | None = None,
) -> SkillListResponse:
    try:
        result = await service.list_skills(cursor=cursor, limit=limit)
    except InvalidRequestError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return SkillListResponse(
        items=[SkillSummaryResponse.model_validate(item) for item in result.items],
        next_cursor=result.next_cursor,
    )


@router.get("/skills/{skill_id}", response_model=SkillDetailResponse)
async def get_skill(
    skill_id: str,
    service: Annotated[SkillRegistryService, Depends(get_skill_registry_service)],
) -> SkillDetailResponse:
    try:
        item = await service.get_skill(skill_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return SkillDetailResponse.model_validate(item)


@router.get("/skills/{skill_id}/versions", response_model=SkillVersionListResponse)
async def list_skill_versions(
    skill_id: str,
    service: Annotated[SkillRegistryService, Depends(get_skill_registry_service)],
) -> SkillVersionListResponse:
    try:
        items = await service.list_skill_versions(skill_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return SkillVersionListResponse(
        items=[SkillVersionResponse.model_validate(item) for item in items]
    )


@router.post("/tools/{tool_id}/enable", response_model=ToolDetailResponse)
async def enable_tool(
    tool_id: str,
    service: Annotated[ToolRegistryService, Depends(get_tool_registry_service)],
) -> ToolDetailResponse:
    try:
        item = await service.enable_tool(tool_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return ToolDetailResponse.model_validate(item)


@router.post("/tools/{tool_id}/disable", response_model=ToolDetailResponse)
async def disable_tool(
    tool_id: str,
    service: Annotated[ToolRegistryService, Depends(get_tool_registry_service)],
) -> ToolDetailResponse:
    try:
        item = await service.disable_tool(tool_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return ToolDetailResponse.model_validate(item)


@router.post("/tools/{tool_id}/activate-version", response_model=ToolDetailResponse)
async def activate_tool_version(
    tool_id: str,
    payload: ToolActivateVersionRequest,
    service: Annotated[ToolRegistryService, Depends(get_tool_registry_service)],
) -> ToolDetailResponse:
    try:
        item = await service.activate_tool_version(tool_id, version=payload.version)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return ToolDetailResponse.model_validate(item)


@router.get("/workers", response_model=WorkerListResponse)
async def list_workers(
    service: Annotated[OperatorService, Depends(get_operator_service)],
    cursor: str | None = None,
    limit: int | None = None,
    state: Annotated[WorkerState | None, Query()] = None,
    trust_level: Annotated[TrustLevel | None, Query()] = None,
    allowed_job_type: str | None = None,
    effective_capability: str | None = None,
    search: str | None = None,
) -> WorkerListResponse:
    try:
        result = await service.list_workers(
            cursor=cursor,
            limit=limit,
            state=state,
            trust_level=trust_level,
            allowed_job_type=allowed_job_type,
            effective_capability=effective_capability,
            search=search,
        )
    except InvalidRequestError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return WorkerListResponse(
        items=[WorkerSummaryResponse.model_validate(item) for item in result.items],
        next_cursor=result.next_cursor,
    )


@router.get("/workers/{worker_id}", response_model=WorkerSummaryResponse)
async def get_worker(
    worker_id: uuid.UUID,
    service: Annotated[OperatorService, Depends(get_operator_service)],
) -> WorkerSummaryResponse:
    try:
        item = await service.get_worker_detail(worker_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return WorkerSummaryResponse.model_validate(item)


@router.post("/workers/{worker_id}/drain", response_model=WorkerSummaryResponse)
async def drain_worker(
    worker_id: uuid.UUID,
    service: Annotated[OperatorService, Depends(get_operator_service)],
) -> WorkerSummaryResponse:
    try:
        item = await service.drain_worker(worker_id)
    except (NotFoundError, ConflictError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND
            if isinstance(exc, NotFoundError)
            else status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return WorkerSummaryResponse.model_validate(item)


@router.post("/workers/{worker_id}/disable", response_model=WorkerSummaryResponse)
async def disable_worker(
    worker_id: uuid.UUID,
    service: Annotated[OperatorService, Depends(get_operator_service)],
) -> WorkerSummaryResponse:
    try:
        item = await service.set_worker_enabled(worker_id, enabled=False)
    except (NotFoundError, ConflictError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND
            if isinstance(exc, NotFoundError)
            else status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return WorkerSummaryResponse.model_validate(item)


@router.post("/workers/{worker_id}/enable", response_model=WorkerSummaryResponse)
async def enable_worker(
    worker_id: uuid.UUID,
    service: Annotated[OperatorService, Depends(get_operator_service)],
) -> WorkerSummaryResponse:
    try:
        item = await service.set_worker_enabled(worker_id, enabled=True)
    except (NotFoundError, ConflictError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND
            if isinstance(exc, NotFoundError)
            else status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return WorkerSummaryResponse.model_validate(item)


@router.post("/workers/{worker_id}/revoke", response_model=WorkerSummaryResponse)
async def revoke_worker(
    worker_id: uuid.UUID,
    service: Annotated[OperatorService, Depends(get_operator_service)],
) -> WorkerSummaryResponse:
    try:
        item = await service.revoke_worker(worker_id)
    except (NotFoundError, ConflictError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND
            if isinstance(exc, NotFoundError)
            else status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return WorkerSummaryResponse.model_validate(item)


@router.patch("/workers/{worker_id}/policy", response_model=WorkerSummaryResponse)
async def update_worker_policy(
    worker_id: uuid.UUID,
    payload: WorkerPolicyUpdateRequest,
    service: Annotated[OperatorService, Depends(get_operator_service)],
) -> WorkerSummaryResponse:
    try:
        item = await service.update_worker_policy(
            worker_id,
            trust_level=payload.trust_level,
            allowed_job_types=payload.allowed_job_types,
            approved_capabilities=payload.approved_capabilities,
            max_concurrent_jobs=payload.max_concurrent_jobs,
        )
    except (NotFoundError, ConflictError, InvalidRequestError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND
            if isinstance(exc, NotFoundError)
            else status.HTTP_409_CONFLICT
            if isinstance(exc, ConflictError)
            else status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return WorkerSummaryResponse.model_validate(item)


@router.get("/jobs", response_model=JobListResponse)
async def list_jobs(
    service: Annotated[OperatorService, Depends(get_operator_service)],
    cursor: str | None = None,
    limit: int | None = None,
    state: Annotated[JobState | None, Query()] = None,
    job_type: str | None = None,
    worker_id: uuid.UUID | None = None,
    created_after: datetime | None = None,
    created_before: datetime | None = None,
    failure_code: str | None = None,
) -> JobListResponse:
    try:
        result = await service.list_jobs(
            cursor=cursor,
            limit=limit,
            state=state,
            job_type=job_type,
            worker_id=worker_id,
            created_after=created_after,
            created_before=created_before,
            failure_code=failure_code,
        )
    except InvalidRequestError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return JobListResponse(
        items=[JobSummaryResponse.model_validate(item) for item in result.items],
        next_cursor=result.next_cursor,
    )


@router.get("/jobs/{job_id}", response_model=JobDetailResponse)
async def get_job(
    job_id: uuid.UUID,
    service: Annotated[OperatorService, Depends(get_operator_service)],
) -> JobDetailResponse:
    try:
        item = await service.get_job_detail(job_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return JobDetailResponse.model_validate(item)


@router.get("/jobs/{job_id}/attempts", response_model=AttemptListResponse)
async def list_attempts(
    job_id: uuid.UUID,
    service: Annotated[OperatorService, Depends(get_operator_service)],
) -> AttemptListResponse:
    try:
        result = await service.list_job_attempts(job_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return AttemptListResponse(
        items=[AttemptSummaryResponse.model_validate(item) for item in result.items],
        next_cursor=result.next_cursor,
    )


@router.post("/jobs/{job_id}/cancel", response_model=JobDetailResponse)
async def cancel_job(
    job_id: uuid.UUID,
    service: Annotated[OperatorService, Depends(get_operator_service)],
) -> JobDetailResponse:
    try:
        item = await service.cancel_job(job_id)
    except (NotFoundError, ConflictError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND
            if isinstance(exc, NotFoundError)
            else status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return JobDetailResponse.model_validate(item)


@router.get("/jobs/{job_id}/artifacts", response_model=list[ArtifactSummaryResponse])
async def list_job_artifacts(
    job_id: uuid.UUID,
    service: Annotated[OperatorService, Depends(get_operator_service)],
) -> list[ArtifactSummaryResponse]:
    try:
        detail = await service.get_job_detail(job_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return [ArtifactSummaryResponse.model_validate(item) for item in detail["artifacts"]]


@router.get("/artifacts/{artifact_id}", response_model=ArtifactSummaryResponse)
async def get_artifact(
    artifact_id: uuid.UUID,
    service: Annotated[OperatorService, Depends(get_operator_service)],
) -> ArtifactSummaryResponse:
    try:
        item = await service.get_artifact_detail(artifact_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return ArtifactSummaryResponse.model_validate(item)


@router.get("/artifacts/{artifact_id}/download")
async def download_artifact(
    artifact_id: uuid.UUID,
    service: Annotated[ArtifactService, Depends(get_artifact_service)],
) -> object:
    try:
        artifact = await service.get_artifact_for_admin_download(artifact_id=artifact_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    from personal_ai_os.api.routes.artifacts import _download_response

    return _download_response(service=service, artifact=artifact)


@router.get("/events", response_model=AuditEventListResponse)
async def list_events(
    service: Annotated[OperatorService, Depends(get_operator_service)],
    cursor: str | None = None,
    limit: int | None = None,
    event_type: str | None = None,
    worker_id: uuid.UUID | None = None,
    job_id: uuid.UUID | None = None,
    attempt_id: uuid.UUID | None = None,
    created_after: datetime | None = None,
    created_before: datetime | None = None,
) -> AuditEventListResponse:
    try:
        result = await service.list_events(
            cursor=cursor,
            limit=limit,
            event_type=event_type,
            worker_id=worker_id,
            job_id=job_id,
            attempt_id=attempt_id,
            created_after=created_after,
            created_before=created_before,
        )
    except InvalidRequestError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return AuditEventListResponse(
        items=[AuditEventResponse.model_validate(item) for item in result.items],
        next_cursor=result.next_cursor,
    )
