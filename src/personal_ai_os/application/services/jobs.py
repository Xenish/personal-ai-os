from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from personal_ai_os.application.errors import AuthorizationError, ConflictError, NotFoundError
from personal_ai_os.domain.jobs.state_machine import (
    ensure_valid_job_attempt_state_transition,
    ensure_valid_job_state_transition,
)
from personal_ai_os.domain.jobs.types import JobAttemptState, JobState
from personal_ai_os.domain.workers.types import TrustLevel, WorkerState
from personal_ai_os.persistence.models.audit import AuditEvent
from personal_ai_os.persistence.models.jobs import Job, JobAttempt
from personal_ai_os.persistence.models.workers import Worker
from personal_ai_os.persistence.repositories.jobs import JobRepository
from personal_ai_os.settings import Settings


@dataclass(frozen=True)
class CreatedJob:
    job_id: uuid.UUID
    state: JobState
    priority: int
    available_at: datetime
    created_at: datetime


@dataclass(frozen=True)
class ClaimedJob:
    job_id: uuid.UUID
    attempt_id: uuid.UUID
    job_type: str
    payload: dict[str, Any]
    lease_token: str
    lease_expires_at: datetime
    attempt_number: int


@dataclass(frozen=True)
class AttemptHeartbeatResult:
    attempt_id: uuid.UUID
    state: JobAttemptState
    lease_expires_at: datetime


@dataclass(frozen=True)
class AttemptTerminalResult:
    job_id: uuid.UUID
    attempt_id: uuid.UUID
    job_state: JobState
    attempt_state: JobAttemptState


