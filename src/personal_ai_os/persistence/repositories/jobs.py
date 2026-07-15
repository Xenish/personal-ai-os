from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from personal_ai_os.application.errors import ConflictError
from personal_ai_os.domain.jobs.types import JobAttemptState, JobState
from personal_ai_os.domain.workers.state_machine import ensure_valid_worker_state_transition
from personal_ai_os.domain.workers.types import WorkerState
from personal_ai_os.persistence.models.jobs import Job, JobAttempt
from personal_ai_os.persistence.models.workers import Worker

ACTIVE_ATTEMPT_STATES = (JobAttemptState.ASSIGNED, JobAttemptState.RUNNING)
PROTECTED_WORKER_EXECUTION_STATES = {
    WorkerState.PENDING_APPROVAL,
    WorkerState.DRAINING,
    WorkerState.DEGRADED,
    WorkerState.OFFLINE,
    WorkerState.DISABLED,
    WorkerState.REVOKED,
}
HEARTBEAT_LIVENESS_CANDIDATE_STATES = {
    WorkerState.ONLINE,
    WorkerState.BUSY,
    WorkerState.DRAINING,
    WorkerState.DEGRADED,
}


@dataclass(frozen=True)
class ClaimedJobRecord:
    job: Job
    attempt: JobAttempt
    lease_token: str


@dataclass(frozen=True)
class AttemptMutationRecord:
    id: uuid.UUID
    job_id: uuid.UUID
    worker_id: uuid.UUID | None
    attempt_number: int
    state: JobAttemptState
    lease_expires_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    error_code: str | None
    error_message: str | None
    created_at: datetime


@dataclass(frozen=True)
class AttemptAccessSnapshot:
    id: uuid.UUID
    worker_id: uuid.UUID | None
    state: JobAttemptState
    lease_token_hash: str | None
    lease_expires_at: datetime | None
    lease_is_unexpired: bool


class JobRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def try_acquire_advisory_lock(self, lock_key: int) -> bool:
        stmt = text("SELECT pg_try_advisory_lock(CAST(:lock_key AS bigint))")
        result = await self._session.execute(stmt, {"lock_key": lock_key})
        return bool(result.scalar_one())

    async def release_advisory_lock(self, lock_key: int) -> bool:
        stmt = text("SELECT pg_advisory_unlock(CAST(:lock_key AS bigint))")
        result = await self._session.execute(stmt, {"lock_key": lock_key})
        return bool(result.scalar_one())

    async def create_job(
        self,
        *,
        job_type: str,
        state: JobState,
        priority: int,
        payload: dict[str, object],
        execution_profile: str | None,
        required_capabilities: list[str],
        required_trust_level: object,
        max_attempts: int,
        available_at: datetime,
    ) -> Job:
        job = Job(
            job_type=job_type,
            state=state,
            priority=priority,
            payload=payload,
            execution_profile=execution_profile,
            required_capabilities=required_capabilities,
            required_trust_level=required_trust_level,
            max_attempts=max_attempts,
            available_at=available_at,
        )
        self._session.add(job)
        await self._session.flush()
        return job

    async def get_job(self, job_id: uuid.UUID) -> Job | None:
        return await self._session.get(Job, job_id)

    async def get_attempt(self, attempt_id: uuid.UUID) -> JobAttempt | None:
        return await self._session.get(JobAttempt, attempt_id)

    async def get_job_for_update(self, job_id: uuid.UUID) -> Job | None:
        stmt = select(Job).where(Job.id == job_id).with_for_update()
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def cancel_job_if_cancellable(self, job_id: uuid.UUID) -> Job | None:
        job = await self.get_job_for_update(job_id)
        if job is None:
            return None
        if job.state in {JobState.CREATED, JobState.QUEUED}:
            job.state = JobState.CANCELLED
            job.completed_at = datetime.now(UTC)
        return job

    async def count_active_attempts_for_worker(self, worker_id: uuid.UUID) -> int:
        stmt = select(func.count(JobAttempt.id)).where(
            JobAttempt.worker_id == worker_id,
            JobAttempt.state.in_(ACTIVE_ATTEMPT_STATES),
        )
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def claim_next_job(
        self,
        *,
        worker: Worker,
        lease_token: str,
        lease_seconds: int,
    ) -> ClaimedJobRecord | None:
        locked_worker = await self.lock_worker(worker.id)
        _ensure_worker_can_claim(locked_worker)

        active_attempt_count = await self.count_active_attempts_for_worker(locked_worker.id)
        if active_attempt_count >= locked_worker.max_concurrent_jobs:
            raise ConflictError("worker is already at max concurrent jobs")

        job_id = await self._select_claimable_job_id(locked_worker)
        if job_id is None:
            return None

        job = await self.get_job_for_update(job_id)
        if job is None:
            return None
        if job.state is not JobState.QUEUED:
            return None

        attempt_number = await self._next_attempt_number(job.id)
        now = datetime.now(UTC)
        attempt = JobAttempt(
            job_id=job.id,
            worker_id=locked_worker.id,
            attempt_number=attempt_number,
            state=JobAttemptState.ASSIGNED,
            lease_token_hash=_hash_token(lease_token),
            lease_expires_at=now + timedelta(seconds=lease_seconds),
            started_at=now,
        )
        self._session.add(attempt)

        job.state = JobState.RUNNING
        if job.started_at is None:
            job.started_at = now

        await self._session.flush()
        return ClaimedJobRecord(job=job, attempt=attempt, lease_token=lease_token)

    async def lock_worker(self, worker_id: uuid.UUID) -> Worker:
        stmt = select(Worker).where(Worker.id == worker_id).with_for_update()
        result = await self._session.execute(stmt)
        worker = result.scalar_one_or_none()
        if worker is None:
            raise ConflictError("worker not found")
        return worker

    async def lock_next_expired_attempt_id(self) -> uuid.UUID | None:
        stmt = text(
            """
            SELECT id
            FROM job_attempts
            WHERE state IN ('assigned', 'running')
              AND lease_expires_at IS NOT NULL
              AND lease_expires_at <= clock_timestamp()
            ORDER BY lease_expires_at ASC, created_at ASC
            FOR UPDATE SKIP LOCKED
            LIMIT 1
            """
        )
        result = await self._session.execute(stmt)
        value = result.scalar_one_or_none()
        return value if isinstance(value, uuid.UUID) else None

    async def lock_next_stale_worker_id(self) -> uuid.UUID | None:
        stmt = text(
            """
            SELECT workers.id
            FROM workers
            WHERE workers.state IN ('online', 'busy')
              AND (
                (
                    workers.state = 'online'
                    AND (
                        SELECT COUNT(*)
                        FROM job_attempts
                        WHERE job_attempts.worker_id = workers.id
                          AND job_attempts.state IN ('assigned', 'running')
                    ) >= workers.max_concurrent_jobs
                )
                OR
                (
                    workers.state = 'busy'
                    AND (
                        SELECT COUNT(*)
                        FROM job_attempts
                        WHERE job_attempts.worker_id = workers.id
                          AND job_attempts.state IN ('assigned', 'running')
                    ) < workers.max_concurrent_jobs
                )
              )
            ORDER BY workers.created_at ASC
            FOR UPDATE SKIP LOCKED
            LIMIT 1
            """
        )
        result = await self._session.execute(stmt)
        value = result.scalar_one_or_none()
        return value if isinstance(value, uuid.UUID) else None

    async def lock_next_worker_with_stale_heartbeat(
        self,
        *,
        degraded_after_seconds: int,
        offline_after_seconds: int,
    ) -> uuid.UUID | None:
        stmt = text(
            """
            SELECT workers.id
            FROM workers
            WHERE workers.state IN ('online', 'busy', 'draining', 'degraded')
              AND workers.last_heartbeat_at IS NOT NULL
              AND (
                (
                    workers.state IN ('online', 'busy', 'draining', 'degraded')
                    AND workers.last_heartbeat_at
                        <= clock_timestamp()
                            - make_interval(secs => CAST(:offline_after_seconds AS integer))
                )
                OR
                (
                    workers.state IN ('online', 'busy', 'draining')
                    AND workers.last_heartbeat_at
                        <= clock_timestamp()
                            - make_interval(secs => CAST(:degraded_after_seconds AS integer))
                )
              )
            ORDER BY workers.last_heartbeat_at ASC, workers.created_at ASC
            FOR UPDATE SKIP LOCKED
            LIMIT 1
            """
        )
        result = await self._session.execute(
            stmt,
            {
                "degraded_after_seconds": degraded_after_seconds,
                "offline_after_seconds": offline_after_seconds,
            },
        )
        value = result.scalar_one_or_none()
        return value if isinstance(value, uuid.UUID) else None

    async def renew_attempt_lease(
        self,
        *,
        attempt_id: uuid.UUID,
        worker_id: uuid.UUID,
        lease_token_hash: str,
        lease_seconds: int,
    ) -> AttemptMutationRecord | None:
        stmt = text(
            """
            UPDATE job_attempts
            SET state = CASE
                    WHEN state = 'assigned' THEN 'running'::job_attempt_state
                    ELSE state
                END,
                lease_expires_at = clock_timestamp()
                    + make_interval(secs => CAST(:lease_seconds AS integer))
            WHERE id = :attempt_id
              AND worker_id = :worker_id
              AND lease_token_hash = :lease_token_hash
              AND state IN ('assigned', 'running')
              AND lease_expires_at > clock_timestamp()
            RETURNING
                id,
                job_id,
                worker_id,
                attempt_number,
                state::text AS state,
                lease_expires_at,
                started_at,
                finished_at,
                error_code,
                error_message,
                created_at
            """
        )
        result = await self._session.execute(
            stmt,
            {
                "attempt_id": attempt_id,
                "worker_id": worker_id,
                "lease_token_hash": lease_token_hash,
                "lease_seconds": lease_seconds,
            },
        )
        row = result.mappings().one_or_none()
        return None if row is None else _to_attempt_mutation_record(cast(Mapping[str, Any], row))

    async def transition_attempt_to_terminal(
        self,
        *,
        attempt_id: uuid.UUID,
        worker_id: uuid.UUID,
        lease_token_hash: str,
        terminal_state: JobAttemptState,
        error_code: str | None,
        error_message: str | None,
    ) -> AttemptMutationRecord | None:
        stmt = text(
            """
            UPDATE job_attempts
            SET state = CAST(:terminal_state AS job_attempt_state),
                finished_at = clock_timestamp(),
                error_code = :error_code,
                error_message = :error_message
            WHERE id = :attempt_id
              AND worker_id = :worker_id
              AND lease_token_hash = :lease_token_hash
              AND state IN ('assigned', 'running')
              AND lease_expires_at > clock_timestamp()
            RETURNING
                id,
                job_id,
                worker_id,
                attempt_number,
                state::text AS state,
                lease_expires_at,
                started_at,
                finished_at,
                error_code,
                error_message,
                created_at
            """
        )
        result = await self._session.execute(
            stmt,
            {
                "attempt_id": attempt_id,
                "worker_id": worker_id,
                "lease_token_hash": lease_token_hash,
                "terminal_state": terminal_state.value,
                "error_code": error_code,
                "error_message": error_message,
            },
        )
        row = result.mappings().one_or_none()
        return None if row is None else _to_attempt_mutation_record(cast(Mapping[str, Any], row))

    async def expire_attempt_if_lease_elapsed(
        self,
        *,
        attempt_id: uuid.UUID,
        error_code: str,
        error_message: str,
    ) -> AttemptMutationRecord | None:
        stmt = text(
            """
            UPDATE job_attempts
            SET state = 'expired'::job_attempt_state,
                finished_at = clock_timestamp(),
                error_code = :error_code,
                error_message = :error_message
            WHERE id = :attempt_id
              AND state IN ('assigned', 'running')
              AND lease_expires_at <= clock_timestamp()
            RETURNING
                id,
                job_id,
                worker_id,
                attempt_number,
                state::text AS state,
                lease_expires_at,
                started_at,
                finished_at,
                error_code,
                error_message,
                created_at
            """
        )
        result = await self._session.execute(
            stmt,
            {
                "attempt_id": attempt_id,
                "error_code": error_code,
                "error_message": error_message,
            },
        )
        row = result.mappings().one_or_none()
        return None if row is None else _to_attempt_mutation_record(cast(Mapping[str, Any], row))

    async def get_attempt_access_snapshot(
        self,
        attempt_id: uuid.UUID,
    ) -> AttemptAccessSnapshot | None:
        stmt = text(
            """
            SELECT
                id,
                worker_id,
                state::text AS state,
                lease_token_hash,
                lease_expires_at,
                COALESCE(lease_expires_at > clock_timestamp(), FALSE) AS lease_is_unexpired
            FROM job_attempts
            WHERE id = :attempt_id
            """
        )
        result = await self._session.execute(stmt, {"attempt_id": attempt_id})
        row = result.mappings().one_or_none()
        if row is None:
            return None
        return AttemptAccessSnapshot(
            id=row["id"],
            worker_id=row["worker_id"],
            state=JobAttemptState(row["state"]),
            lease_token_hash=row["lease_token_hash"],
            lease_expires_at=row["lease_expires_at"],
            lease_is_unexpired=bool(row["lease_is_unexpired"]),
        )

    async def reconcile_worker_execution_state(self, worker_id: uuid.UUID) -> Worker:
        worker = await self.lock_worker(worker_id)
        active_attempt_count = await self.count_active_attempts_for_worker(worker.id)
        if worker.state in PROTECTED_WORKER_EXECUTION_STATES:
            return worker

        desired_state = (
            WorkerState.BUSY
            if active_attempt_count >= worker.max_concurrent_jobs
            else WorkerState.ONLINE
        )
        if worker.state != desired_state:
            ensure_valid_worker_state_transition(worker.state, desired_state)
            worker.state = desired_state
        await self._session.flush()
        return worker

    async def reconcile_worker_heartbeat_liveness(
        self,
        worker_id: uuid.UUID,
        *,
        degraded_after_seconds: int,
        offline_after_seconds: int,
    ) -> Worker:
        worker = await self.lock_worker(worker_id)
        if worker.state not in HEARTBEAT_LIVENESS_CANDIDATE_STATES:
            return worker
        if worker.last_heartbeat_at is None:
            return worker

        now = datetime.now(UTC)
        offline_cutoff = now - timedelta(seconds=offline_after_seconds)
        degraded_cutoff = now - timedelta(seconds=degraded_after_seconds)

        if worker.last_heartbeat_at <= offline_cutoff:
            if worker.state is not WorkerState.OFFLINE:
                ensure_valid_worker_state_transition(worker.state, WorkerState.OFFLINE)
                worker.state = WorkerState.OFFLINE
        elif (
            worker.state in {WorkerState.ONLINE, WorkerState.BUSY, WorkerState.DRAINING}
            and worker.last_heartbeat_at <= degraded_cutoff
        ):
            ensure_valid_worker_state_transition(worker.state, WorkerState.DEGRADED)
            worker.state = WorkerState.DEGRADED

        await self._session.flush()
        return worker

    async def _select_claimable_job_id(self, worker: Worker) -> uuid.UUID | None:
        effective_capabilities = sorted(
            set(worker.capabilities) & set(worker.approved_capabilities)
        )
        stmt = text(
            """
            SELECT id
            FROM jobs
            WHERE state = 'queued'
              AND available_at <= NOW()
              AND job_type = ANY(CAST(:allowed_job_types AS text[]))
              AND required_trust_level <= CAST(:worker_trust_level AS trust_level)
              AND required_capabilities <@ CAST(:worker_capabilities AS jsonb)
            ORDER BY priority DESC, created_at ASC
            FOR UPDATE SKIP LOCKED
            LIMIT 1
            """
        )
        result = await self._session.execute(
            stmt,
            {
                "allowed_job_types": worker.allowed_job_types,
                "worker_trust_level": worker.trust_level.value,
                "worker_capabilities": json.dumps(effective_capabilities),
            },
        )
        value = result.scalar_one_or_none()
        return value if isinstance(value, uuid.UUID) else None

    async def _next_attempt_number(self, job_id: uuid.UUID) -> int:
        stmt = select(func.coalesce(func.max(JobAttempt.attempt_number), 0) + 1).where(
            JobAttempt.job_id == job_id
        )
        result = await self._session.execute(stmt)
        return int(result.scalar_one())


def _ensure_worker_can_claim(worker: Worker) -> None:
    if worker.state not in {WorkerState.ONLINE, WorkerState.BUSY}:
        raise ConflictError("worker cannot claim jobs in current state")


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _to_attempt_mutation_record(row: Mapping[str, Any]) -> AttemptMutationRecord:
    return AttemptMutationRecord(
        id=cast(uuid.UUID, row["id"]),
        job_id=cast(uuid.UUID, row["job_id"]),
        worker_id=cast(uuid.UUID | None, row["worker_id"]),
        attempt_number=int(cast(int, row["attempt_number"])),
        state=JobAttemptState(str(row["state"])),
        lease_expires_at=cast(datetime | None, row["lease_expires_at"]),
        started_at=cast(datetime | None, row["started_at"]),
        finished_at=cast(datetime | None, row["finished_at"]),
        error_code=cast(str | None, row["error_code"]),
        error_message=cast(str | None, row["error_message"]),
        created_at=cast(datetime, row["created_at"]),
    )
