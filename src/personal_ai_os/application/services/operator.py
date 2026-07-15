from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from personal_ai_os.application.errors import ConflictError, InvalidRequestError, NotFoundError
from personal_ai_os.application.pagination import decode_cursor, encode_cursor, normalize_page_size
from personal_ai_os.application.redaction import sanitize_mapping
from personal_ai_os.domain.jobs.state_machine import ensure_valid_job_state_transition
from personal_ai_os.domain.jobs.types import JobAttemptState, JobState
from personal_ai_os.domain.workers.state_machine import ensure_valid_worker_state_transition
from personal_ai_os.domain.workers.types import TrustLevel, WorkerState
from personal_ai_os.persistence.models.audit import AuditEvent
from personal_ai_os.persistence.models.jobs import Job, JobArtifact
from personal_ai_os.persistence.repositories.jobs import JobRepository
from personal_ai_os.persistence.repositories.operator import (
    AttemptListItemRecord,
    JobListItemRecord,
    OperatorRepository,
    WorkerListItemRecord,
)
from personal_ai_os.persistence.repositories.workers import WorkerRepository
from personal_ai_os.settings import Settings


@dataclass(frozen=True)
class CursorListResult[T]:
    items: list[T]
    next_cursor: str | None


@dataclass(frozen=True)
class RecentFailure:
    job_id: uuid.UUID
    job_type: str
    error_code: str | None
    completed_at: datetime


@dataclass(frozen=True)
class DashboardSummary:
    worker_counts: dict[str, int]
    job_counts: dict[str, int]
    artifact_count: int
    artifact_total_size_bytes: int
    recent_failures: list[RecentFailure]
    generated_at: datetime


