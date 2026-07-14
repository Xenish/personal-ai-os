from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import Select, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from personal_ai_os.application.errors import ConflictError
from personal_ai_os.domain.jobs.types import JobAttemptState, JobState
from personal_ai_os.domain.workers.types import WorkerState
from personal_ai_os.persistence.models.jobs import Job, JobAttempt
from personal_ai_os.persistence.models.workers import Worker


@dataclass(frozen=True)
class ClaimedJobRecord:
    job: Job
    attempt: JobAttempt
    lease_token: str


class JobRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_job(
        self,
        *,
        job_type: str,
        priority: int,
        payload: dict[str, object],
        required_capabilities: list[str],
        required_trust_level: object,
        max_attempts: int,
        available_at: datetime,
    ) -> Job:
        job = Job(
            job_type=job_type,
            state=JobState.QUEUED,
            priority=priority,
            payload=payload,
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

    async def count_active_attempts_for_worker(self, worker_id: uuid.UUID) -> int:
        stmt = select(func.count(JobAttempt.id)).where(
            JobAttempt.worker_id == worker_id,
            JobAttempt.state.in_([JobAttemptState.ASSIGNED, JobAttemptState.RUNNING]),
        )
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def get_active_attempt_for_worker(
        self,
        *,
        attempt_id: uuid.UUID,
        worker_id: uuid.UUID,
        lease_token_hash: str,
    ) -> JobAttempt | None:
        stmt: Select[tuple[JobAttempt]] = (
            select(JobAttempt)
            .where(JobAttempt.id == attempt_id)
            .where(JobAttempt.worker_id == worker_id)
            .where(JobAttempt.lease_token_hash == lease_token_hash)
            .where(JobAttempt.state.in_([JobAttemptState.ASSIGNED, JobAttemptState.RUNNING]))
            .where(JobAttempt.lease_expires_at.is_not(None))
            .where(JobAttempt.lease_expires_at > datetime.now(UTC))
            .with_for_update()
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def claim_next_job(
        self,
        *,
        worker: Worker,
        lease_token: str,
        lease_seconds: int,
    ) -> ClaimedJobRecord | None:
        locked_worker = await self._lock_worker(worker.id)
        _ensure_worker_can_claim(locked_worker)

        active_attempt_count = await self.count_active_attempts_for_worker(locked_worker.id)
        if active_attempt_count >= locked_worker.max_concurrent_jobs:
            raise ConflictError("worker is already at max concurrent jobs")

        job_id = await self._select_claimable_job_id(locked_worker)
        if job_id is None:
            return None

        job = await self._lock_job(job_id)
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

        locked_worker.state = WorkerState.BUSY
        await self._session.flush()
        return ClaimedJobRecord(job=job, attempt=attempt, lease_token=lease_token)

    async def _lock_worker(self, worker_id: uuid.UUID) -> Worker:
        stmt = select(Worker).where(Worker.id == worker_id).with_for_update()
        result = await self._session.execute(stmt)
        worker = result.scalar_one_or_none()
        if worker is None:
            raise ConflictError("worker not found")
        return worker

    async def _select_claimable_job_id(self, worker: Worker) -> uuid.UUID | None:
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
                "worker_capabilities": json.dumps(worker.capabilities),
            },
        )
        value = result.scalar_one_or_none()
        return value if isinstance(value, uuid.UUID) else None

    async def _lock_job(self, job_id: uuid.UUID) -> Job:
        stmt = select(Job).where(Job.id == job_id).with_for_update()
        result = await self._session.execute(stmt)
        job = result.scalar_one()
        return job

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
    import hashlib

    return hashlib.sha256(token.encode("utf-8")).hexdigest()
