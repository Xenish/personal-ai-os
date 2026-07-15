from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, status

from personal_ai_os.api.dependencies import (
    get_worker_pairing_service,
    require_admin_token,
)
from personal_ai_os.api.schemas.operator import (
    WorkerPairingApproveRequest,
    WorkerPairingClaimRequest,
    WorkerPairingClaimResponse,
    WorkerPairingCreateResponse,
    WorkerPairingItemResponse,
    WorkerPairingListResponse,
    WorkerPairingStatusResponse,
)
from personal_ai_os.application.errors import AuthorizationError, ConflictError, NotFoundError
from personal_ai_os.application.services.worker_pairings import WorkerPairingService
from personal_ai_os.domain.workers.types import WorkerPairingState

router = APIRouter(prefix="/api/v1/worker-pairings", tags=["worker-pairings"])


@router.post(
    "",
    response_model=WorkerPairingCreateResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin_token)],
)
async def create_pairing(
    service: Annotated[WorkerPairingService, Depends(get_worker_pairing_service)],
) -> WorkerPairingCreateResponse:
    result = await service.create_pairing()
    return WorkerPairingCreateResponse(
        pairing_id=result.pairing_id,
        pairing_code=result.pairing_code,
        expires_at=result.expires_at,
    )


@router.post("/claim", response_model=WorkerPairingClaimResponse)
async def claim_pairing(
    payload: WorkerPairingClaimRequest,
    service: Annotated[WorkerPairingService, Depends(get_worker_pairing_service)],
) -> WorkerPairingClaimResponse:
    try:
        result = await service.claim_pairing(
            pairing_code=payload.pairing_code,
            display_name=payload.display_name,
            public_key=payload.public_key,
            reported_capabilities=payload.reported_capabilities,
            agent_version=payload.agent_version,
        )
    except (AuthorizationError, ConflictError) as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN
            if isinstance(exc, AuthorizationError)
            else status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return WorkerPairingClaimResponse(
        pairing_id=result.pairing_id,
        bootstrap_secret=result.bootstrap_secret,
        status=result.status,
    )


@router.get(
    "",
    response_model=WorkerPairingListResponse,
    dependencies=[Depends(require_admin_token)],
)
async def list_pairings(
    service: Annotated[WorkerPairingService, Depends(get_worker_pairing_service)],
    cursor: str | None = None,
    limit: int | None = None,
    state: WorkerPairingState | None = None,
) -> WorkerPairingListResponse:
    items, next_cursor = await service.list_pairings(cursor=cursor, limit=limit, state=state)
    return WorkerPairingListResponse(
        items=[WorkerPairingItemResponse.model_validate(item) for item in items],
        next_cursor=next_cursor,
    )


@router.get(
    "/{pairing_id}",
    response_model=WorkerPairingItemResponse,
    dependencies=[Depends(require_admin_token)],
)
async def get_pairing(
    pairing_id: uuid.UUID,
    service: Annotated[WorkerPairingService, Depends(get_worker_pairing_service)],
) -> WorkerPairingItemResponse:
    try:
        item = await service.get_pairing_detail(pairing_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return WorkerPairingItemResponse.model_validate(item)


@router.post("/{pairing_id}/approve", dependencies=[Depends(require_admin_token)])
async def approve_pairing(
    pairing_id: uuid.UUID,
    payload: WorkerPairingApproveRequest,
    service: Annotated[WorkerPairingService, Depends(get_worker_pairing_service)],
) -> dict[str, str]:
    try:
        await service.approve_pairing(
            pairing_id,
            trust_level=payload.trust_level,
            allowed_job_types=payload.allowed_job_types,
            approved_capabilities=payload.approved_capabilities,
            max_concurrent_jobs=payload.max_concurrent_jobs,
            display_name_override=payload.display_name_override,
        )
    except (NotFoundError, ConflictError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND
            if isinstance(exc, NotFoundError)
            else status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return {"status": "approved"}


@router.post("/{pairing_id}/reject", dependencies=[Depends(require_admin_token)])
async def reject_pairing(
    pairing_id: uuid.UUID,
    service: Annotated[WorkerPairingService, Depends(get_worker_pairing_service)],
) -> dict[str, str]:
    try:
        await service.reject_pairing(pairing_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return {"status": "rejected"}


@router.get("/{pairing_id}/status", response_model=WorkerPairingStatusResponse)
async def get_pairing_status(
    pairing_id: uuid.UUID,
    service: Annotated[WorkerPairingService, Depends(get_worker_pairing_service)],
    authorization: Annotated[str | None, Header()] = None,
) -> WorkerPairingStatusResponse:
    if authorization is None or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing bootstrap secret",
        )
    token = authorization.removeprefix("Bearer ").strip()
    try:
        result = await service.get_pairing_status(pairing_id, bootstrap_secret=token)
    except (AuthorizationError, ConflictError) as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN
            if isinstance(exc, AuthorizationError)
            else status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return WorkerPairingStatusResponse(
        pairing_id=result.pairing_id,
        status=result.status,
        worker_id=result.worker_id,
        worker_credential=result.worker_credential,
    )