class OperatorService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._repository = OperatorRepository(session)
        self._worker_repository = WorkerRepository(session)
        self._job_repository = JobRepository(session)

    async def get_summary(self) -> DashboardSummary:
        now = datetime.now(UTC)
        worker_counts = {state.value: 0 for state in WorkerState}
        worker_state_counts = await self._repository.count_workers_by_state()
        worker_counts.update({state.value: count for state, count in worker_state_counts.items()})
        job_counts = {"created": 0, "queued": 0, "running": 0}
        by_state = await self._repository.count_jobs_by_state()
        job_counts["created"] = by_state.get(JobState.CREATED, 0)
        job_counts["queued"] = by_state.get(JobState.QUEUED, 0)
        job_counts["running"] = by_state.get(JobState.RUNNING, 0)
        job_counts["completed_last_24h"] = await self._repository.count_recent_completed_jobs(
            now=now
        )
        job_counts["failed_last_24h"] = await self._repository.count_recent_failed_jobs(now=now)
        artifact_count, artifact_total_size_bytes = await self._repository.artifact_aggregate()
        recent_failures = [
            RecentFailure(
                job_id=record.job.id,
                job_type=record.job.job_type,
                error_code=record.failure_code,
                completed_at=_require_datetime(record.job.completed_at),
            )
            for record in await self._repository.list_recent_failures(limit=5, now=now)
        ]
        return DashboardSummary(
            worker_counts=worker_counts,
            job_counts=job_counts,
            artifact_count=artifact_count,
            artifact_total_size_bytes=artifact_total_size_bytes,
            recent_failures=recent_failures,
            generated_at=now,
        )

    async def list_workers(
        self,
        *,
        cursor: str | None,
        limit: int | None,
        state: WorkerState | None,
        trust_level: TrustLevel | None,
        allowed_job_type: str | None,
        effective_capability: str | None,
        search: str | None,
    ) -> CursorListResult[dict[str, Any]]:
        normalized_limit = normalize_page_size(
            requested_limit=limit,
            default_limit=25,
            max_limit=self._settings.operator_max_page_size,
        )
        items = await self._repository.list_workers(
            cursor=decode_cursor(cursor),
            limit=normalized_limit,
            state=state,
            trust_level=trust_level,
            allowed_job_type=allowed_job_type,
            effective_capability=effective_capability,
            search=search,
        )
        return _cursor_result(
            items=items,
            limit=normalized_limit,
            mapper=_serialize_worker_item,
            cursor_fields=lambda item: (item.worker.created_at, item.worker.id),
        )

    async def get_worker_detail(self, worker_id: uuid.UUID) -> dict[str, Any]:
        record = await self._repository.get_worker_list_item(worker_id)
        if record is None:
            raise NotFoundError("worker not found")
        return _serialize_worker_item(record)

    async def drain_worker(self, worker_id: uuid.UUID) -> dict[str, Any]:
        worker = await self._worker_repository.get_worker_for_update(worker_id)
        if worker is None:
            raise NotFoundError("worker not found")
        if worker.state is not WorkerState.DRAINING:
            if worker.state not in {
                WorkerState.ONLINE,
                WorkerState.BUSY,
                WorkerState.DEGRADED,
                WorkerState.OFFLINE,
            }:
                raise ConflictError("worker cannot be drained in current state")
            ensure_valid_worker_state_transition(worker.state, WorkerState.DRAINING)
            worker.state = WorkerState.DRAINING
        self._session.add(
            _audit("worker.draining_requested", "worker", worker.id, {"state": worker.state.value})
        )
        await self._session.commit()
        return await self.get_worker_detail(worker_id)

    async def set_worker_enabled(self, worker_id: uuid.UUID, *, enabled: bool) -> dict[str, Any]:
        worker = await self._worker_repository.get_worker_for_update(worker_id)
        if worker is None:
            raise NotFoundError("worker not found")
        if enabled:
            if worker.state is WorkerState.DISABLED:
                worker.state = WorkerState.OFFLINE
                worker.disabled_at = None
        else:
            if worker.state in {WorkerState.REVOKED, WorkerState.PENDING_APPROVAL}:
                raise ConflictError("worker cannot be disabled in current state")
            if worker.state is not WorkerState.DISABLED:
                ensure_valid_worker_state_transition(worker.state, WorkerState.DISABLED)
                worker.state = WorkerState.DISABLED
                worker.disabled_at = datetime.now(UTC)
        self._session.add(
            _audit(
                "worker.enabled" if enabled else "worker.disabled",
                "worker",
                worker.id,
                {"state": worker.state.value},
            )
        )
        await self._session.commit()
        return await self.get_worker_detail(worker_id)

    async def revoke_worker(self, worker_id: uuid.UUID) -> dict[str, Any]:
        worker = await self._worker_repository.get_worker_for_update(worker_id)
        if worker is None:
            raise NotFoundError("worker not found")
        if worker.state not in {
            WorkerState.REVOKED,
            WorkerState.DISABLED,
            WorkerState.OFFLINE,
            WorkerState.ONLINE,
            WorkerState.BUSY,
            WorkerState.DEGRADED,
            WorkerState.DRAINING,
            WorkerState.PENDING_APPROVAL,
        }:
            raise ConflictError("worker cannot be revoked in current state")
        if worker.state is not WorkerState.REVOKED:
            if worker.state is not WorkerState.PENDING_APPROVAL:
                ensure_valid_worker_state_transition(worker.state, WorkerState.REVOKED)
            else:
                ensure_valid_worker_state_transition(worker.state, WorkerState.REVOKED)
            worker.state = WorkerState.REVOKED
        await self._worker_repository.revoke_credentials(worker.id)
        self._session.add(
            _audit("worker.revoked", "worker", worker.id, {"state": worker.state.value})
        )
        await self._session.commit()
        return await self.get_worker_detail(worker_id)

    async def update_worker_policy(
        self,
        worker_id: uuid.UUID,
        *,
        trust_level: TrustLevel,
        allowed_job_types: list[str],
        approved_capabilities: list[str],
        max_concurrent_jobs: int,
    ) -> dict[str, Any]:
        worker = await self._worker_repository.get_worker_for_update(worker_id)
        if worker is None:
            raise NotFoundError("worker not found")
        _validate_policy_inputs(
            allowed_job_types=allowed_job_types,
            approved_capabilities=approved_capabilities,
            max_concurrent_jobs=max_concurrent_jobs,
        )
        worker.trust_level = trust_level
        worker.allowed_job_types = sorted(set(allowed_job_types))
        worker.approved_capabilities = sorted(set(approved_capabilities))
        worker.max_concurrent_jobs = max_concurrent_jobs
        self._session.add(
            _audit(
                "worker.policy_updated",
                "worker",
                worker.id,
                {
                    "trust_level": worker.trust_level.value,
                    "allowed_job_types": worker.allowed_job_types,
                    "approved_capabilities": worker.approved_capabilities,
                    "max_concurrent_jobs": worker.max_concurrent_jobs,
                },
            )
        )
        await self._session.commit()
        return await self.get_worker_detail(worker_id)

    async def list_jobs(
        self,
        *,
        cursor: str | None,
        limit: int | None,
        state: JobState | None,
        job_type: str | None,
        worker_id: uuid.UUID | None,
        created_after: datetime | None,
        created_before: datetime | None,
        failure_code: str | None,
    ) -> CursorListResult[dict[str, Any]]:
        normalized_limit = normalize_page_size(
            requested_limit=limit,
            default_limit=25,
            max_limit=self._settings.operator_max_page_size,
        )
        items = await self._repository.list_jobs(
            cursor=decode_cursor(cursor),
            limit=normalized_limit,
            state=state,
            job_type=job_type,
            worker_id=worker_id,
            created_after=created_after,
            created_before=created_before,
            failure_code=failure_code,
        )
        return _cursor_result(
            items=items,
            limit=normalized_limit,
            mapper=_serialize_job_item,
            cursor_fields=lambda item: (item.job.created_at, item.job.id),
        )

    async def get_job_detail(self, job_id: uuid.UUID) -> dict[str, Any]:
        job = await self._repository.get_job(job_id)
        if job is None:
            raise NotFoundError("job not found")
        attempts = await self._repository.list_attempts_for_job(job_id=job.id)
        artifacts = await self._repository.list_artifacts_for_job(job_id=job.id)
        audit_events = await self._repository.list_audit_events_for_job(job_id=job.id, limit=25)
        audit_event_ids = [event.id for event in audit_events]
        return {
            "job_id": job.id,
            "job_type": job.job_type,
            "state": job.state,
            "priority": job.priority,
            "payload_summary": _build_payload_summary(job),
            "result": _sanitize_result(job.result),
            "execution_profile": job.execution_profile,
            "required_capabilities": list(job.required_capabilities),
            "required_trust_level": job.required_trust_level,
            "max_attempts": job.max_attempts,
            "available_at": job.available_at,
            "created_at": job.created_at,
            "started_at": job.started_at,
            "completed_at": job.completed_at,
            "artifacts": [_serialize_artifact(artifact) for artifact in artifacts],
            "attempts": [_serialize_attempt_item(item) for item in attempts],
            "audit_event_ids": audit_event_ids,
        }

    async def list_job_attempts(self, job_id: uuid.UUID) -> CursorListResult[dict[str, Any]]:
        job = await self._repository.get_job(job_id)
        if job is None:
            raise NotFoundError("job not found")
        items = await self._repository.list_attempts_for_job(job_id=job_id)
        return CursorListResult(
            items=[_serialize_attempt_item(item) for item in items],
            next_cursor=None,
        )

    async def cancel_job(self, job_id: uuid.UUID) -> dict[str, Any]:
        job = await self._repository.get_job(job_id)
        if job is None:
            raise NotFoundError("job not found")
        if job.state == JobState.CANCELLED:
            return await self.get_job_detail(job_id)
        if job.state == JobState.RUNNING:
            raise ConflictError("running job cancellation is not supported in operator API v1")
        if job.state not in {JobState.CREATED, JobState.QUEUED}:
            raise ConflictError("job cannot be cancelled in current state")
        locked_job = await self._job_repository.get_job_for_update(job_id)
        if locked_job is None:
            raise NotFoundError("job not found")
        ensure_valid_job_state_transition(locked_job.state, JobState.CANCELLED)
        locked_job.state = JobState.CANCELLED
        locked_job.completed_at = datetime.now(UTC)
        self._session.add(
            _audit("job.cancelled", "job", locked_job.id, {"state": locked_job.state.value})
        )
        await self._session.commit()
        return await self.get_job_detail(job_id)

    async def get_artifact_detail(self, artifact_id: uuid.UUID) -> dict[str, Any]:
        artifact = await self._repository.get_artifact(artifact_id)
        if artifact is None:
            raise NotFoundError("artifact not found")
        return _serialize_artifact(artifact)

    async def list_events(
        self,
        *,
        cursor: str | None,
        limit: int | None,
        event_type: str | None,
        worker_id: uuid.UUID | None,
        job_id: uuid.UUID | None,
        attempt_id: uuid.UUID | None,
        created_after: datetime | None,
        created_before: datetime | None,
    ) -> CursorListResult[dict[str, Any]]:
        normalized_limit = normalize_page_size(
            requested_limit=limit,
            default_limit=25,
            max_limit=self._settings.operator_max_page_size,
        )
        items = await self._repository.list_events(
            cursor=decode_cursor(cursor),
            limit=normalized_limit,
            event_type=event_type,
            worker_id=worker_id,
            job_id=job_id,
            attempt_id=attempt_id,
            created_after=created_after,
            created_before=created_before,
        )
        return _cursor_result(
            items=items,
            limit=normalized_limit,
            mapper=_serialize_event,
            cursor_fields=lambda item: (item.created_at, item.id),
        )


