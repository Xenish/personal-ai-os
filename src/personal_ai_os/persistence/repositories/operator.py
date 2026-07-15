from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Select, and_, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from personal_ai_os.application.pagination import DecodedCursor
from personal_ai_os.domain.jobs.types import JobAttemptState, JobState
from personal_ai_os.domain.workers.types import WorkerPairingState, WorkerState
from personal_ai_os.persistence.models.audit import AuditEvent
from personal_ai_os.persistence.models.jobs import Job, JobArtifact, JobAttempt
from personal_ai_os.persistence.models.workers import Worker, WorkerPairing


@dataclass(frozen=True)
class WorkerListItemRecord:
    worker: Worker
    active_attempt_count: int


@dataclass(frozen=True)
class PairingListItemRecord:
    pairing: WorkerPairing
    worker_display_name: str | None
    approved_capabilities: list[str]
    allowed_job_types: list[str]
    trust_level: Any | None
    max_concurrent_jobs: int | None


@dataclass(frozen=True)
class JobListItemRecord:
    job: Job
    attempt_count: int
    worker_id: uuid.UUID | None
    worker_display_name: str | None
    failure_code: str | None
    failure_message: str | None


@dataclass(frozen=True)
class AttemptListItemRecord:
    attempt: JobAttempt
    worker_display_name: str | None


class OperatorRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def count_workers_by_state(self) -> dict[WorkerState, int]:
        stmt = select(Worker.state, func.count(Worker.id)).group_by(Worker.state)
        result = await self._session.execute(stmt)
        return {state: int(count) for state, count in result.all()}

    async def count_jobs_by_state(self) -> dict[JobState, int]:
        stmt = select(Job.state, func.count(Job.id)).group_by(Job.state)
        result = await self._session.execute(stmt)
        return {state: int(count) for state, count in result.all()}

    async def count_recent_completed_jobs(self, *, now: datetime) -> int:
        stmt = select(func.count(Job.id)).where(
            Job.state == JobState.COMPLETED,
            Job.completed_at.is_not(None),
            Job.completed_at >= now - timedelta(hours=24),
        )
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def count_recent_failed_jobs(self, *, now: datetime) -> int:
        stmt = select(func.count(Job.id)).where(
            Job.state == JobState.FAILED,
            Job.completed_at.is_not(None),
            Job.completed_at >= now - timedelta(hours=24),
        )
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def artifact_aggregate(self) -> tuple[int, int]:
        stmt = select(
            func.count(JobArtifact.id),
            func.coalesce(func.sum(JobArtifact.size_bytes), 0),
        )
        result = await self._session.execute(stmt)
        count, total_size = result.one()
        return int(count), int(total_size)

    async def list_recent_failures(self, *, limit: int, now: datetime) -> list[JobListItemRecord]:
        latest_attempt = (
            select(
                JobAttempt.job_id.label("job_id"),
                JobAttempt.worker_id.label("worker_id"),
                JobAttempt.error_code.label("failure_code"),
                JobAttempt.error_message.label("failure_message"),
            )
            .where(JobAttempt.job_id == Job.id)
            .order_by(JobAttempt.attempt_number.desc(), JobAttempt.created_at.desc())
            .limit(1)
            .lateral()
        )
        stmt = (
            select(
                Job,
                literal(0).label("attempt_count"),
                latest_attempt.c.worker_id,
                Worker.display_name,
                latest_attempt.c.failure_code,
                latest_attempt.c.failure_message,
            )
            .select_from(Job)
            .join(latest_attempt, literal(True), isouter=True)
            .join(Worker, Worker.id == latest_attempt.c.worker_id, isouter=True)
            .where(
                Job.state == JobState.FAILED,
                Job.completed_at.is_not(None),
                Job.completed_at >= now - timedelta(hours=24),
            )
            .order_by(Job.completed_at.desc(), Job.id.desc())
            .limit(limit)
        )
        result = await self._session.execute(stmt)
        return [
            JobListItemRecord(
                job=row[0],
                attempt_count=int(row[1]),
                worker_id=row[2],
                worker_display_name=row[3],
                failure_code=row[4],
                failure_message=row[5],
            )
            for row in result.all()
        ]

    async def list_workers(
        self,
        *,
        cursor: DecodedCursor | None,
        limit: int,
        state: WorkerState | None,
        trust_level: Any | None,
        allowed_job_type: str | None,
        effective_capability: str | None,
        search: str | None,
    ) -> list[WorkerListItemRecord]:
        active_count = (
            select(JobAttempt.worker_id, func.count(JobAttempt.id).label("active_attempt_count"))
            .where(JobAttempt.state.in_((JobAttemptState.ASSIGNED, JobAttemptState.RUNNING)))
            .group_by(JobAttempt.worker_id)
            .subquery()
        )
        stmt: Select[Any] = (
            select(
                Worker,
                func.coalesce(active_count.c.active_attempt_count, 0),
            )
            .select_from(Worker)
            .join(active_count, active_count.c.worker_id == Worker.id, isouter=True)
            .order_by(Worker.created_at.desc(), Worker.id.desc())
            .limit(limit + 1)
        )
        if cursor is not None:
            stmt = stmt.where(
                or_(
                    Worker.created_at < cursor.created_at,
                    and_(Worker.created_at == cursor.created_at, Worker.id < cursor.resource_id),
                )
            )
        if state is not None:
            stmt = stmt.where(Worker.state == state)
        if trust_level is not None:
            stmt = stmt.where(Worker.trust_level == trust_level)
        if allowed_job_type is not None:
            stmt = stmt.where(Worker.allowed_job_types.contains([allowed_job_type]))
        if effective_capability is not None:
            stmt = stmt.where(
                Worker.capabilities.contains([effective_capability]),
                Worker.approved_capabilities.contains([effective_capability]),
            )
        if search is not None:
            stmt = stmt.where(Worker.display_name.ilike(f"%{search}%"))
        result = await self._session.execute(stmt)
        return [
            WorkerListItemRecord(worker=row[0], active_attempt_count=int(row[1])) for row in result
        ]

    async def get_worker_list_item(self, worker_id: uuid.UUID) -> WorkerListItemRecord | None:
        active_count = (
            select(JobAttempt.worker_id, func.count(JobAttempt.id).label("active_attempt_count"))
            .where(JobAttempt.state.in_((JobAttemptState.ASSIGNED, JobAttemptState.RUNNING)))
            .group_by(JobAttempt.worker_id)
            .subquery()
        )
        stmt = (
            select(Worker, func.coalesce(active_count.c.active_attempt_count, 0))
            .select_from(Worker)
            .join(active_count, active_count.c.worker_id == Worker.id, isouter=True)
            .where(Worker.id == worker_id)
            .limit(1)
        )
        result = await self._session.execute(stmt)
        row = result.one_or_none()
        if row is None:
            return None
        return WorkerListItemRecord(worker=row[0], active_attempt_count=int(row[1]))

    async def list_pairings(
        self,
        *,
        cursor: DecodedCursor | None,
        limit: int,
        state: WorkerPairingState | None,
    ) -> list[PairingListItemRecord]:
        stmt: Select[Any] = (
            select(
                WorkerPairing,
                Worker.display_name,
                Worker.approved_capabilities,
                Worker.allowed_job_types,
                Worker.trust_level,
                Worker.max_concurrent_jobs,
            )
            .select_from(WorkerPairing)
            .join(Worker, Worker.id == WorkerPairing.worker_id, isouter=True)
            .order_by(WorkerPairing.created_at.desc(), WorkerPairing.id.desc())
            .limit(limit + 1)
        )
        if cursor is not None:
            stmt = stmt.where(
                or_(
                    WorkerPairing.created_at < cursor.created_at,
                    and_(
                        WorkerPairing.created_at == cursor.created_at,
                        WorkerPairing.id < cursor.resource_id,
                    ),
                )
            )
        if state is not None:
            stmt = stmt.where(WorkerPairing.state == state)
        result = await self._session.execute(stmt)
        return [
            PairingListItemRecord(
                pairing=row[0],
                worker_display_name=row[1],
                approved_capabilities=list(row[2] or []),
                allowed_job_types=list(row[3] or []),
                trust_level=row[4],
                max_concurrent_jobs=row[5],
            )
            for row in result
        ]

    async def get_pairing(self, pairing_id: uuid.UUID) -> WorkerPairing | None:
        return await self._session.get(WorkerPairing, pairing_id)

    async def get_pairing_list_item(self, pairing_id: uuid.UUID) -> PairingListItemRecord | None:
        stmt = (
            select(
                WorkerPairing,
                Worker.display_name,
                Worker.approved_capabilities,
                Worker.allowed_job_types,
                Worker.trust_level,
                Worker.max_concurrent_jobs,
            )
            .select_from(WorkerPairing)
            .join(Worker, Worker.id == WorkerPairing.worker_id, isouter=True)
            .where(WorkerPairing.id == pairing_id)
            .limit(1)
        )
        result = await self._session.execute(stmt)
        row = result.one_or_none()
        if row is None:
            return None
        return PairingListItemRecord(
            pairing=row[0],
            worker_display_name=row[1],
            approved_capabilities=list(row[2] or []),
            allowed_job_types=list(row[3] or []),
            trust_level=row[4],
            max_concurrent_jobs=row[5],
        )

    async def list_jobs(
        self,
        *,
        cursor: DecodedCursor | None,
        limit: int,
        state: JobState | None,
        job_type: str | None,
        worker_id: uuid.UUID | None,
        created_after: datetime | None,
        created_before: datetime | None,
        failure_code: str | None,
    ) -> list[JobListItemRecord]:
        attempt_count = (
            select(JobAttempt.job_id, func.count(JobAttempt.id).label("attempt_count"))
            .group_by(JobAttempt.job_id)
            .subquery()
        )
        latest_attempt = (
            select(
                JobAttempt.job_id.label("job_id"),
                JobAttempt.worker_id.label("worker_id"),
                JobAttempt.error_code.label("failure_code"),
                JobAttempt.error_message.label("failure_message"),
            )
            .where(JobAttempt.job_id == Job.id)
            .order_by(JobAttempt.attempt_number.desc(), JobAttempt.created_at.desc())
            .limit(1)
            .lateral()
        )
        stmt: Select[Any] = (
            select(
                Job,
                func.coalesce(attempt_count.c.attempt_count, 0),
                latest_attempt.c.worker_id,
                Worker.display_name,
                latest_attempt.c.failure_code,
                latest_attempt.c.failure_message,
            )
            .select_from(Job)
            .join(attempt_count, attempt_count.c.job_id == Job.id, isouter=True)
            .join(latest_attempt, literal(True), isouter=True)
            .join(Worker, Worker.id == latest_attempt.c.worker_id, isouter=True)
            .order_by(Job.created_at.desc(), Job.id.desc())
            .limit(limit + 1)
        )
        if cursor is not None:
            stmt = stmt.where(
                or_(
                    Job.created_at < cursor.created_at,
                    and_(Job.created_at == cursor.created_at, Job.id < cursor.resource_id),
                )
            )
        if state is not None:
            stmt = stmt.where(Job.state == state)
        if job_type is not None:
            stmt = stmt.where(Job.job_type == job_type)
        if worker_id is not None:
            stmt = stmt.where(
                select(JobAttempt.id)
                .where(JobAttempt.job_id == Job.id, JobAttempt.worker_id == worker_id)
                .exists()
            )
        if created_after is not None:
            stmt = stmt.where(Job.created_at >= created_after)
        if created_before is not None:
            stmt = stmt.where(Job.created_at <= created_before)
        if failure_code is not None:
            stmt = stmt.where(latest_attempt.c.failure_code == failure_code)
        result = await self._session.execute(stmt)
        return [
            JobListItemRecord(
                job=row[0],
                attempt_count=int(row[1]),
                worker_id=row[2],
                worker_display_name=row[3],
                failure_code=row[4],
                failure_message=row[5],
            )
            for row in result
        ]

    async def list_attempts_for_job(self, *, job_id: uuid.UUID) -> list[AttemptListItemRecord]:
        stmt = (
            select(JobAttempt, Worker.display_name)
            .select_from(JobAttempt)
            .join(Worker, Worker.id == JobAttempt.worker_id, isouter=True)
            .where(JobAttempt.job_id == job_id)
            .order_by(JobAttempt.attempt_number.asc(), JobAttempt.created_at.asc())
        )
        result = await self._session.execute(stmt)
        return [AttemptListItemRecord(attempt=row[0], worker_display_name=row[1]) for row in result]

    async def list_artifacts_for_job(self, *, job_id: uuid.UUID) -> list[JobArtifact]:
        stmt = (
            select(JobArtifact)
            .where(JobArtifact.job_id == job_id)
            .order_by(JobArtifact.created_at.asc(), JobArtifact.id.asc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def list_audit_events_for_job(self, *, job_id: uuid.UUID, limit: int) -> list[AuditEvent]:
        stmt = (
            select(AuditEvent)
            .where(
                or_(
                    and_(AuditEvent.resource_type == "job", AuditEvent.resource_id == str(job_id)),
                    AuditEvent.payload["job_id"].astext == str(job_id),
                )
            )
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
            .limit(limit)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def list_events(
        self,
        *,
        cursor: DecodedCursor | None,
        limit: int,
        event_type: str | None,
        worker_id: uuid.UUID | None,
        job_id: uuid.UUID | None,
        attempt_id: uuid.UUID | None,
        created_after: datetime | None,
        created_before: datetime | None,
    ) -> list[AuditEvent]:
        stmt: Select[Any] = (
            select(AuditEvent)
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
            .limit(limit + 1)
        )
        if cursor is not None:
            stmt = stmt.where(
                or_(
                    AuditEvent.created_at < cursor.created_at,
                    and_(
                        AuditEvent.created_at == cursor.created_at,
                        AuditEvent.id < cursor.resource_id,
                    ),
                )
            )
        if event_type is not None:
            stmt = stmt.where(AuditEvent.event_type == event_type)
        if worker_id is not None:
            worker_id_str = str(worker_id)
            stmt = stmt.where(
                or_(
                    and_(
                        AuditEvent.resource_type == "worker",
                        AuditEvent.resource_id == worker_id_str,
                    ),
                    AuditEvent.actor_id == worker_id_str,
                    AuditEvent.payload["worker_id"].astext == worker_id_str,
                )
            )
        if job_id is not None:
            job_id_str = str(job_id)
            stmt = stmt.where(
                or_(
                    and_(AuditEvent.resource_type == "job", AuditEvent.resource_id == job_id_str),
                    AuditEvent.payload["job_id"].astext == job_id_str,
                )
            )
        if attempt_id is not None:
            stmt = stmt.where(AuditEvent.payload["attempt_id"].astext == str(attempt_id))
        if created_after is not None:
            stmt = stmt.where(AuditEvent.created_at >= created_after)
        if created_before is not None:
            stmt = stmt.where(AuditEvent.created_at <= created_before)
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def get_job(self, job_id: uuid.UUID) -> Job | None:
        return await self._session.get(Job, job_id)

    async def get_worker(self, worker_id: uuid.UUID) -> Worker | None:
        return await self._session.get(Worker, worker_id)

    async def get_artifact(self, artifact_id: uuid.UUID) -> JobArtifact | None:
        return await self._session.get(JobArtifact, artifact_id)

    async def get_latest_attempt_for_job(self, *, job_id: uuid.UUID) -> JobAttempt | None:
        stmt = (
            select(JobAttempt)
            .where(JobAttempt.job_id == job_id)
            .order_by(JobAttempt.attempt_number.desc(), JobAttempt.created_at.desc())
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def expire_stale_pairings(self, *, now: datetime | None = None) -> int:
        effective_now = now or datetime.now(UTC)
        stmt = (
            select(WorkerPairing)
            .where(
                WorkerPairing.state == WorkerPairingState.PENDING,
                WorkerPairing.pairing_code_expires_at < effective_now,
                WorkerPairing.approved_at.is_(None),
                WorkerPairing.rejected_at.is_(None),
            )
            .with_for_update()
        )
        result = await self._session.execute(stmt)
        pairings = result.scalars().all()
        for pairing in pairings:
            pairing.state = WorkerPairingState.EXPIRED
        return len(pairings)
