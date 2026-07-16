from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from personal_ai_os.worker.errors import (
    LeaseLostError,
    WorkerAuthenticationError,
    WorkerClaimConflictError,
    WorkerTransientError,
)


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
class RemoteArtifact:
    artifact_id: uuid.UUID
    job_id: uuid.UUID
    attempt_id: uuid.UUID | None
    role: str
    logical_path: str
    content_type: str
    size_bytes: int
    sha256: str
    created_at: datetime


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
        await _raise_for_worker_operation_response(response, operation="send_worker_heartbeat")

    async def claim_job(self) -> ClaimedJob | None:
        response = await self._client.post("/api/v1/workers/me/jobs/claim")
        if response.status_code == httpx.codes.NO_CONTENT:
            return None
        await _raise_for_worker_operation_response(response, operation="claim_job")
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

    async def renew_attempt_lease(
        self,
        *,
        attempt_id: uuid.UUID,
        lease_token: str,
        lease_extension_seconds: int | None,
        payload: dict[str, Any],
    ) -> None:
        response = await self._client.post(
            f"/api/v1/job-attempts/{attempt_id}/renew-lease",
            headers={"X-Lease-Token": lease_token},
            json={
                "lease_extension_seconds": lease_extension_seconds,
                "payload": payload,
            },
        )
        await _raise_for_lease_bound_response(response)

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
        await _raise_for_lease_bound_response(response)

    async def fail_attempt(
        self,
        *,
        attempt_id: uuid.UUID,
        lease_token: str,
        error_code: str,
        error_message: str,
        retryable: bool,
        result: dict[str, Any] | None = None,
    ) -> None:
        response = await self._client.post(
            f"/api/v1/job-attempts/{attempt_id}/fail",
            headers={"X-Lease-Token": lease_token},
            json={
                "error_code": error_code,
                "error_message": error_message,
                "retryable": retryable,
                "result": result,
            },
        )
        await _raise_for_lease_bound_response(response)

    async def list_input_artifacts(
        self,
        *,
        attempt_id: uuid.UUID,
        lease_token: str,
    ) -> list[RemoteArtifact]:
        response = await self._client.get(
            f"/api/v1/job-attempts/{attempt_id}/artifacts/input",
            headers={"X-Lease-Token": lease_token},
        )
        await _raise_for_lease_bound_response(response)
        payload = response.json()
        return [_to_remote_artifact(item) for item in payload]

    async def download_input_artifact(
        self,
        *,
        attempt_id: uuid.UUID,
        artifact_id: uuid.UUID,
        lease_token: str,
        destination_path: Path,
    ) -> None:
        response = await self._client.get(
            f"/api/v1/job-attempts/{attempt_id}/artifacts/{artifact_id}/download",
            headers={"X-Lease-Token": lease_token},
        )
        await _raise_for_lease_bound_response(response)
        destination_path.parent.mkdir(parents=True, exist_ok=True)
        with destination_path.open("wb") as output:
            async for chunk in response.aiter_bytes():
                output.write(chunk)

    async def upload_output_artifact(
        self,
        *,
        attempt_id: uuid.UUID,
        lease_token: str,
        logical_path: str,
        file_path: Path,
        content_type: str = "application/octet-stream",
        idempotency_key: str | None = None,
    ) -> RemoteArtifact:
        with file_path.open("rb") as file_stream:
            response = await self._client.post(
                f"/api/v1/job-attempts/{attempt_id}/artifacts/output",
                headers={
                    "X-Lease-Token": lease_token,
                    **({} if idempotency_key is None else {"Idempotency-Key": idempotency_key}),
                },
                files={
                    "logical_path": (None, logical_path),
                    "upload": (file_path.name, file_stream, content_type),
                },
            )
        await _raise_for_lease_bound_response(response)
        return _to_remote_artifact(response.json())


async def _raise_for_lease_bound_response(response: httpx.Response) -> None:
    if response.status_code in {httpx.codes.FORBIDDEN, httpx.codes.CONFLICT}:
        detail = ""
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if isinstance(payload, dict):
            detail = str(payload.get("detail", "lease no longer owned"))
        raise LeaseLostError(detail or "lease no longer owned")
    response.raise_for_status()


async def _raise_for_worker_operation_response(
    response: httpx.Response,
    *,
    operation: str,
) -> None:
    if response.status_code in {httpx.codes.UNAUTHORIZED, httpx.codes.FORBIDDEN}:
        raise WorkerAuthenticationError(f"{operation} authentication failed")
    if response.status_code == httpx.codes.CONFLICT:
        raise WorkerClaimConflictError(_response_detail(response) or "worker operation conflicted")
    if response.status_code in {
        httpx.codes.REQUEST_TIMEOUT,
        httpx.codes.TOO_MANY_REQUESTS,
        httpx.codes.BAD_GATEWAY,
        httpx.codes.SERVICE_UNAVAILABLE,
        httpx.codes.GATEWAY_TIMEOUT,
    }:
        raise WorkerTransientError(
            _response_detail(response) or "worker operation failed transiently"
        )
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        if response.status_code >= 500:
            raise WorkerTransientError(_response_detail(response) or str(exc)) from exc
        raise


def _response_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return ""
    if isinstance(payload, dict):
        detail = payload.get("detail", "")
        return str(detail)
    return ""


def _to_remote_artifact(payload: dict[str, Any]) -> RemoteArtifact:
    return RemoteArtifact(
        artifact_id=uuid.UUID(payload["artifact_id"]),
        job_id=uuid.UUID(payload["job_id"]),
        attempt_id=None if payload["attempt_id"] is None else uuid.UUID(payload["attempt_id"]),
        role=str(payload["role"]),
        logical_path=str(payload["logical_path"]),
        content_type=str(payload["content_type"]),
        size_bytes=int(payload["size_bytes"]),
        sha256=str(payload["sha256"]),
        created_at=datetime.fromisoformat(payload["created_at"]),
    )