def _serialize_worker_item(item: WorkerListItemRecord) -> dict[str, Any]:
    effective_capabilities = sorted(
        set(item.worker.capabilities) & set(item.worker.approved_capabilities)
    )
    available_slots = max(item.worker.max_concurrent_jobs - item.active_attempt_count, 0)
    return {
        "worker_id": item.worker.id,
        "display_name": item.worker.display_name,
        "state": item.worker.state,
        "trust_level": item.worker.trust_level,
        "reported_capabilities": list(item.worker.capabilities),
        "approved_capabilities": list(item.worker.approved_capabilities),
        "effective_capabilities": effective_capabilities,
        "allowed_job_types": list(item.worker.allowed_job_types),
        "max_concurrent_jobs": item.worker.max_concurrent_jobs,
        "active_attempt_count": item.active_attempt_count,
        "available_execution_slots": available_slots,
        "last_heartbeat_at": item.worker.last_heartbeat_at,
        "created_at": item.worker.created_at,
        "approved_at": item.worker.approved_at,
        "agent_version": item.worker.agent_version,
    }


def _serialize_job_item(item: JobListItemRecord) -> dict[str, Any]:
    failure_summary = None
    if item.failure_code or item.failure_message:
        failure_summary = sanitize_mapping(
            {
                "error_code": item.failure_code,
                "error_message": item.failure_message,
            }
        )
    return {
        "job_id": item.job.id,
        "job_type": item.job.job_type,
        "state": item.job.state,
        "priority": item.job.priority,
        "attempt_count": item.attempt_count,
        "current_or_last_worker_id": item.worker_id,
        "current_or_last_worker_display_name": item.worker_display_name,
        "created_at": item.job.created_at,
        "started_at": item.job.started_at,
        "completed_at": item.job.completed_at,
        "execution_profile": item.job.execution_profile,
        "failure_summary": failure_summary,
    }


