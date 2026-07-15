from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from personal_ai_os.domain.jobs.types import ArtifactRole
from personal_ai_os.persistence.models.jobs import Job, JobArtifact


class ArtifactRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_artifact(
        self,
        *,
        job_id: uuid.UUID,
        attempt_id: uuid.UUID | None,
        role: ArtifactRole,
        logical_path: str,
        storage_key: str,
        content_type: str,
        size_bytes: int,
        sha256: str,
        idempotency_key: str | None,
        metadata_json: dict[str, object],
    ) -> JobArtifact:
        artifact = JobArtifact(
            job_id=job_id,
            attempt_id=attempt_id,
            role=role,
            logical_path=logical_path,
            storage_key=storage_key,
            content_type=content_type,
            size_bytes=size_bytes,
            sha256=sha256,
            idempotency_key=idempotency_key,
            metadata_json=metadata_json,
        )
        self._session.add(artifact)
        await self._session.flush()
        return artifact

    async def get_artifact(self, artifact_id: uuid.UUID) -> JobArtifact | None:
        return await self._session.get(JobArtifact, artifact_id)

    async def get_job(self, job_id: uuid.UUID) -> Job | None:
        return await self._session.get(Job, job_id)

    async def list_job_artifacts(self, job_id: uuid.UUID) -> list[JobArtifact]:
        stmt = (
            select(JobArtifact)
            .where(JobArtifact.job_id == job_id)
            .order_by(
                JobArtifact.created_at.asc(),
                JobArtifact.logical_path.asc(),
            )
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def list_input_artifacts_for_job(self, job_id: uuid.UUID) -> list[JobArtifact]:
        stmt = (
            select(JobArtifact)
            .where(JobArtifact.job_id == job_id)
            .where(JobArtifact.role == ArtifactRole.INPUT)
            .order_by(JobArtifact.created_at.asc(), JobArtifact.logical_path.asc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def get_artifact_by_job_role_and_path(
        self,
        *,
        job_id: uuid.UUID,
        role: ArtifactRole,
        logical_path: str,
    ) -> JobArtifact | None:
        stmt = (
            select(JobArtifact)
            .where(JobArtifact.job_id == job_id)
            .where(JobArtifact.role == role)
            .where(JobArtifact.logical_path == logical_path)
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_artifact_by_attempt_role_and_path(
        self,
        *,
        attempt_id: uuid.UUID,
        role: ArtifactRole,
        logical_path: str,
    ) -> JobArtifact | None:
        stmt = (
            select(JobArtifact)
            .where(JobArtifact.attempt_id == attempt_id)
            .where(JobArtifact.role == role)
            .where(JobArtifact.logical_path == logical_path)
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_output_artifact_by_attempt_and_idempotency_key(
        self,
        *,
        attempt_id: uuid.UUID,
        idempotency_key: str,
    ) -> JobArtifact | None:
        stmt = (
            select(JobArtifact)
            .where(JobArtifact.attempt_id == attempt_id)
            .where(JobArtifact.role == ArtifactRole.OUTPUT)
            .where(JobArtifact.idempotency_key == idempotency_key)
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def count_output_artifacts_for_attempt(self, attempt_id: uuid.UUID) -> int:
        stmt = (
            select(func.count(JobArtifact.id))
            .where(JobArtifact.attempt_id == attempt_id)
            .where(JobArtifact.role == ArtifactRole.OUTPUT)
        )
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def sum_output_artifact_sizes_for_attempt(self, attempt_id: uuid.UUID) -> int:
        stmt = (
            select(func.coalesce(func.sum(JobArtifact.size_bytes), 0))
            .where(JobArtifact.attempt_id == attempt_id)
            .where(JobArtifact.role == ArtifactRole.OUTPUT)
        )
        result = await self._session.execute(stmt)
        return int(result.scalar_one())
