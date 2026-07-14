from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, cast

import pytest

from personal_ai_os.settings import Settings
from personal_ai_os.worker.client import ClaimedJob
from personal_ai_os.worker.errors import JobExecutionError
from personal_ai_os.worker.handlers import EchoJobHandler
from personal_ai_os.worker.runtime import WorkerRuntime


@dataclass
class FakeApiClient:
    claimed_job: ClaimedJob | None = None
    worker_heartbeats: list[dict[str, Any]] = field(default_factory=list)
    attempt_heartbeats: list[dict[str, Any]] = field(default_factory=list)
    completed_attempts: list[dict[str, Any]] = field(default_factory=list)
    failed_attempts: list[dict[str, Any]] = field(default_factory=list)
    closed: bool = False

    async def close(self) -> None:
        self.closed = True

    async def send_worker_heartbeat(self, payload: dict[str, Any]) -> None:
        self.worker_heartbeats.append(payload)

    async def claim_job(self) -> ClaimedJob | None:
        job = self.claimed_job
        self.claimed_job = None
        return job

    async def heartbeat_attempt(
        self,
        *,
        attempt_id: uuid.UUID,
        lease_token: str,
        lease_extension_seconds: int | None,
        payload: dict[str, Any],
    ) -> None:
        self.attempt_heartbeats.append(
            {
                "attempt_id": attempt_id,
                "lease_token": lease_token,
                "lease_extension_seconds": lease_extension_seconds,
                "payload": payload,
            }
        )

    async def complete_attempt(
        self,
        *,
        attempt_id: uuid.UUID,
        lease_token: str,
        result: dict[str, Any],
    ) -> None:
        self.completed_attempts.append(
            {
                "attempt_id": attempt_id,
                "lease_token": lease_token,
                "result": result,
            }
        )

    async def fail_attempt(
        self,
        *,
        attempt_id: uuid.UUID,
        lease_token: str,
        error_code: str,
        error_message: str,
        retryable: bool,
    ) -> None:
        self.failed_attempts.append(
            {
                "attempt_id": attempt_id,
                "lease_token": lease_token,
                "error_code": error_code,
                "error_message": error_message,
                "retryable": retryable,
            }
        )


class InvalidPayloadHandler:
    async def execute(self, payload: dict[str, Any], worker_id: str) -> dict[str, Any]:
        raise JobExecutionError(
            error_code="INVALID_ECHO_PAYLOAD",
            error_message="echo payload must include a string message",
            retryable=False,
        )


async def test_echo_job_handler_returns_expected_result() -> None:
    handler = EchoJobHandler(executed_at_provider=lambda: datetime(2026, 7, 14, tzinfo=UTC))

    result = await handler.execute({"message": "merhaba"}, "worker-123")

    assert result == {
        "message": "merhaba",
        "worker_id": "worker-123",
        "executed_at": "2026-07-14T00:00:00+00:00",
    }


async def test_echo_job_handler_rejects_invalid_payload() -> None:
    handler = EchoJobHandler()

    with pytest.raises(JobExecutionError) as exc_info:
        await handler.execute({"message": 123}, "worker-123")

    assert exc_info.value.error_code == "INVALID_ECHO_PAYLOAD"
    assert exc_info.value.retryable is False


async def test_worker_runtime_run_once_returns_false_when_no_job(settings: Settings) -> None:
    api_client = FakeApiClient()
    runtime = WorkerRuntime(settings=settings, api_client=cast(Any, api_client))

    processed = await runtime.run_once()

    assert processed is False
    assert api_client.completed_attempts == []
    assert api_client.failed_attempts == []


async def test_worker_runtime_fails_unsupported_job_type(settings: Settings) -> None:
    attempt_id = uuid.uuid4()
    api_client = FakeApiClient(
        claimed_job=ClaimedJob(
            job_id=uuid.uuid4(),
            attempt_id=attempt_id,
            job_type="python_script_job",
            payload={"message": "merhaba"},
            lease_token="lease-token",
            lease_expires_at=datetime.now(UTC),
            attempt_number=1,
        )
    )
    runtime = WorkerRuntime(settings=settings, api_client=cast(Any, api_client))

    processed = await runtime.run_once()

    assert processed is True
    assert api_client.completed_attempts == []
    assert len(api_client.failed_attempts) == 1
    assert api_client.failed_attempts[0]["attempt_id"] == attempt_id
    assert api_client.failed_attempts[0]["error_code"] == "UNSUPPORTED_JOB_TYPE"
    assert api_client.failed_attempts[0]["retryable"] is False


def test_worker_runtime_builds_expected_heartbeat_payload(settings: Settings) -> None:
    runtime = WorkerRuntime(settings=settings, api_client=cast(Any, FakeApiClient()))

    payload = runtime.build_worker_heartbeat_payload()

    assert payload == {
        "status": "idle",
        "active_attempt_id": None,
        "supported_job_types": ["echo"],
    }


async def test_worker_runtime_lease_renewal_calls_attempt_heartbeat(settings: Settings) -> None:
    claimed_job = ClaimedJob(
        job_id=uuid.uuid4(),
        attempt_id=uuid.uuid4(),
        job_type="echo",
        payload={"message": "merhaba"},
        lease_token="lease-token",
        lease_expires_at=datetime.now(UTC),
        attempt_number=1,
    )
    api_client = FakeApiClient()
    runtime = WorkerRuntime(settings=settings, api_client=cast(Any, api_client))

    async def fast_sleep(_: float) -> None:
        await asyncio.sleep(0)

    runtime._sleep = fast_sleep
    lease_task = asyncio.create_task(runtime._lease_renewal_loop(claimed_job))

    while not api_client.attempt_heartbeats:
        await asyncio.sleep(0)

    lease_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await lease_task

    assert len(api_client.attempt_heartbeats) == 1
    assert api_client.attempt_heartbeats[0]["attempt_id"] == claimed_job.attempt_id
    assert api_client.attempt_heartbeats[0]["lease_extension_seconds"] == settings.job_lease_seconds
    assert api_client.attempt_heartbeats[0]["payload"] == {"status": "running"}


async def test_worker_runtime_handles_job_execution_error(settings: Settings) -> None:
    attempt_id = uuid.uuid4()
    api_client = FakeApiClient(
        claimed_job=ClaimedJob(
            job_id=uuid.uuid4(),
            attempt_id=attempt_id,
            job_type="echo",
            payload={"message": 123},
            lease_token="lease-token",
            lease_expires_at=datetime.now(UTC),
            attempt_number=1,
        )
    )
    runtime = WorkerRuntime(
        settings=settings,
        api_client=cast(Any, api_client),
        handlers={"echo": InvalidPayloadHandler()},
    )

    processed = await runtime.run_once()

    assert processed is True
    assert api_client.completed_attempts == []
    assert len(api_client.failed_attempts) == 1
    assert api_client.failed_attempts[0]["attempt_id"] == attempt_id
    assert api_client.failed_attempts[0]["error_code"] == "INVALID_ECHO_PAYLOAD"