def _serialize_attempt_item(item: AttemptListItemRecord) -> dict[str, Any]:
    termination_reason = None
    if item.attempt.state in {
        JobAttemptState.COMPLETED,
        JobAttemptState.FAILED,
        JobAttemptState.EXPIRED,
        JobAttemptState.CANCELLED,
        JobAttemptState.INTERRUPTED,
    }:
        termination_reason = item.attempt.state.value
    return {
        "attempt_id": item.attempt.id,
        "attempt_number": item.attempt.attempt_number,
        "worker_id": item.attempt.worker_id,
        "worker_display_name": item.worker_display_name,
        "state": item.attempt.state,
        "lease_expires_at": item.attempt.lease_expires_at,
        "started_at": item.attempt.started_at,
        "finished_at": item.attempt.finished_at,
        "termination_reason": termination_reason,
        "error_code": item.attempt.error_code,
        "error_message": item.attempt.error_message,
    }


def _serialize_artifact(artifact: JobArtifact) -> dict[str, Any]:
    return {
        "artifact_id": artifact.id,
        "job_id": artifact.job_id,
        "attempt_id": artifact.attempt_id,
        "role": artifact.role,
        "logical_path": artifact.logical_path,
        "content_type": artifact.content_type,
        "size_bytes": artifact.size_bytes,
        "sha256": artifact.sha256,
        "created_at": artifact.created_at,
    }


