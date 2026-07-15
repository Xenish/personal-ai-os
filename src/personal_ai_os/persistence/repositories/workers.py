from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from personal_ai_os.domain.workers.types import TrustLevel, WorkerPairingState, WorkerState
from personal_ai_os.persistence.models.workers import Worker, WorkerCredential, WorkerPairing


class WorkerRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_worker(self, worker_id: uuid.UUID) -> Worker | None:
        return await self._session.get(Worker, worker_id)

    async def get_worker_for_update(self, worker_id: uuid.UUID) -> Worker | None:
        stmt = select(Worker).where(Worker.id == worker_id).with_for_update()
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_workers(
        self,
        *,
        state: WorkerState | None,
        trust_level: TrustLevel | None,
    ) -> list[Worker]:
        stmt: Select[tuple[Worker]] = select(Worker).order_by(Worker.created_at.asc())
        if state is not None:
            stmt = stmt.where(Worker.state == state)
        if trust_level is not None:
            stmt = stmt.where(Worker.trust_level == trust_level)
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def get_active_credential(
        self,
        worker_id: uuid.UUID,
        credential_hash: str,
    ) -> WorkerCredential | None:
        stmt = (
            select(WorkerCredential)
            .where(WorkerCredential.worker_id == worker_id)
            .where(WorkerCredential.credential_hash == credential_hash)
            .where(WorkerCredential.revoked_at.is_(None))
            .order_by(WorkerCredential.created_at.desc())
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_worker_by_credential_token(self, credential_token: str) -> Worker | None:
        import hashlib

        credential_hash = hashlib.sha256(credential_token.encode("utf-8")).hexdigest()
        stmt = (
            select(Worker)
            .join(WorkerCredential, WorkerCredential.worker_id == Worker.id)
            .where(WorkerCredential.credential_hash == credential_hash)
            .where(WorkerCredential.revoked_at.is_(None))
            .where(Worker.state.not_in([WorkerState.REVOKED, WorkerState.DISABLED]))
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def revoke_credentials(self, worker_id: uuid.UUID) -> None:
        stmt = (
            select(WorkerCredential)
            .where(WorkerCredential.worker_id == worker_id)
            .where(WorkerCredential.revoked_at.is_(None))
        )
        result = await self._session.execute(stmt)
        credentials = result.scalars().all()
        revoked_at = datetime.now(UTC)
        for credential in credentials:
            credential.revoked_at = revoked_at

    async def create_pairing(
        self,
        *,
        pairing_code_hash: str,
        expires_at: datetime,
    ) -> WorkerPairing:
        pairing = WorkerPairing(
            pairing_code_hash=pairing_code_hash,
            pairing_code_expires_at=expires_at,
            state=WorkerPairingState.PENDING,
        )
        self._session.add(pairing)
        await self._session.flush()
        return pairing

    async def get_pairing(self, pairing_id: uuid.UUID) -> WorkerPairing | None:
        return await self._session.get(WorkerPairing, pairing_id)

    async def get_pairing_for_update(self, pairing_id: uuid.UUID) -> WorkerPairing | None:
        stmt = select(WorkerPairing).where(WorkerPairing.id == pairing_id).with_for_update()
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_pairing_by_code_hash_for_update(
        self,
        pairing_code_hash: str,
    ) -> WorkerPairing | None:
        stmt = (
            select(WorkerPairing)
            .where(WorkerPairing.pairing_code_hash == pairing_code_hash)
            .with_for_update()
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_pairing_by_bootstrap_hash_for_update(
        self,
        pairing_id: uuid.UUID,
        bootstrap_secret_hash: str,
    ) -> WorkerPairing | None:
        stmt = (
            select(WorkerPairing)
            .where(WorkerPairing.id == pairing_id)
            .where(WorkerPairing.bootstrap_secret_hash == bootstrap_secret_hash)
            .with_for_update()
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()
