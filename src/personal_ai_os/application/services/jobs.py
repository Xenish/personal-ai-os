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
    ensure_valid_job_state_transition,
)
from personal_ai_os.domain.jobs.types import JobAttemptState, JobState
from personal_ai_os.domain.workers.types import TrustLevel, WorkerState
from personal_ai_os.persistence.models.audit import AuditEvent
from personal_ai_os.persistence.models.jobs import Job
from personal_ai_os.persistence.models.workers import Worker
from personal_ai_os.persistence.repositories.jobs import (
    ACTIVE_ATTEMPT_STATES,
    AttemptMutationRecord,
    JobRepository,
)
from personal_ai_os.settings import Settings

LEASE_EXPIRED_ERROR_CODE = "LEASE_EXPIRED"
LEASE_EXPIRED_MAX_ATTEMPTS_ERROR_CODE = "LEASE_EXPIRED_MAX_ATTEMPTS_REACHED"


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
class AttemptLeaseRenewalResult:
    attempt_id: uuid.UUID
    state: JobAttemptState
    lease_expires_at: datetime


@dataclass(frozen=True)
class AttemptTerminalResult:
    job_id: uuid.UUID
    attempt_id: uuid.UUID
    job_state: JobState
    attempt_state: JobAttemptState


@dataclass(frozen=True)
class ExpiredAttemptRecoveryResult:
    recovered_attempt_count: int
    requeued_job_count: int
    failed_job_count: int


@dataclass(frozen=True)
class WorkerExecutionStateReconciliationResult:
    reconciled_worker_count: int


