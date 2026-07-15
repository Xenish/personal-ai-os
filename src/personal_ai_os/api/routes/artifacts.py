from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import datetime
from typing import Annotated, BinaryIO

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict

from personal_ai_os.api.dependencies import (
    get_artifact_service,
    require_admin_token,
    require_current_worker,
)
from personal_ai_os.application.errors import (
    AuthorizationError,
    ConflictError,
    InvalidRequestError,
    NotFoundError,
    PayloadTooLargeError,
)
from personal_ai_os.application.services.artifacts import ArtifactDownload, ArtifactService
from personal_ai_os.domain.jobs.types import ArtifactRole
from personal_ai_os.persistence.models.workers import Worker


class ArtifactSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    artifact_id: uuid.UUID
    job_id: uuid.UUID
    attempt_id: uuid.UUID | None
    role: ArtifactRole
    logical_path: str
    content_type: str
    size_bytes: int
    sha256: str
    created_at: datetime


router = APIRouter(prefix="/api/v1", tags=["artifacts"])


@router.post(
    "/jobs/{job_id}/artifacts/input",
    response_model=ArtifactSummaryResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin_token)],
)
async def create_input_artifact(
    job_id: uuid.UUID,
    logical_path: Annotated[str, Form()],
    upload: Annotated[UploadFile, File()],
    service: Annotated[ArtifactService, Depends(get_artifact_service)],
) -> ArtifactSummaryResponse:
    try:
        artifact = await service.create_input_artifact(
            job_id=job_id,
            logical_path=logical_path,
            content_type=upload.content_type or "application/octet-stream",
            file_stream=upload.file,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidRequestError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except PayloadTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=str(exc),
        ) from exc
    return ArtifactSummaryResponse.model_validate(artifact)


@router.get(
    "/jobs/{job_id}/artifacts",
    response_model=list[ArtifactSummaryResponse],
    dependencies=[Depends(require_admin_token)],
)
async def list_job_artifacts(
    job_id: uuid.UUID,
    service: Annotated[ArtifactService, Depends(get_artifact_service)],
) -> list[ArtifactSummaryResponse]:
    try:
        artifacts = await service.list_job_artifacts(job_id=job_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return [ArtifactSummaryResponse.model_validate(artifact) for artifact in artifacts]


@router.get(
    "/artifacts/{artifact_id}/download",
    dependencies=[Depends(require_admin_token)],
)
async def download_artifact_as_admin(
    artifact_id: uuid.UUID,
    service: Annotated[ArtifactService, Depends(get_artifact_service)],
) -> StreamingResponse:
    try:
        artifact = await service.get_artifact_for_admin_download(artifact_id=artifact_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return _download_response(service=service, artifact=artifact)


@router.post(
    "/job-attempts/{attempt_id}/artifacts/output",
    response_model=ArtifactSummaryResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_output_artifact(
    attempt_id: uuid.UUID,
    logical_path: Annotated[str, Form()],
    upload: Annotated[UploadFile, File()],
    worker: Annotated[Worker, Depends(require_current_worker)],
    service: Annotated[ArtifactService, Depends(get_artifact_service)],
    x_lease_token: Annotated[str | None, Header()] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ArtifactSummaryResponse:
    if x_lease_token is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="missing lease token")
    try:
        artifact = await service.upload_output_artifact(
            attempt_id=attempt_id,
            worker=worker,
            lease_token=x_lease_token,
            logical_path=logical_path,
            content_type=upload.content_type or "application/octet-stream",
            file_stream=upload.file,
            idempotency_key=idempotency_key,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except InvalidRequestError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except PayloadTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=str(exc),
        ) from exc
    return ArtifactSummaryResponse.model_validate(artifact)


@router.get(
    "/job-attempts/{attempt_id}/artifacts/input",
    response_model=list[ArtifactSummaryResponse],
)
async def list_input_artifacts_for_attempt(
    attempt_id: uuid.UUID,
    worker: Annotated[Worker, Depends(require_current_worker)],
    service: Annotated[ArtifactService, Depends(get_artifact_service)],
    x_lease_token: Annotated[str | None, Header()] = None,
) -> list[ArtifactSummaryResponse]:
    if x_lease_token is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="missing lease token")
    try:
        artifacts = await service.list_input_artifacts_for_attempt(
            attempt_id=attempt_id,
            worker=worker,
            lease_token=x_lease_token,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return [ArtifactSummaryResponse.model_validate(artifact) for artifact in artifacts]


@router.get("/job-attempts/{attempt_id}/artifacts/{artifact_id}/download")
async def download_input_artifact_for_attempt(
    attempt_id: uuid.UUID,
    artifact_id: uuid.UUID,
    worker: Annotated[Worker, Depends(require_current_worker)],
    service: Annotated[ArtifactService, Depends(get_artifact_service)],
    x_lease_token: Annotated[str | None, Header()] = None,
) -> StreamingResponse:
    if x_lease_token is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="missing lease token")
    try:
        artifact = await service.get_input_artifact_for_attempt_download(
            attempt_id=attempt_id,
            artifact_id=artifact_id,
            worker=worker,
            lease_token=x_lease_token,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return _download_response(service=service, artifact=artifact)


def _download_response(
    *,
    service: ArtifactService,
    artifact: ArtifactDownload,
) -> StreamingResponse:
    stream = service.open_download_stream(artifact.storage_key)
    response = StreamingResponse(
        _stream_chunks(stream),
        media_type=artifact.artifact.content_type,
    )
    response.headers["Content-Disposition"] = (
        f'attachment; filename="{artifact.artifact.logical_path.rsplit("/", 1)[-1]}"'
    )
    return response


def _stream_chunks(stream: BinaryIO) -> Iterator[bytes]:
    try:
        while True:
            chunk = stream.read(64 * 1024)
            if not chunk:
                break
            yield chunk
    finally:
        stream.close()
