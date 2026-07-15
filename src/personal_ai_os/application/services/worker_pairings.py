from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from personal_ai_os.application.errors import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
)
from personal_ai_os.domain.workers.state_machine import ensure_valid_worker_state_transition
from personal_ai_os.domain.workers.types import TrustLevel, WorkerPairingState, WorkerState
from personal_ai_os.persistence.models.audit import AuditEvent
from personal_ai_os.persistence.models.workers import Worker, WorkerCredential
from personal_ai_os.persistence.repositories.operator import (
    OperatorRepository,
    PairingListItemRecord,
)
from personal_ai_os.persistence.repositories.workers import WorkerRepository
from personal_ai_os.settings import Settings


@dataclass(frozen=True)
class PairingCodeResult:
    pairing_id: uuid.UUID
    pairing_code: str
    expires_at: datetime


@dataclass(frozen=True)
class PairingClaimResult:
    pairing_id: uuid.UUID
    bootstrap_secret: str
    status: WorkerPairingState


@dataclass(frozen=True)
class PairingStatusResult:
    pairing_id: uuid.UUID
    status: WorkerPairingState
    worker_id: uuid.UUID | None
    worker_credential: str | None


class WorkerPairingService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._repository = WorkerRepository(session)
        self._operator_repository = OperatorRepository(session)

    async def create_pairing(self) -> PairingCodeResult:
        expires_at = datetime.now(UTC) + timedelta(
            seconds=self._settings.worker_pairing_code_ttl_seconds
        )
        code = secrets.token_urlsafe(24)
        pairing = await self._repository.create_pairing(
            pairing_code_hash=_hash_secret(code),
            expires_at=expires_at,
        )
        self._session.add(
            AuditEvent(
                event_type="worker_pairing.created",
                actor_type="admin",
                actor_id="admin",
                resource_type="worker_pairing",
                resource_id=str(pairing.id),
                payload={"expires_at": expires_at.isoformat()},
            )
        )
        await self._session.commit()
        return PairingCodeResult(pairing_id=pairing.id, pairing_code=code, expires_at=expires_at)

    async def claim_pairing(
        self,
        *,
        pairing_code: str,
        display_name: str,
        public_key: str | None,
        reported_capabilities: list[str],
        agent_version: str | None,
    ) -> PairingClaimResult:
        pairing = await self._repository.get_pairing_by_code_hash_for_update(
            _hash_secret(pairing_code)
        )
        now = datetime.now(UTC)
        if pairing is None:
            raise AuthorizationError("invalid pairing code")
        if pairing.state is not WorkerPairingState.PENDING or pairing.worker_id is not None:
            raise ConflictError("pairing code is no longer available")
        if pairing.pairing_code_expires_at <= now:
            pairing.state = WorkerPairingState.EXPIRED
            await self._session.commit()
            raise ConflictError("pairing code has expired")

        worker = Worker(
            display_name=display_name,
            public_key=public_key,
            state=WorkerState.PENDING_APPROVAL,
            trust_level=TrustLevel.STANDARD,
            capabilities=sorted(set(reported_capabilities)),
            approved_capabilities=[],
            allowed_job_types=[],
            max_concurrent_jobs=1,
            agent_version=agent_version,
        )
        self._session.add(worker)
        await self._session.flush()
        bootstrap_secret = secrets.token_urlsafe(32)
        pairing.worker_id = worker.id
        pairing.display_name_requested = display_name
        pairing.public_key_requested = public_key
        pairing.reported_capabilities = sorted(set(reported_capabilities))
        pairing.agent_version = agent_version
        pairing.bootstrap_secret_hash = _hash_secret(bootstrap_secret)
        pairing.bootstrap_secret_expires_at = now + timedelta(
            seconds=self._settings.worker_pairing_bootstrap_ttl_seconds
        )
        pairing.claimed_at = now
        self._session.add(
            AuditEvent(
                event_type="worker_pairing.claimed",
                actor_type="worker",
                actor_id=str(worker.id),
                resource_type="worker_pairing",
                resource_id=str(pairing.id),
                payload={"worker_id": str(worker.id)},
            )
        )
        await self._session.commit()
        return PairingClaimResult(
            pairing_id=pairing.id,
            bootstrap_secret=bootstrap_secret,
            status=pairing.state,
        )

    async def approve_pairing(
        self,
        pairing_id: uuid.UUID,
        *,
        trust_level: TrustLevel,
        allowed_job_types: list[str],
        approved_capabilities: list[str],
        max_concurrent_jobs: int,
        display_name_override: str | None,
    ) -> None:
        pairing = await self._repository.get_pairing_for_update(pairing_id)
        if pairing is None:
            raise NotFoundError("worker pairing not found")
        if pairing.state is not WorkerPairingState.PENDING or pairing.worker_id is None:
            raise ConflictError("worker pairing is not pending approval")
        worker = await self._repository.get_worker_for_update(pairing.worker_id)
        if worker is None:
            raise ConflictError("paired worker record is missing")
        worker.trust_level = trust_level
        worker.allowed_job_types = sorted(set(allowed_job_types))
        worker.approved_capabilities = sorted(set(approved_capabilities))
        worker.max_concurrent_jobs = max_concurrent_jobs
        if display_name_override is not None:
            worker.display_name = display_name_override
        ensure_valid_worker_state_transition(worker.state, WorkerState.OFFLINE)
        worker.state = WorkerState.OFFLINE
        worker.approved_at = datetime.now(UTC)
        pairing.state = WorkerPairingState.APPROVED
        pairing.approved_at = datetime.now(UTC)
        self._session.add(
            AuditEvent(
                event_type="worker_pairing.approved",
                actor_type="admin",
                actor_id="admin",
                resource_type="worker_pairing",
                resource_id=str(pairing.id),
                payload={"worker_id": str(worker.id)},
            )
        )
        await self._session.commit()

    async def reject_pairing(self, pairing_id: uuid.UUID) -> None:
        pairing = await self._repository.get_pairing_for_update(pairing_id)
        if pairing is None:
            raise NotFoundError("worker pairing not found")
        if pairing.state in {WorkerPairingState.REJECTED, WorkerPairingState.EXPIRED}:
            return
        pairing.state = WorkerPairingState.REJECTED
        pairing.rejected_at = datetime.now(UTC)
        if pairing.worker_id is not None:
            worker = await self._repository.get_worker_for_update(pairing.worker_id)
            if worker is not None and worker.state is WorkerState.PENDING_APPROVAL:
                ensure_valid_worker_state_transition(worker.state, WorkerState.REVOKED)
                worker.state = WorkerState.REVOKED
        self._session.add(
            AuditEvent(
                event_type="worker_pairing.rejected",
                actor_type="admin",
                actor_id="admin",
                resource_type="worker_pairing",
                resource_id=str(pairing.id),
                payload={},
            )
        )
        await self._session.commit()

    async def get_pairing_status(
        self,
        pairing_id: uuid.UUID,
        *,
        bootstrap_secret: str,
    ) -> PairingStatusResult:
        pairing = await self._repository.get_pairing_by_bootstrap_hash_for_update(
            pairing_id,
            _hash_secret(bootstrap_secret),
        )
        if pairing is None:
            raise AuthorizationError("invalid bootstrap credential")
        if (
            pairing.bootstrap_secret_expires_at is None
            or pairing.bootstrap_secret_expires_at <= datetime.now(UTC)
        ):
            raise ConflictError("bootstrap credential has expired")
        if pairing.state is WorkerPairingState.REJECTED:
            await self._session.commit()
            return PairingStatusResult(
                pairing_id=pairing.id,
                status=pairing.state,
                worker_id=pairing.worker_id,
                worker_credential=None,
            )
        if pairing.state is not WorkerPairingState.APPROVED:
            await self._session.commit()
            return PairingStatusResult(
                pairing_id=pairing.id,
                status=pairing.state,
                worker_id=pairing.worker_id,
                worker_credential=None,
            )
        if pairing.worker_id is None:
            raise ConflictError("approved pairing is missing worker")
        if pairing.credential_delivered_at is not None:
            await self._session.commit()
            return PairingStatusResult(
                pairing_id=pairing.id,
                status=pairing.state,
                worker_id=pairing.worker_id,
                worker_credential=None,
            )
        token = secrets.token_urlsafe(32)
        self._session.add(
            WorkerCredential(
                worker_id=pairing.worker_id,
                credential_hash=_hash_secret(token),
                token_scope={"scopes": ["worker_api"]},
                created_at=datetime.now(UTC),
            )
        )
        pairing.credential_issued_at = datetime.now(UTC)
        pairing.credential_delivered_at = pairing.credential_issued_at
        self._session.add(
            AuditEvent(
                event_type="worker_pairing.credential_delivered",
                actor_type="system",
                actor_id="pairing_session",
                resource_type="worker_pairing",
                resource_id=str(pairing.id),
                payload={"worker_id": str(pairing.worker_id)},
            )
        )
        await self._session.commit()
        return PairingStatusResult(
            pairing_id=pairing.id,
            status=pairing.state,
            worker_id=pairing.worker_id,
            worker_credential=token,
        )

    async def list_pairings(
        self,
        *,
        cursor: str | None,
        limit: int | None,
        state: WorkerPairingState | None,
    ) -> tuple[list[dict[str, Any]], str | None]:
        normalized_limit = min(
            max(limit or 25, 1),
            self._settings.operator_max_page_size,
        )
        await self._operator_repository.expire_stale_pairings()
        await self._session.commit()
        from personal_ai_os.application.pagination import decode_cursor, encode_cursor

        items = await self._operator_repository.list_pairings(
            cursor=decode_cursor(cursor),
            limit=normalized_limit,
            state=state,
        )
        sliced = items[:normalized_limit]
        next_cursor = None
        if len(items) > normalized_limit:
            last = sliced[-1]
            next_cursor = encode_cursor(
                created_at=last.pairing.created_at,
                resource_id=last.pairing.id,
            )
        return ([_serialize_pairing_item(item) for item in sliced], next_cursor)

    async def get_pairing_detail(self, pairing_id: uuid.UUID) -> dict[str, Any]:
        item = await self._operator_repository.get_pairing_list_item(pairing_id)
        if item is None:
            raise NotFoundError("worker pairing not found")
        return _serialize_pairing_item(item)


def _serialize_pairing_item(item: PairingListItemRecord) -> dict[str, Any]:
    return {
        "pairing_id": item.pairing.id,
        "worker_id": item.pairing.worker_id,
        "state": item.pairing.state,
        "display_name_requested": item.pairing.display_name_requested,
        "display_name_effective": item.worker_display_name,
        "reported_capabilities": list(item.pairing.reported_capabilities),
        "approved_capabilities": list(item.approved_capabilities),
        "allowed_job_types": list(item.allowed_job_types),
        "trust_level": item.trust_level,
        "max_concurrent_jobs": item.max_concurrent_jobs,
        "agent_version": item.pairing.agent_version,
        "created_at": item.pairing.created_at,
        "pairing_code_expires_at": item.pairing.pairing_code_expires_at,
        "claimed_at": item.pairing.claimed_at,
        "approved_at": item.pairing.approved_at,
        "rejected_at": item.pairing.rejected_at,
        "credential_delivered_at": item.pairing.credential_delivered_at,
    }


def _hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
