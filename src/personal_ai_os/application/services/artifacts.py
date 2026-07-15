from __future__ import annotations

import contextlib
import hashlib
import os
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from personal_ai_os.application.errors import (
    AuthorizationError,
    ConflictError,
    InvalidRequestError,
    NotFoundError,
    PayloadTooLargeError,
)
from personal_ai_os.artifacts.store import ArtifactStore
from personal_ai_os.domain.jobs.types import ArtifactRole, JobAttemptState
from personal_ai_os.persistence.models.audit import AuditEvent
from personal_ai_os.persistence.models.jobs import JobArtifact, JobAttempt
from personal_ai_os.persistence.models.workers import Worker
from personal_ai_os.persistence.repositories.artifacts import ArtifactRepository
from personal_ai_os.persistence.repositories.jobs import JobRepository
from personal_ai_os.settings import Settings


@dataclass(frozen=True)
class ArtifactSummary:
    artifact_id: uuid.UUID
    job_id: uuid.UUID
    attempt_id: uuid.UUID | None
    role: ArtifactRole
    logical_path: str
    content_type: str
    size_bytes: int
    sha256: str
    created_at: datetime


@dataclass(frozen=True)
class ArtifactDownload:
    artifact: ArtifactSummary
    storage_key: str


class ArtifactService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: Settings,
        artifact_store: ArtifactStore,
    ) -> None:
        self._session = session
        self._settings = settings
        self._artifact_store = artifact_store
        self._artifact_repository = ArtifactRepository(session)
        self._job_repository = JobRepository(session)

    async def create_input_artifact(
        self,
        *,
        job_id: uuid.UUID,
        logical_path: str,
        content_type: str,
        file_stream: BinaryIO,
    ) -> ArtifactSummary:
        normalized_path = _normalize_logical_path(logical_path)
        job = await self._artifact_repository.get_job(job_id)
        if job is None:
            raise NotFoundError("job not found")
        if job.job_type == "python_script" and str(job.state) != "created":
            raise ConflictError("python script job input artifacts are immutable after enqueue")
        existing = await self._artifact_repository.get_artifact_by_job_role_and_path(
            job_id=job_id,
            role=ArtifactRole.INPUT,
            logical_path=normalized_path,
        )
        if existing is not None:
            raise ConflictError("input artifact logical_path already exists for job")

        return await self._store_artifact(
            job_id=job_id,
            attempt_id=None,
            role=ArtifactRole.INPUT,
            logical_path=normalized_path,
            content_type=content_type,
            file_stream=file_stream,
            max_size_bytes=self._settings.artifact_max_input_size_bytes,
            actor_type="admin",
            actor_id="admin",
        )

    async def upload_output_artifact(
        self,
        *,
        attempt_id: uuid.UUID,
        worker: Worker,
        lease_token: str,
        logical_path: str,
        content_type: str,
        file_stream: BinaryIO,
        idempotency_key: str | None = None,
    ) -> ArtifactSummary:
        normalized_path = _normalize_logical_path(logical_path)
        attempt = await self._require_owned_active_attempt(
            attempt_id=attempt_id,
            worker=worker,
            lease_token=lease_token,
        )
        if attempt.job_id is None:
            raise ConflictError("job attempt is missing job reference")
        if attempt.state not in {JobAttemptState.ASSIGNED, JobAttemptState.RUNNING}:
            raise ConflictError("job attempt is already terminal")

        output_count = await self._artifact_repository.count_output_artifacts_for_attempt(
            attempt_id
        )
        if output_count >= self._settings.artifact_max_output_artifact_count:
            raise PayloadTooLargeError("output artifact count limit exceeded")

        output_size_total = await self._artifact_repository.sum_output_artifact_sizes_for_attempt(
            attempt_id
        )
        remaining_output_budget = (
            self._settings.artifact_max_output_total_size_bytes - output_size_total
        )
        if remaining_output_budget <= 0:
            raise PayloadTooLargeError("output artifact total size limit exceeded")

        max_size_bytes = min(
            self._settings.artifact_max_output_file_size_bytes,
            remaining_output_budget,
        )
        staged_upload = _stage_stream(file_stream=file_stream, max_size_bytes=max_size_bytes)
        try:
            if idempotency_key is not None:
                existing_idempotent = await (
                    self._artifact_repository.get_output_artifact_by_attempt_and_idempotency_key(
                        attempt_id=attempt_id,
                        idempotency_key=idempotency_key,
                    )
                )
                if existing_idempotent is not None:
                    if (
                        existing_idempotent.logical_path != normalized_path
                        or existing_idempotent.sha256 != staged_upload.sha256
                        or existing_idempotent.size_bytes != staged_upload.size_bytes
                    ):
                        raise ConflictError(
                            "output artifact idempotency key was already used for different content"
                        )
                    return _to_summary(existing_idempotent)

            existing = await self._artifact_repository.get_artifact_by_attempt_role_and_path(
                attempt_id=attempt_id,
                role=ArtifactRole.OUTPUT,
                logical_path=normalized_path,
            )
            if existing is not None:
                raise ConflictError("output artifact logical_path already exists for attempt")

            summary = await self._store_staged_artifact(
                job_id=attempt.job_id,
                attempt_id=attempt_id,
                role=ArtifactRole.OUTPUT,
                logical_path=normalized_path,
                content_type=content_type,
                staged_upload=staged_upload,
                actor_type="worker",
                actor_id=str(worker.id),
                idempotency_key=idempotency_key,
            )
            return summary
        finally:
            staged_upload.cleanup()

    async def list_job_artifacts(self, *, job_id: uuid.UUID) -> list[ArtifactSummary]:
        job = await self._artifact_repository.get_job(job_id)
        if job is None:
            raise NotFoundError("job not found")
        return [
            _to_summary(artifact)
            for artifact in await self._artifact_repository.list_job_artifacts(job_id)
        ]

    async def list_input_artifacts_for_attempt(
        self,
        *,
        attempt_id: uuid.UUID,
        worker: Worker,
        lease_token: str,
    ) -> list[ArtifactSummary]:
        attempt = await self._require_owned_active_attempt(
            attempt_id=attempt_id,
            worker=worker,
            lease_token=lease_token,
        )
        if attempt.job_id is None:
            raise ConflictError("job attempt is missing job reference")
        artifacts = await self._artifact_repository.list_input_artifacts_for_job(attempt.job_id)
        return [_to_summary(artifact) for artifact in artifacts]

    async def get_artifact_for_admin_download(
        self,
        *,
        artifact_id: uuid.UUID,
    ) -> ArtifactDownload:
        artifact = await self._artifact_repository.get_artifact(artifact_id)
        if artifact is None:
            raise NotFoundError("artifact not found")
        self._session.add(
            AuditEvent(
                event_type="artifact.downloaded",
                actor_type="admin",
                actor_id="admin",
                resource_type="artifact",
                resource_id=str(artifact.id),
                payload={"job_id": str(artifact.job_id), "role": artifact.role.value},
            )
        )
        await self._session.commit()
        return ArtifactDownload(artifact=_to_summary(artifact), storage_key=artifact.storage_key)

    async def get_input_artifact_for_attempt_download(
        self,
        *,
        attempt_id: uuid.UUID,
        artifact_id: uuid.UUID,
        worker: Worker,
        lease_token: str,
    ) -> ArtifactDownload:
        attempt = await self._require_owned_active_attempt(
            attempt_id=attempt_id,
            worker=worker,
            lease_token=lease_token,
        )
        artifact = await self._artifact_repository.get_artifact(artifact_id)
        if artifact is None:
            raise NotFoundError("artifact not found")
        if artifact.role is not ArtifactRole.INPUT:
            raise AuthorizationError("worker may only download input artifacts")
        if artifact.job_id != attempt.job_id:
            raise AuthorizationError("artifact does not belong to worker's claimed job")
        self._session.add(
            AuditEvent(
                event_type="artifact.downloaded",
                actor_type="worker",
                actor_id=str(worker.id),
                resource_type="artifact",
                resource_id=str(artifact.id),
                payload={"job_id": str(artifact.job_id), "role": artifact.role.value},
            )
        )
        await self._session.commit()
        return ArtifactDownload(artifact=_to_summary(artifact), storage_key=artifact.storage_key)

    def open_download_stream(self, storage_key: str) -> BinaryIO:
        return self._artifact_store.open_stream(storage_key)

    async def _store_artifact(
        self,
        *,
        job_id: uuid.UUID,
        attempt_id: uuid.UUID | None,
        role: ArtifactRole,
        logical_path: str,
        content_type: str,
        file_stream: BinaryIO,
        max_size_bytes: int,
        actor_type: str,
        actor_id: str,
    ) -> ArtifactSummary:
        staged_upload = _stage_stream(file_stream=file_stream, max_size_bytes=max_size_bytes)
        try:
            return await self._store_staged_artifact(
                job_id=job_id,
                attempt_id=attempt_id,
                role=role,
                logical_path=logical_path,
                content_type=content_type,
                staged_upload=staged_upload,
                actor_type=actor_type,
                actor_id=actor_id,
                idempotency_key=None,
            )
        finally:
            staged_upload.cleanup()

    async def _store_staged_artifact(
        self,
        *,
        job_id: uuid.UUID,
        attempt_id: uuid.UUID | None,
        role: ArtifactRole,
        logical_path: str,
        content_type: str,
        staged_upload: _StagedUpload,
        actor_type: str,
        actor_id: str,
        idempotency_key: str | None,
    ) -> ArtifactSummary:
        storage_key = uuid.uuid4().hex
        try:
            with staged_upload.path.open("rb") as staged_stream:
                stored = self._artifact_store.write_stream(
                    storage_key=storage_key,
                    stream=staged_stream,
                    max_size_bytes=staged_upload.size_bytes,
                )
        except ValueError as exc:  # pragma: no cover
            raise PayloadTooLargeError(str(exc)) from exc

        artifact: JobArtifact | None = None
        try:
            artifact = await self._artifact_repository.create_artifact(
                job_id=job_id,
                attempt_id=attempt_id,
                role=role,
                logical_path=logical_path,
                storage_key=stored.storage_key,
                content_type=content_type,
                size_bytes=stored.size_bytes,
                sha256=stored.sha256,
                idempotency_key=idempotency_key,
                metadata_json={},
            )
            self._session.add(
                AuditEvent(
                    event_type=f"artifact.{role.value}_stored",
                    actor_type=actor_type,
                    actor_id=actor_id,
                    resource_type="artifact",
                    resource_id=str(artifact.id),
                    payload={
                        "job_id": str(job_id),
                        "attempt_id": None if attempt_id is None else str(attempt_id),
                        "logical_path": logical_path,
                        "size_bytes": stored.size_bytes,
                        "content_type": content_type,
                    },
                )
            )
            await self._session.commit()
            await self._session.refresh(artifact)
            return _to_summary(artifact)
        except IntegrityError as exc:
            await self._session.rollback()
            self._artifact_store.delete(storage_key)
            raise ConflictError("artifact logical_path already exists") from exc
        except Exception:
            await self._session.rollback()
            self._artifact_store.delete(storage_key)
            raise

    async def _require_owned_active_attempt(
        self,
        *,
        attempt_id: uuid.UUID,
        worker: Worker,
        lease_token: str,
    ) -> JobAttempt:
        snapshot = await self._job_repository.get_attempt_access_snapshot(attempt_id)
        if snapshot is None:
            raise NotFoundError("job attempt not found")
        if snapshot.worker_id != worker.id or snapshot.lease_token_hash != _hash_token(lease_token):
            raise AuthorizationError("invalid lease token or worker ownership")
        if snapshot.state not in {JobAttemptState.ASSIGNED, JobAttemptState.RUNNING}:
            raise ConflictError("job attempt is already terminal")
        if not snapshot.lease_is_unexpired:
            raise ConflictError("job attempt lease has expired")
        attempt = await self._job_repository.get_attempt(attempt_id)
        if attempt is None:
            raise NotFoundError("job attempt not found")
        return attempt


