from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from personal_ai_os.application.errors import AuthorizationError, ConflictError, NotFoundError
from personal_ai_os.domain.workers.state_machine import ensure_valid_worker_state_transition
from personal_ai_os.domain.workers.types import TrustLevel, WorkerState
from personal_ai_os.persistence.models.audit import AuditEvent
from personal_ai_os.persistence.models.workers import Worker, WorkerCredential, WorkerHeartbeat
from personal_ai_os.persistence.repositories.workers import WorkerRepository


@dataclass(frozen=True)
class WorkerSummary:
    worker_id: uuid.UUID
    display_name: str
    state: WorkerState
    trust_level: TrustLevel
    reported_capabilities: list[str]
    approved_capabilities: list[str]
    effective_capabilities: list[str]
    allowed_job_types: list[str]
    max_concurrent_jobs: int
    public_key: str | None
    last_heartbeat_at: datetime | None
    created_at: datetime
    approved_at: datetime | None
    disabled_at: datetime | None
    agent_version: str | None


@dataclass(frozen=True)
class EnrolledWorker:
    worker_id: uuid.UUID
    state: WorkerState
    created_at: datetime


@dataclass(frozen=True)
class ApprovedWorker:
    worker: WorkerSummary
    credential_token: str
    credential_issued_at: datetime


@dataclass(frozen=True)
class HeartbeatResult:
    worker_id: uuid.UUID
    state: WorkerState
    last_heartbeat_at: datetime


