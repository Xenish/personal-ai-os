from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx


@dataclass(frozen=True)
class ClaimedJob:
    job_id: uuid.UUID
    attempt_id: uuid.UUID
    job_type: str
    payload: dict[str, Any]
    lease_token: str
    lease_expires_at: datetime
    attempt_number: int


class CoreApiClient:
    def __init__(
        self,
        *,
        base_url: str,
        worker_id: str,
        worker_bearer_token: str,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._worker_id = worker_id
        self._worker_bearer_token = worker_bearer_token
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            base_url=base_url,
            headers={"Authorization": f"Bearer {worker_bearer_token}"},
        )

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def send_worker_heartbeat(self, payload: dict[str, Any]) -> None:
        response = await self._client.post(
            f"/api/v1/workers/{self._worker_id}/heartbeat",
            json={"payload": payload},
        )
        response.raise_for_status()

    async def claim_job(self) -> ClaimedJob | None:
        response = await self._client.post("/api/v1/workers/me/jobs/claim")
        if response.status_code == httpx.codes.NO_CONTENT:
            return None
        response.raise_for_status()
        payload = response.json()
        return ClaimedJob(
            job_id=uuid.UUID(payload["job_id"]),
            attempt_id=uuid.UUID(payload["attempt_id"]),
            job_type=payload["job_type"],
            payload=payload["payload"],
            lease_token=payload["lease_token"],
            lease_expires_at=datetime.fromisoformat(payload["lease_expires_at"]),
            attempt_number=int(payload["attempt_number"]),
        )

    async def heartbeat_attempt(
        self,
        *,
        attempt_id: uuid.UUID,
        lease_token: str,
        lease_extension_seconds: int | None,
        payload: dict[str, Any],
    ) -> None:
        response = await self._client.post(
            f"/api/v1/job-attempts/{attempt_id}/heartbeat",
            headers={"X-Lease-Token": lease_token},
            json={
                "lease_extension_seconds": lease_extension_seconds,
                "payload": payload,
            },
        )
        response.raise_for_status()

    async def complete_attempt(
        self,
        *,
        attempt_id: uuid.UUID,
        lease_token: str,
        result: dict[str, Any],
    ) -> None:
        response = await self._client.post(
            f"/api/v1/job-attempts/{attempt_id}/complete",
            headers={"X-Lease-Token": lease_token},
            json={"result": result},
        )
        response.raise_for_status()

    async def fail_attempt(
        self,
        *,
        attempt_id: uuid.UUID,
        lease_token: str,
        error_code: str,
        error_message: str,
        retryable: bool,
    ) -> None:
        response = await self._client.post(
            f"/api/v1/job-attempts/{attempt_id}/fail",
            headers={"X-Lease-Token": lease_token},
            json={
                "error_code": error_code,
                "error_message": error_message,
                "retryable": retryable,
            },
        )
        response.raise_for_status()