def _normalize_logical_path(logical_path: str) -> str:
    if not logical_path.strip():
        raise InvalidRequestError("logical_path must not be empty")
    candidate = PurePosixPath(logical_path)
    if candidate.is_absolute():
        raise InvalidRequestError("absolute logical_path is not allowed")
    if any(part in {"..", ""} for part in candidate.parts):
        raise InvalidRequestError("path traversal is not allowed")
    normalized = candidate.as_posix()
    if normalized in {".", ""}:
        raise InvalidRequestError("logical_path must reference a file")
    return normalized


@dataclass(frozen=True)
class _StagedUpload:
    path: Path
    size_bytes: int
    sha256: str

    def cleanup(self) -> None:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(self.path)


def _to_summary(artifact: JobArtifact) -> ArtifactSummary:
    return ArtifactSummary(
        artifact_id=artifact.id,
        job_id=artifact.job_id,
        attempt_id=artifact.attempt_id,
        role=artifact.role,
        logical_path=artifact.logical_path,
        content_type=artifact.content_type,
        size_bytes=artifact.size_bytes,
        sha256=artifact.sha256,
        created_at=artifact.created_at,
    )


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _stage_stream(*, file_stream: BinaryIO, max_size_bytes: int) -> _StagedUpload:
    temp_file = tempfile.NamedTemporaryFile(prefix="artifact-stage-", delete=False)
    temp_path = Path(temp_file.name)
    digest = hashlib.sha256()
    total_size = 0
    try:
        with temp_file:
            while True:
                chunk = file_stream.read(64 * 1024)
                if not chunk:
                    break
                total_size += len(chunk)
                if total_size > max_size_bytes:
                    raise PayloadTooLargeError("artifact exceeds configured size limit")
                digest.update(chunk)
                temp_file.write(chunk)
        return _StagedUpload(path=temp_path, size_bytes=total_size, sha256=digest.hexdigest())
    except Exception:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temp_path)
        raise