class WorkerRegistryService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repository = WorkerRepository(session)

    async def enroll_worker(
        self,
        *,
        display_name: str,
        public_key: str | None,
        capabilities: list[str],
        allowed_job_types: list[str],
        max_concurrent_jobs: int,
    ) -> EnrolledWorker:
        worker = Worker(
            display_name=display_name,
            public_key=public_key,
            state=WorkerState.PENDING_APPROVAL,
            trust_level=TrustLevel.STANDARD,
            capabilities=capabilities,
            allowed_job_types=allowed_job_types,
            max_concurrent_jobs=max_concurrent_jobs,
        )
        self._session.add(worker)
        await self._session.flush()
        self._session.add(
            AuditEvent(
                event_type="worker.enrolled",
                actor_type="worker",
                actor_id=str(worker.id),
                resource_type="worker",
                resource_id=str(worker.id),
                payload={"state": worker.state.value},
            )
        )
        await self._session.commit()
        await self._session.refresh(worker)
        return EnrolledWorker(worker_id=worker.id, state=worker.state, created_at=worker.created_at)

    async def approve_worker(
        self,
        *,
        worker_id: uuid.UUID,
        trust_level: TrustLevel,
        allowed_job_types: list[str],
        max_concurrent_jobs: int,
    ) -> ApprovedWorker:
        worker = await self._repository.get_worker(worker_id)
        if worker is None:
            raise NotFoundError("worker not found")
        if worker.state is not WorkerState.PENDING_APPROVAL:
            raise ConflictError("worker is not pending approval")

        ensure_valid_worker_state_transition(worker.state, WorkerState.OFFLINE)
        worker.state = WorkerState.OFFLINE
        worker.trust_level = trust_level
        worker.allowed_job_types = allowed_job_types
        worker.max_concurrent_jobs = max_concurrent_jobs
        worker.approved_at = datetime.now(UTC)
        worker.approved_capabilities = list(worker.capabilities)

        token = secrets.token_urlsafe(32)
        issued_at = datetime.now(UTC)
        credential = WorkerCredential(
            worker_id=worker.id,
            credential_hash=_hash_token(token),
            token_scope={"scopes": ["worker_api"]},
            created_at=issued_at,
        )
        self._session.add(credential)
        self._session.add(
            AuditEvent(
                event_type="worker.approved",
                actor_type="admin",
                actor_id="admin",
                resource_type="worker",
                resource_id=str(worker.id),
                payload={
                    "state": worker.state.value,
                    "trust_level": worker.trust_level.value,
                    "allowed_job_types": worker.allowed_job_types,
                    "max_concurrent_jobs": worker.max_concurrent_jobs,
                },
            )
        )
        await self._session.commit()
        await self._session.refresh(worker)
        return ApprovedWorker(
            worker=_to_summary(worker),
            credential_token=token,
            credential_issued_at=issued_at,
        )

    async def authenticate_worker_credential(
        self,
        *,
        worker_id: uuid.UUID,
        credential_token: str,
    ) -> Worker:
        worker = await self._repository.get_worker(worker_id)
        if worker is None:
            raise NotFoundError("worker not found")
        credential = await self._repository.get_active_credential(
            worker_id,
            _hash_token(credential_token),
        )
        if credential is None:
            raise AuthorizationError("invalid worker credential")
        return worker

    async def record_heartbeat(
        self,
        *,
        worker_id: uuid.UUID,
        payload: dict[str, Any],
    ) -> HeartbeatResult:
        worker = await self._repository.get_worker(worker_id)
        if worker is None:
            raise NotFoundError("worker not found")
        if worker.state in {
            WorkerState.PENDING_APPROVAL,
            WorkerState.DISABLED,
            WorkerState.REVOKED,
        }:
            raise ConflictError("worker cannot heartbeat in current state")

        next_state = _heartbeat_next_state(worker.state)
        if next_state != worker.state:
            ensure_valid_worker_state_transition(worker.state, next_state)
            worker.state = next_state

        observed_at = datetime.now(UTC)
        worker.last_heartbeat_at = observed_at
        heartbeat = WorkerHeartbeat(worker_id=worker.id, observed_at=observed_at, payload=payload)
        self._session.add(heartbeat)
        self._session.add(
            AuditEvent(
                event_type="worker.heartbeat_received",
                actor_type="worker",
                actor_id=str(worker.id),
                resource_type="worker",
                resource_id=str(worker.id),
                payload={"state": worker.state.value},
            )
        )
        await self._session.commit()
        return HeartbeatResult(
            worker_id=worker.id,
            state=worker.state,
            last_heartbeat_at=observed_at,
        )

    async def list_workers(
        self,
        *,
        state: WorkerState | None,
        trust_level: TrustLevel | None,
    ) -> list[WorkerSummary]:
        workers = await self._repository.list_workers(state=state, trust_level=trust_level)
        return [_to_summary(worker) for worker in workers]

    async def get_worker(self, *, worker_id: uuid.UUID) -> WorkerSummary:
        worker = await self._repository.get_worker(worker_id)
        if worker is None:
            raise NotFoundError("worker not found")
        return _to_summary(worker)

    async def drain_worker(self, *, worker_id: uuid.UUID) -> WorkerSummary:
        worker = await self._repository.get_worker(worker_id)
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
            AuditEvent(
                event_type="worker.draining_requested",
                actor_type="admin",
                actor_id="admin",
                resource_type="worker",
                resource_id=str(worker.id),
                payload={"state": worker.state.value},
            )
        )
        await self._session.commit()
        await self._session.refresh(worker)
        return _to_summary(worker)

    async def revoke_worker(self, *, worker_id: uuid.UUID) -> WorkerSummary:
        worker = await self._repository.get_worker(worker_id)
        if worker is None:
            raise NotFoundError("worker not found")
        if worker.state is not WorkerState.REVOKED:
            if worker.state is WorkerState.PENDING_APPROVAL:
                ensure_valid_worker_state_transition(worker.state, WorkerState.REVOKED)
            elif worker.state in {
                WorkerState.ONLINE,
                WorkerState.BUSY,
                WorkerState.DRAINING,
                WorkerState.DEGRADED,
                WorkerState.OFFLINE,
            }:
                ensure_valid_worker_state_transition(worker.state, WorkerState.REVOKED)
            else:
                raise ConflictError("worker cannot be revoked in current state")
            worker.state = WorkerState.REVOKED
        await self._repository.revoke_credentials(worker.id)
        self._session.add(
            AuditEvent(
                event_type="worker.revoked",
                actor_type="admin",
                actor_id="admin",
                resource_type="worker",
                resource_id=str(worker.id),
                payload={"state": worker.state.value},
            )
        )
        await self._session.commit()
        await self._session.refresh(worker)
        return _to_summary(worker)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _heartbeat_next_state(current_state: WorkerState) -> WorkerState:
    if current_state in {WorkerState.OFFLINE, WorkerState.DEGRADED}:
        return WorkerState.ONLINE
    if current_state in {WorkerState.ONLINE, WorkerState.BUSY, WorkerState.DRAINING}:
        return current_state
    raise ConflictError("worker cannot heartbeat in current state")


def _to_summary(worker: Worker) -> WorkerSummary:
    return WorkerSummary(
        worker_id=worker.id,
        display_name=worker.display_name,
        state=worker.state,
        trust_level=worker.trust_level,
        reported_capabilities=list(worker.capabilities),
        approved_capabilities=list(worker.approved_capabilities),
        effective_capabilities=sorted(set(worker.capabilities) & set(worker.approved_capabilities)),
        allowed_job_types=list(worker.allowed_job_types),
        max_concurrent_jobs=worker.max_concurrent_jobs,
        public_key=worker.public_key,
        last_heartbeat_at=worker.last_heartbeat_at,
        created_at=worker.created_at,
        approved_at=worker.approved_at,
        disabled_at=worker.disabled_at,
        agent_version=worker.agent_version,
    )