class JobLeasingService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._repository = JobRepository(session)

    async def create_job(
        self,
        *,
        job_type: str,
        priority: int,
        payload: dict[str, Any],
        required_capabilities: list[str],
        required_trust_level: TrustLevel,
        max_attempts: int,
        available_at: datetime | None,
    ) -> CreatedJob:
        effective_available_at = available_at or datetime.now(UTC)
        job = await self._repository.create_job(
            job_type=job_type,
            priority=priority,
            payload=payload,
            required_capabilities=required_capabilities,
            required_trust_level=required_trust_level,
            max_attempts=max_attempts,
            available_at=effective_available_at,
        )
        self._session.add(
            AuditEvent(
                event_type="job.created",
                actor_type="admin",
                actor_id="admin",
                resource_type="job",
                resource_id=str(job.id),
                payload={"state": job.state.value, "job_type": job.job_type},
            )
        )
        await self._session.commit()
        await self._session.refresh(job)
        return CreatedJob(
            job_id=job.id,
            state=job.state,
            priority=job.priority,
            available_at=job.available_at,
            created_at=job.created_at,
        )

    async def claim_job(self, *, worker: Worker) -> ClaimedJob | None:
        lease_token = secrets.token_urlsafe(32)
        claimed = await self._repository.claim_next_job(
            worker=worker,
            lease_token=lease_token,
            lease_seconds=self._settings.job_lease_seconds,
        )
        if claimed is None:
            return None
        self._session.add(
            AuditEvent(
                event_type="job.claimed",
                actor_type="worker",
                actor_id=str(worker.id),
                resource_type="job",
                resource_id=str(claimed.job.id),
                payload={"attempt_id": str(claimed.attempt.id)},
            )
        )
        await self._session.commit()
        await self._session.refresh(claimed.job)
        await self._session.refresh(claimed.attempt)
        return ClaimedJob(
            job_id=claimed.job.id,
            attempt_id=claimed.attempt.id,
            job_type=claimed.job.job_type,
            payload=dict(claimed.job.payload),
            lease_token=lease_token,
            lease_expires_at=_require_datetime(claimed.attempt.lease_expires_at),
            attempt_number=claimed.attempt.attempt_number,
        )

    async def heartbeat_attempt(
        self,
        *,
        attempt_id: uuid.UUID,
        worker: Worker,
        lease_token: str,
        lease_extension_seconds: int | None,
        payload: dict[str, Any],
    ) -> AttemptHeartbeatResult:
        attempt = await self._get_authorized_active_attempt(
            attempt_id=attempt_id,
            worker=worker,
            lease_token=lease_token,
        )
        if attempt.state is JobAttemptState.ASSIGNED:
            ensure_valid_job_attempt_state_transition(attempt.state, JobAttemptState.RUNNING)
            attempt.state = JobAttemptState.RUNNING
        lease_seconds = lease_extension_seconds or self._settings.job_lease_seconds
        attempt.lease_expires_at = datetime.now(UTC) + timedelta(seconds=lease_seconds)
        self._session.add(
            AuditEvent(
                event_type="job_attempt.heartbeat_received",
                actor_type="worker",
                actor_id=str(worker.id),
                resource_type="job_attempt",
                resource_id=str(attempt.id),
                payload={"state": attempt.state.value, "payload_keys": sorted(payload.keys())},
            )
        )
        await self._session.commit()
        return AttemptHeartbeatResult(
            attempt_id=attempt.id,
            state=attempt.state,
            lease_expires_at=_require_datetime(attempt.lease_expires_at),
        )

    async def complete_attempt(
        self,
        *,
        attempt_id: uuid.UUID,
        worker: Worker,
        lease_token: str,
        result: dict[str, Any],
    ) -> AttemptTerminalResult:
        attempt = await self._get_authorized_active_attempt(
            attempt_id=attempt_id,
            worker=worker,
            lease_token=lease_token,
        )
        job = await self._require_job(attempt.job_id)
        now = datetime.now(UTC)
        ensure_valid_job_attempt_state_transition(attempt.state, JobAttemptState.COMPLETED)
        ensure_valid_job_state_transition(job.state, JobState.COMPLETED)
        attempt.state = JobAttemptState.COMPLETED
        attempt.finished_at = now
        job.state = JobState.COMPLETED
        job.result = result
        job.completed_at = now
        await self._update_worker_state_after_terminal_attempt(worker)
        self._session.add(
            AuditEvent(
                event_type="job.completed",
                actor_type="worker",
                actor_id=str(worker.id),
                resource_type="job",
                resource_id=str(job.id),
                payload={"attempt_id": str(attempt.id)},
            )
        )
        await self._session.commit()
        return AttemptTerminalResult(
            job_id=job.id,
            attempt_id=attempt.id,
            job_state=job.state,
            attempt_state=attempt.state,
        )

    async def fail_attempt(
        self,
        *,
        attempt_id: uuid.UUID,
        worker: Worker,
        lease_token: str,
        error_code: str,
        error_message: str,
        retryable: bool,
    ) -> AttemptTerminalResult:
        attempt = await self._get_authorized_active_attempt(
            attempt_id=attempt_id,
            worker=worker,
            lease_token=lease_token,
        )
        job = await self._require_job(attempt.job_id)
        now = datetime.now(UTC)
        ensure_valid_job_attempt_state_transition(attempt.state, JobAttemptState.FAILED)
        attempt.state = JobAttemptState.FAILED
        attempt.finished_at = now
        attempt.error_code = error_code
        attempt.error_message = error_message

        if retryable and attempt.attempt_number < job.max_attempts:
            ensure_valid_job_state_transition(job.state, JobState.RETRYING)
            job.state = JobState.RETRYING
            ensure_valid_job_state_transition(job.state, JobState.QUEUED)
            job.state = JobState.QUEUED
            job.available_at = now
        else:
            ensure_valid_job_state_transition(job.state, JobState.FAILED)
            job.state = JobState.FAILED
            job.completed_at = now

        await self._update_worker_state_after_terminal_attempt(worker)
        self._session.add(
            AuditEvent(
                event_type="job.failed",
                actor_type="worker",
                actor_id=str(worker.id),
                resource_type="job",
                resource_id=str(job.id),
                payload={
                    "attempt_id": str(attempt.id),
                    "retryable": retryable,
                    "error_code": error_code,
                },
            )
        )
        await self._session.commit()
        return AttemptTerminalResult(
            job_id=job.id,
            attempt_id=attempt.id,
            job_state=job.state,
            attempt_state=attempt.state,
        )

    async def _get_authorized_active_attempt(
        self,
        *,
        attempt_id: uuid.UUID,
        worker: Worker,
        lease_token: str,
    ) -> JobAttempt:
        attempt = await self._repository.get_attempt(attempt_id)
        if attempt is None:
            raise NotFoundError("job attempt not found")
        active_attempt = await self._repository.get_active_attempt_for_worker(
            attempt_id=attempt_id,
            worker_id=worker.id,
            lease_token_hash=_hash_token(lease_token),
        )
        if active_attempt is None:
            raise AuthorizationError("invalid lease token or worker ownership")
        return active_attempt

    async def _require_job(self, job_id: uuid.UUID) -> Job:
        job = await self._repository.get_job(job_id)
        if job is None:
            raise NotFoundError("job not found")
        return job

    async def _update_worker_state_after_terminal_attempt(self, worker: Worker) -> None:
        active_attempts = await self._repository.count_active_attempts_for_worker(worker.id)
        if active_attempts > 0:
            worker.state = WorkerState.BUSY
            return
        if worker.state is WorkerState.DRAINING:
            return
        worker.state = WorkerState.ONLINE


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _require_datetime(value: datetime | None) -> datetime:
    if value is None:
        raise ConflictError("expected datetime value")
    return value