@dataclass(frozen=True)
class WorkerLivenessReconciliationResult:
    reconciled_worker_count: int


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
            await self._session.rollback()
            return None

        locked_worker = await self._reconcile_worker_execution_state(worker.id)
        self._ensure_worker_can_operate_on_attempts(locked_worker)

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

    async def renew_attempt_lease(
        self,
        *,
        attempt_id: uuid.UUID,
        worker: Worker,
        lease_token: str,
        lease_extension_seconds: int | None,
        payload: dict[str, Any],
    ) -> AttemptLeaseRenewalResult:
        lease_seconds = lease_extension_seconds or self._settings.job_lease_seconds
        attempt = await self._repository.renew_attempt_lease(
            attempt_id=attempt_id,
            worker_id=worker.id,
            lease_token_hash=_hash_token(lease_token),
            lease_seconds=lease_seconds,
        )
        if attempt is None:
            await self._raise_for_failed_attempt_transition(
                attempt_id=attempt_id,
                worker_id=worker.id,
                lease_token=lease_token,
            )
            raise AssertionError("unreachable after failed attempt transition raise")

        locked_worker = await self._reconcile_worker_execution_state(worker.id)
        self._ensure_worker_can_operate_on_attempts(locked_worker)

        self._session.add(
            AuditEvent(
                event_type="job_attempt.lease_renewed",
                actor_type="worker",
                actor_id=str(locked_worker.id),
                resource_type="job_attempt",
                resource_id=str(attempt.id),
                payload={"state": attempt.state.value, "payload_keys": sorted(payload.keys())},
            )
        )
        await self._session.commit()
        return AttemptLeaseRenewalResult(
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
        attempt = await self._repository.transition_attempt_to_terminal(
            attempt_id=attempt_id,
            worker_id=worker.id,
            lease_token_hash=_hash_token(lease_token),
            terminal_state=JobAttemptState.COMPLETED,
            error_code=None,
            error_message=None,
        )
        if attempt is None:
            await self._raise_for_failed_attempt_transition(
                attempt_id=attempt_id,
                worker_id=worker.id,
                lease_token=lease_token,
            )
            raise AssertionError("unreachable after failed attempt transition raise")

        locked_worker = await self._reconcile_worker_execution_state(worker.id)
        self._ensure_worker_can_operate_on_attempts(locked_worker)
        job = await self._lock_and_transition_job_to_completed(attempt=attempt, result=result)

        self._session.add(
            AuditEvent(
                event_type="job.completed",
                actor_type="worker",
                actor_id=str(locked_worker.id),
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
        attempt = await self._repository.transition_attempt_to_terminal(
            attempt_id=attempt_id,
            worker_id=worker.id,
            lease_token_hash=_hash_token(lease_token),
            terminal_state=JobAttemptState.FAILED,
            error_code=error_code,
            error_message=error_message,
        )
        if attempt is None:
            await self._raise_for_failed_attempt_transition(
                attempt_id=attempt_id,
                worker_id=worker.id,
                lease_token=lease_token,
            )
            raise AssertionError("unreachable after failed attempt transition raise")

        locked_worker = await self._reconcile_worker_execution_state(worker.id)
        self._ensure_worker_can_operate_on_attempts(locked_worker)
        job = await self._lock_and_transition_failed_job(
            attempt=attempt,
            retryable=retryable,
        )

        self._session.add(
            AuditEvent(
                event_type="job.failed",
                actor_type="worker",
                actor_id=str(locked_worker.id),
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

    async def try_acquire_maintenance_advisory_lock(self, lock_key: int) -> bool:
        return await self._repository.try_acquire_advisory_lock(lock_key)

    async def release_maintenance_advisory_lock(self, lock_key: int) -> bool:
        return await self._repository.release_advisory_lock(lock_key)

    async def recover_expired_attempts(
        self,
        *,
        limit: int | None = None,
    ) -> ExpiredAttemptRecoveryResult:
        recovered_attempt_count = 0
        requeued_job_count = 0
        failed_job_count = 0

        while limit is None or recovered_attempt_count < limit:
            attempt_id = await self._repository.lock_next_expired_attempt_id()
            if attempt_id is None:
                await self._session.rollback()
                break

            attempt = await self._repository.expire_attempt_if_lease_elapsed(
                attempt_id=attempt_id,
                error_code=LEASE_EXPIRED_ERROR_CODE,
                error_message="job attempt lease expired before completion",
            )
            if attempt is None:
                await self._session.rollback()
                continue

            if attempt.worker_id is not None:
                await self._reconcile_worker_execution_state(attempt.worker_id)
            job, event_type = await self._lock_and_transition_recovered_job(attempt=attempt)

            self._session.add(
                AuditEvent(
                    event_type=event_type,
                    actor_type="system",
                    actor_id="job_reaper",
                    resource_type="job",
                    resource_id=str(job.id),
                    payload={
                        "attempt_id": str(attempt.id),
                        "attempt_number": attempt.attempt_number,
                        "job_state": job.state.value,
                        "attempt_state": attempt.state.value,
                        "error_code": attempt.error_code,
                    },
                )
            )
            await self._session.commit()
            recovered_attempt_count += 1
            if job.state is JobState.QUEUED:
                requeued_job_count += 1
            else:
                failed_job_count += 1

        return ExpiredAttemptRecoveryResult(
            recovered_attempt_count=recovered_attempt_count,
            requeued_job_count=requeued_job_count,
            failed_job_count=failed_job_count,
        )

    async def reconcile_stale_worker_execution_states(
        self,
        *,
        limit: int,
    ) -> WorkerExecutionStateReconciliationResult:
        reconciled_worker_count = 0

        while reconciled_worker_count < limit:
            worker_id = await self._repository.lock_next_stale_worker_id()
            if worker_id is None:
                await self._session.rollback()
                break

            worker = await self._reconcile_worker_execution_state(worker_id)
            self._session.add(
                AuditEvent(
                    event_type="worker.execution_state_reconciled",
                    actor_type="system",
                    actor_id="maintenance_agent",
                    resource_type="worker",
                    resource_id=str(worker.id),
                    payload={"state": worker.state.value},
                )
            )
            await self._session.commit()
            reconciled_worker_count += 1

        return WorkerExecutionStateReconciliationResult(
            reconciled_worker_count=reconciled_worker_count
        )

    async def reconcile_worker_heartbeat_liveness(
        self,
        *,
        limit: int,
    ) -> WorkerLivenessReconciliationResult:
        reconciled_worker_count = 0

        while reconciled_worker_count < limit:
            worker_id = await self._repository.lock_next_worker_with_stale_heartbeat(
                degraded_after_seconds=self._settings.worker_degraded_after_seconds,
                offline_after_seconds=self._settings.worker_offline_after_seconds,
            )
            if worker_id is None:
                await self._session.rollback()
                break

            worker = await self._repository.reconcile_worker_heartbeat_liveness(
                worker_id,
                degraded_after_seconds=self._settings.worker_degraded_after_seconds,
                offline_after_seconds=self._settings.worker_offline_after_seconds,
            )
            self._session.add(
                AuditEvent(
                    event_type="worker.heartbeat_liveness_reconciled",
                    actor_type="system",
                    actor_id="maintenance_agent",
                    resource_type="worker",
                    resource_id=str(worker.id),
                    payload={"state": worker.state.value},
                )
            )
            await self._session.commit()
            reconciled_worker_count += 1

        return WorkerLivenessReconciliationResult(reconciled_worker_count=reconciled_worker_count)

    async def _raise_for_failed_attempt_transition(
        self,
        *,
        attempt_id: uuid.UUID,
        worker_id: uuid.UUID,
        lease_token: str,
    ) -> None:
        snapshot = await self._repository.get_attempt_access_snapshot(attempt_id)
        if snapshot is None:
            raise NotFoundError("job attempt not found")
        if snapshot.worker_id != worker_id or snapshot.lease_token_hash != _hash_token(lease_token):
            raise AuthorizationError("invalid lease token or worker ownership")
        if snapshot.state not in ACTIVE_ATTEMPT_STATES:
            raise ConflictError("job attempt is already terminal")
        if not snapshot.lease_is_unexpired:
            raise ConflictError("job attempt lease has expired")
        raise ConflictError("job attempt transition conflicted with a concurrent operation")

    async def _lock_and_transition_job_to_completed(
        self,
        *,
        attempt: AttemptMutationRecord,
        result: dict[str, Any],
    ) -> Job:
        job = await self._require_job_for_update(attempt.job_id)
        ensure_valid_job_state_transition(job.state, JobState.COMPLETED)
        job.state = JobState.COMPLETED
        job.result = result
        job.completed_at = _require_datetime(attempt.finished_at)
        return job

    async def _lock_and_transition_failed_job(
        self,
        *,
        attempt: AttemptMutationRecord,
        retryable: bool,
    ) -> Job:
        job = await self._require_job_for_update(attempt.job_id)
        finished_at = _require_datetime(attempt.finished_at)
        if retryable and attempt.attempt_number < job.max_attempts:
            ensure_valid_job_state_transition(job.state, JobState.RETRYING)
            job.state = JobState.RETRYING
            ensure_valid_job_state_transition(job.state, JobState.QUEUED)
            job.state = JobState.QUEUED
            job.available_at = finished_at + timedelta(
                seconds=self._settings.job_retry_delay_seconds
            )
        else:
            ensure_valid_job_state_transition(job.state, JobState.FAILED)
            job.state = JobState.FAILED
            job.completed_at = finished_at
        return job

    async def _lock_and_transition_recovered_job(
        self,
        *,
        attempt: AttemptMutationRecord,
    ) -> tuple[Job, str]:
        job = await self._require_job_for_update(attempt.job_id)
        finished_at = _require_datetime(attempt.finished_at)
        if attempt.attempt_number < job.max_attempts:
            ensure_valid_job_state_transition(job.state, JobState.RETRYING)
            job.state = JobState.RETRYING
            ensure_valid_job_state_transition(job.state, JobState.QUEUED)
            job.state = JobState.QUEUED
            job.available_at = finished_at + timedelta(
                seconds=self._settings.job_retry_delay_seconds
            )
            job.completed_at = None
            return job, "job_attempt.expired_requeued"

        ensure_valid_job_state_transition(job.state, JobState.FAILED)
        job.state = JobState.FAILED
        job.completed_at = finished_at
        job.result = {"error_code": LEASE_EXPIRED_MAX_ATTEMPTS_ERROR_CODE}
        return job, "job_attempt.expired_failed"

    async def _reconcile_worker_execution_state(self, worker_id: uuid.UUID) -> Worker:
        return await self._repository.reconcile_worker_execution_state(worker_id)

    def _ensure_worker_can_operate_on_attempts(self, worker: Worker) -> None:
        if worker.state in {WorkerState.DISABLED, WorkerState.REVOKED}:
            raise ConflictError("worker cannot operate on job attempts in current state")

    async def _require_job_for_update(self, job_id: uuid.UUID) -> Job:
        job = await self._repository.get_job_for_update(job_id)
        if job is None:
            raise NotFoundError("job not found")
        return job


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _require_datetime(value: datetime | None) -> datetime:
    if value is None:
        raise ConflictError("expected datetime value")
    return value