def _serialize_event(event: AuditEvent) -> dict[str, Any]:
    return {
        "event_id": event.id,
        "event_type": event.event_type,
        "actor_type": event.actor_type,
        "actor_id": event.actor_id,
        "resource_type": event.resource_type,
        "resource_id": event.resource_id,
        "metadata": sanitize_mapping(dict(event.payload)),
        "created_at": event.created_at,
    }


def _build_payload_summary(job: Job) -> dict[str, Any]:
    if job.job_type == "python_script_job":
        payload = dict(job.payload)
        return sanitize_mapping(
            {
                "schema_version": payload.get("schema_version"),
                "script_artifact_id": payload.get("script_artifact_id"),
                "arguments_count": len(payload.get("arguments", [])),
            }
        )
    return sanitize_mapping(
        {
            "keys": sorted(job.payload.keys()),
            "key_count": len(job.payload),
        }
    )


def _sanitize_result(result: dict[str, Any] | None) -> dict[str, Any] | None:
    if result is None:
        return None
    return sanitize_mapping(dict(result))


def _cursor_result[T](
    *,
    items: list[T],
    limit: int,
    mapper: Any,
    cursor_fields: Any,
) -> CursorListResult[dict[str, Any]]:
    sliced = items[:limit]
    next_cursor = None
    if len(items) > limit:
        last = sliced[-1]
        created_at, resource_id = cursor_fields(last)
        next_cursor = encode_cursor(created_at=created_at, resource_id=resource_id)
    return CursorListResult(items=[mapper(item) for item in sliced], next_cursor=next_cursor)


def _validate_policy_inputs(
    *,
    allowed_job_types: list[str],
    approved_capabilities: list[str],
    max_concurrent_jobs: int,
) -> None:
    if max_concurrent_jobs < 1 or max_concurrent_jobs > 32:
        raise InvalidRequestError("max_concurrent_jobs is out of bounds")
    if any(not value.strip() for value in allowed_job_types):
        raise InvalidRequestError("allowed_job_types must contain non-empty values")
    if any(not value.strip() for value in approved_capabilities):
        raise InvalidRequestError("approved_capabilities must contain non-empty values")


def _require_datetime(value: datetime | None) -> datetime:
    if value is None:
        raise ConflictError("expected datetime value")
    return value


def _audit(
    event_type: str,
    resource_type: str,
    resource_id: uuid.UUID,
    payload: dict[str, Any],
) -> AuditEvent:
    return AuditEvent(
        event_type=event_type,
        actor_type="admin",
        actor_id="admin",
        resource_type=resource_type,
        resource_id=str(resource_id),
        payload=payload,
    )
