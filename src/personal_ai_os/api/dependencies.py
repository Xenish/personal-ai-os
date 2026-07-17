from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Annotated, cast

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from personal_ai_os.application.errors import AuthorizationError, NotFoundError
from personal_ai_os.application.services.artifacts import ArtifactService
from personal_ai_os.application.services.jobs import JobLeasingService
from personal_ai_os.application.services.operator import OperatorService
from personal_ai_os.application.services.skill_registry import SkillRegistryService
from personal_ai_os.application.services.tool_registry import ToolRegistryService
from personal_ai_os.application.services.worker_pairings import WorkerPairingService
from personal_ai_os.application.services.workers import WorkerRegistryService
from personal_ai_os.artifacts.store import ArtifactStore
from personal_ai_os.persistence.db import DatabaseSessionFactory
from personal_ai_os.persistence.models.workers import Worker
from personal_ai_os.persistence.repositories.workers import WorkerRepository
from personal_ai_os.settings import Settings


def get_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def get_db_factory(request: Request) -> DatabaseSessionFactory:
    return cast(DatabaseSessionFactory, request.app.state.db_factory)


def get_artifact_store(request: Request) -> ArtifactStore:
    return cast(ArtifactStore, request.app.state.artifact_store)


async def get_db_session(
    db_factory: Annotated[DatabaseSessionFactory, Depends(get_db_factory)],
) -> AsyncIterator[AsyncSession]:
    async with db_factory.session() as session:
        yield session


async def get_worker_registry_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> WorkerRegistryService:
    return WorkerRegistryService(session=session)


async def get_job_leasing_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> JobLeasingService:
    return JobLeasingService(session=session, settings=settings)


async def get_artifact_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    artifact_store: Annotated[ArtifactStore, Depends(get_artifact_store)],
) -> ArtifactService:
    return ArtifactService(session=session, settings=settings, artifact_store=artifact_store)


async def get_operator_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> OperatorService:
    return OperatorService(session=session, settings=settings)


async def get_tool_registry_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ToolRegistryService:
    return ToolRegistryService(session=session, settings=settings)


async def get_skill_registry_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SkillRegistryService:
    return SkillRegistryService(session=session, settings=settings)


async def get_worker_pairing_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> WorkerPairingService:
    return WorkerPairingService(session=session, settings=settings)


async def require_admin_token(
    settings: Annotated[Settings, Depends(get_settings)],
    x_admin_token: Annotated[str | None, Header()] = None,
) -> None:
    if x_admin_token != settings.admin_api_token_value:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid admin token",
        )


async def require_worker_auth(
    worker_id: uuid.UUID,
    service: Annotated[WorkerRegistryService, Depends(get_worker_registry_service)],
    authorization: Annotated[str | None, Header()] = None,
) -> Worker:
    if authorization is None or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing worker bearer token",
        )
    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing worker bearer token",
        )
    try:
        return await service.authenticate_worker_credential(
            worker_id=worker_id,
            credential_token=token,
        )
    except AuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


async def require_current_worker(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    authorization: Annotated[str | None, Header()] = None,
) -> Worker:
    if authorization is None or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing worker bearer token",
        )
    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing worker bearer token",
        )
    worker = await WorkerRepository(session).get_worker_by_credential_token(token)
    if worker is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="invalid worker credential",
        )
    return worker
