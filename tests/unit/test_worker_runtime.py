from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, cast

import pytest

from personal_ai_os.settings import Settings
from personal_ai_os.worker.client import ClaimedJob
from personal_ai_os.worker.errors import (
    JobExecutionError,
    LeaseLostError,
    WorkerAuthenticationError,
    WorkerClaimConflictError,
    WorkerTransientError,
)
from personal_ai_os.worker.handlers import EchoJobHandler
from personal_ai_os.worker.runtime import ActiveAttempt, WorkerRuntime


@dataclass
class FakeApiClient:
    claimed_jobs: list[ClaimedJob | None] = field(default_factory=list)
    worker_heartbeats: list[dict[str, Any]] = field(default_factory=list)
    renewed_attempts: list[dict[str, Any]] = field(default_factory=list)
    completed_attempts: list[dict[str, Any]] = field(default_factory=list)
    failed_attempts: list[dict[str, Any]] = field(default_factory=list)
    heartbeat_errors: list[Exception] = field(default_factory=list)
    closed: bool = False
    claim_calls: int = 0
    lease_lost_on_renew: bool = False
    lease_lost_on_complete: bool = False
    claim_error: Exception | None = None
    heartbeat_blocker: asyncio.Event | None = None

    async def close(self) -> None:
        self.closed = True

    async def send_worker_heartbeat(self, payload: dict[str, Any]) -> None:
        if self.heartbeat_blocker is not None:
            await self.heartbeat_blocker.wait()
        if self.heartbeat_errors:
            raise self.heartbeat_errors.pop(0)
        self.worker_heartbeats.append(payload)

    async def claim_job(self) -> ClaimedJob | None:
        self.claim_calls += 1
        if self.claim_error is not None:
            raise self.claim_error
        if not self.claimed_jobs:
            return None
        return self.claimed_jobs.pop(0)

    async def renew_attempt_lease(
        self,
        *,
        attempt_id: uuid.UUID,
        lease_token: str,
        lease_extension_seconds: int | None,
        payload: dict[str, Any],
    ) -> None:
        if self.lease_lost_on_renew:
            raise LeaseLostError("lease expired")
        self.renewed_attempts.append(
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
        if self.lease_lost_on_complete:
            raise LeaseLostError("lease expired")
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
        result: dict[str, Any] | None = None,
    ) -> None:
        self.failed_attempts.append(
            {
                "attempt_id": attempt_id,
                "lease_token": lease_token,
                "error_code": error_code,
                "error_message": error_message,
                "retryable": retryable,
                "result": result,
            }
        )


class InvalidPayloadHandler:
    async def execute(
        self,
        claimed_job: ClaimedJob,
        worker_id: str,
        cancellation_event: asyncio.Event,
    ) -> dict[str, Any]:
        del claimed_job, worker_id, cancellation_event
        raise JobExecutionError(
            error_code="INVALID_ECHO_PAYLOAD",
            error_message="echo payload must include a string message",
            retryable=False,
        )


class SlowHandler:
    def __init__(self, delay_seconds: float = 0.05) -> None:
        self._delay_seconds = delay_seconds

    async def execute(
        self,
        claimed_job: ClaimedJob,
        worker_id: str,
        cancellation_event: asyncio.Event,
    ) -> dict[str, Any]:
        del cancellation_event
        await asyncio.sleep(self._delay_seconds)
        return {
            "message": claimed_job.payload["message"],
            "worker_id": worker_id,
            "executed_at": datetime.now(UTC).isoformat(),
        }


class FlakyPrepareHandler:
    def __init__(self) -> None:
        self.prepare_calls = 0
        self.execute_calls = 0

    @property
    def effective_capabilities(self) -> list[str]:
        return ["python_script_v1"] if self.prepare_calls >= 2 else []

    async def prepare(self) -> bool:
        self.prepare_calls += 1
        return self.prepare_calls >= 2

    async def execute(
        self,
        claimed_job: ClaimedJob,
        worker_id: str,
        cancellation_event: asyncio.Event,
    ) -> dict[str, Any]:
        del cancellation_event
        self.execute_calls += 1
        return {
            "job_type": claimed_job.job_type,
            "worker_id": worker_id,
        }


async def test_echo_job_handler_returns_expected_result() -> None:
    handler = EchoJobHandler(executed_at_provider=lambda: datetime(2026, 7, 14, tzinfo=UTC))

    result = await handler.execute(
        ClaimedJob(
            job_id=uuid.uuid4(),
            attempt_id=uuid.uuid4(),
            job_type="echo",
            payload={"message": "merhaba"},
            lease_token="lease-token",
            lease_expires_at=datetime.now(UTC),
            attempt_number=1,
        ),
        "worker-123",
        asyncio.Event(),
    )

    assert result == {
        "message": "merhaba",
        "worker_id": "worker-123",
        "executed_at": "2026-07-14T00:00:00+00:00",
    }


async def test_echo_job_handler_rejects_invalid_payload() -> None:
    handler = EchoJobHandler()

    with pytest.raises(JobExecutionError) as exc_info:
        await handler.execute(
            ClaimedJob(
                job_id=uuid.uuid4(),
                attempt_id=uuid.uuid4(),
                job_type="echo",
                payload={"message": 123},
                lease_token="lease-token",
                lease_expires_at=datetime.now(UTC),
                attempt_number=1,
            ),
            "worker-123",
            asyncio.Event(),
        )

    assert exc_info.value.error_code == "INVALID_ECHO_PAYLOAD"
    assert exc_info.value.retryable is False


async def test_worker_runtime_run_once_returns_false_when_no_job(settings: Settings) -> None:
    api_client = FakeApiClient()
    runtime = WorkerRuntime(settings=settings, api_client=cast(Any, api_client))

    processed = await runtime.run_once()

    assert processed is False
    assert len(api_client.worker_heartbeats) == 1
    assert api_client.completed_attempts == []
    assert api_client.failed_attempts == []


async def test_worker_runtime_fails_unsupported_job_type(settings: Settings) -> None:
    attempt_id = uuid.uuid4()
    api_client = FakeApiClient(
        claimed_jobs=[
            ClaimedJob(
                job_id=uuid.uuid4(),
                attempt_id=attempt_id,
                job_type="python_script_job",
                payload={"message": "merhaba"},
                lease_token="lease-token",
                lease_expires_at=datetime.now(UTC),
                attempt_number=1,
            )
        ]
    )
    runtime = WorkerRuntime(settings=settings, api_client=cast(Any, api_client))

    processed = await runtime.run_once()

    assert processed is True
    assert len(api_client.worker_heartbeats) == 1
    assert api_client.completed_attempts == []
    assert len(api_client.failed_attempts) == 1
    assert api_client.failed_attempts[0]["attempt_id"] == attempt_id
    assert api_client.failed_attempts[0]["error_code"] == "UNSUPPORTED_JOB_TYPE"
    assert api_client.failed_attempts[0]["retryable"] is False


async def test_worker_runtime_retries_optional_handler_preparation_until_available(
    settings: Settings,
) -> None:
    attempt_id = uuid.uuid4()
    handler = FlakyPrepareHandler()
    api_client = FakeApiClient(
        claimed_jobs=[
            None,
            ClaimedJob(
                job_id=uuid.uuid4(),
                attempt_id=attempt_id,
                job_type="python_script",
                payload={"message": "merhaba"},
                lease_token="lease-token",
                lease_expires_at=datetime.now(UTC),
                attempt_number=1,
            ),
        ]
    )
    runtime = WorkerRuntime(
        settings=settings,
        api_client=cast(Any, api_client),
        handlers={"echo": EchoJobHandler(), "python_script": handler},
    )

    first_processed = await runtime.run_once()
    first_payload = runtime.build_worker_heartbeat_payload()
    second_processed = await runtime.run_once()
    second_payload = runtime.build_worker_heartbeat_payload()

    assert first_processed is False
    assert second_processed is True
    assert handler.prepare_calls == 2
    assert handler.execute_calls == 1
    assert first_payload["supported_job_types"] == ["echo"]
    assert first_payload["effective_capabilities"] == []
    assert second_payload["supported_job_types"] == ["echo", "python_script"]
    assert second_payload["effective_capabilities"] == ["python_script_v1"]
    assert api_client.completed_attempts[0]["attempt_id"] == attempt_id


async def test_worker_runtime_builds_expected_heartbeat_payload(settings: Settings) -> None:
    runtime = WorkerRuntime(
        settings=settings,
        api_client=cast(Any, FakeApiClient()),
        handlers={"echo": EchoJobHandler()},
    )
    await runtime._prepare_handlers()

    payload = runtime.build_worker_heartbeat_payload()

    assert payload == {
        "status": "idle",
        "active_attempt_id": None,
        "supported_job_types": ["echo"],
        "effective_capabilities": [],
    }


async def test_worker_runtime_lease_renewal_calls_attempt_renew(settings: Settings) -> None:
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
    active_attempt = ActiveAttempt(
        attempt_id=claimed_job.attempt_id,
        lease_token=claimed_job.lease_token,
        job_type=claimed_job.job_type,
    )
    lease_task = asyncio.create_task(
        runtime._lease_renewal_loop(claimed_job, active_attempt, asyncio.Event())
    )

    while not api_client.renewed_attempts:
        await asyncio.sleep(0)

    lease_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await lease_task

    assert len(api_client.renewed_attempts) == 1
    assert api_client.renewed_attempts[0]["attempt_id"] == claimed_job.attempt_id
    assert api_client.renewed_attempts[0]["lease_extension_seconds"] == settings.job_lease_seconds
    assert api_client.renewed_attempts[0]["payload"] == {"status": "running"}


async def test_worker_runtime_handles_job_execution_error(settings: Settings) -> None:
    attempt_id = uuid.uuid4()
    api_client = FakeApiClient(
        claimed_jobs=[
            ClaimedJob(
                job_id=uuid.uuid4(),
                attempt_id=attempt_id,
                job_type="echo",
                payload={"message": 123},
                lease_token="lease-token",
                lease_expires_at=datetime.now(UTC),
                attempt_number=1,
            )
        ]
    )
    runtime = WorkerRuntime(
        settings=settings,
        api_client=cast(Any, api_client),
        handlers={"echo": InvalidPayloadHandler()},
    )

    processed = await runtime.run_once()

    assert processed is True
    assert len(api_client.worker_heartbeats) == 1
    assert api_client.completed_attempts == []
    assert len(api_client.failed_attempts) == 1
    assert api_client.failed_attempts[0]["attempt_id"] == attempt_id
    assert api_client.failed_attempts[0]["error_code"] == "INVALID_ECHO_PAYLOAD"


def test_worker_runtime_uses_configured_jitter(settings: Settings) -> None:
    calls: list[tuple[float, float]] = []

    def fake_uniform(minimum: float, maximum: float) -> float:
        calls.append((minimum, maximum))
        return 4.25

    runtime = WorkerRuntime(
        settings=settings,
        api_client=cast(Any, FakeApiClient()),
        random_uniform=fake_uniform,
    )

    interval = runtime.next_claim_poll_interval_seconds()

    assert interval == 4.25
    assert calls == [
        (settings.worker_claim_min_interval_seconds, settings.worker_claim_max_interval_seconds)
    ]


async def test_worker_runtime_does_not_submit_completion_after_lease_loss(
    settings: Settings,
) -> None:
    attempt_id = uuid.uuid4()
    api_client = FakeApiClient(
        claimed_jobs=[
            ClaimedJob(
                job_id=uuid.uuid4(),
                attempt_id=attempt_id,
                job_type="echo",
                payload={"message": "merhaba"},
                lease_token="lease-token",
                lease_expires_at=datetime.now(UTC),
                attempt_number=1,
            )
        ],
        lease_lost_on_renew=True,
    )
    runtime = WorkerRuntime(
        settings=settings.model_copy(update={"job_lease_renew_interval_seconds": 0}),
        api_client=cast(Any, api_client),
        handlers={"echo": SlowHandler()},
    )

    processed = await runtime.run_once()

    assert processed is True
    assert len(api_client.worker_heartbeats) == 1
    assert api_client.renewed_attempts == []
    assert api_client.completed_attempts == []
    assert api_client.failed_attempts == []


async def test_worker_runtime_graceful_shutdown_stops_new_claims(settings: Settings) -> None:
    api_client = FakeApiClient()
    runtime = WorkerRuntime(settings=settings, api_client=cast(Any, api_client))
    runtime.request_shutdown()

    processed = await runtime.run_once()

    assert processed is False
    assert api_client.claim_calls == 0


async def test_worker_runtime_shutdown_does_not_complete_running_job(
    settings: Settings,
) -> None:
    attempt_id = uuid.uuid4()
    api_client = FakeApiClient(
        claimed_jobs=[
            ClaimedJob(
                job_id=uuid.uuid4(),
                attempt_id=attempt_id,
                job_type="echo",
                payload={"message": "merhaba"},
                lease_token="lease-token",
                lease_expires_at=datetime.now(UTC),
                attempt_number=1,
            )
        ]
    )
    runtime = WorkerRuntime(
        settings=settings.model_copy(update={"job_lease_renew_interval_seconds": 0}),
        api_client=cast(Any, api_client),
        handlers={"echo": SlowHandler()},
    )

    execution_task = asyncio.create_task(runtime.run_once())
    await asyncio.sleep(0.01)
    runtime.request_shutdown()
    processed = await execution_task

    assert processed is True
    assert api_client.completed_attempts == []
    assert api_client.failed_attempts == []
    assert api_client.claim_calls == 1


async def test_worker_runtime_waits_for_heartbeat_before_claim(settings: Settings) -> None:
    api_client = FakeApiClient()
    runtime = WorkerRuntime(settings=settings, api_client=cast(Any, api_client))

    processed = await runtime.run_once()

    assert processed is False
    assert len(api_client.worker_heartbeats) == 1
    assert api_client.claim_calls == 1
    assert runtime._heartbeat_ready.is_set() is True


async def test_worker_runtime_open_heartbeat_gate_skips_duplicate_initial_heartbeat(
    settings: Settings,
) -> None:
    api_client = FakeApiClient()
    runtime = WorkerRuntime(settings=settings, api_client=cast(Any, api_client))
    runtime._heartbeat_ready.set()
    runtime._heartbeat_success_count = 1

    processed = await runtime.run_once()

    assert processed is False
    assert api_client.claim_calls == 1
    assert api_client.worker_heartbeats == []


async def test_worker_runtime_concurrent_initial_heartbeat_attempts_are_serialized(
    settings: Settings,
) -> None:
    blocker = asyncio.Event()
    api_client = FakeApiClient(heartbeat_blocker=blocker)
    runtime = WorkerRuntime(settings=settings, api_client=cast(Any, api_client))

    first_task = asyncio.create_task(runtime._ensure_initial_heartbeat())
    second_task = asyncio.create_task(runtime._ensure_initial_heartbeat())
    await asyncio.sleep(0)

    assert runtime._heartbeat_attempt_count == 1
    assert len(api_client.worker_heartbeats) == 0

    blocker.set()
    await asyncio.gather(first_task, second_task)

    assert runtime._heartbeat_success_count == 1
    assert runtime._heartbeat_ready.is_set() is True
    assert len(api_client.worker_heartbeats) == 1


async def test_worker_runtime_initial_heartbeat_failure_does_not_hang_forever(
    settings: Settings,
) -> None:
    api_client = FakeApiClient(
        heartbeat_errors=[WorkerTransientError("temporary heartbeat failure")]
    )
    runtime = WorkerRuntime(settings=settings, api_client=cast(Any, api_client))

    with pytest.raises(WorkerTransientError):
        await asyncio.wait_for(runtime.run_once(), timeout=1)

    assert runtime._heartbeat_ready.is_set() is False
    assert api_client.claim_calls == 0


async def test_worker_runtime_heartbeat_loop_retries_after_transient_error(
    settings: Settings,
) -> None:
    api_client = FakeApiClient(
        heartbeat_errors=[WorkerTransientError("temporary heartbeat failure")]
    )
    runtime = WorkerRuntime(
        settings=settings.model_copy(update={"worker_heartbeat_interval_seconds": 0}),
        api_client=cast(Any, api_client),
        handlers={"echo": EchoJobHandler()},
        random_uniform=lambda _min, _max: 4.0,
    )
    sleep_calls: list[float] = []

    async def fake_sleep(timeout: float) -> None:
        sleep_calls.append(timeout)
        if len(sleep_calls) >= 2:
            runtime.request_shutdown()
        await asyncio.sleep(0)

    runtime._sleep_until_shutdown = fake_sleep  # type: ignore[method-assign]

    await runtime._worker_heartbeat_loop()

    assert runtime._heartbeat_success_count >= 1
    assert runtime._heartbeat_ready.is_set() is True
    assert len(api_client.worker_heartbeats) >= 1
    assert sleep_calls[0] == 8.0
    assert 0 in sleep_calls


async def test_worker_runtime_heartbeat_loop_retries_after_unexpected_error(
    settings: Settings,
) -> None:
    api_client = FakeApiClient(heartbeat_errors=[RuntimeError("boom")])
    runtime = WorkerRuntime(
        settings=settings.model_copy(update={"worker_heartbeat_interval_seconds": 0}),
        api_client=cast(Any, api_client),
        handlers={"echo": EchoJobHandler()},
        random_uniform=lambda _min, _max: 5.0,
    )
    sleep_calls: list[float] = []

    async def fake_sleep(timeout: float) -> None:
        sleep_calls.append(timeout)
        if len(sleep_calls) >= 2:
            runtime.request_shutdown()
        await asyncio.sleep(0)

    runtime._sleep_until_shutdown = fake_sleep  # type: ignore[method-assign]

    await runtime._worker_heartbeat_loop()

    assert runtime._heartbeat_success_count >= 1
    assert runtime._heartbeat_ready.is_set() is True
    assert len(api_client.worker_heartbeats) >= 1
    assert sleep_calls[0] == 10.0
    assert 0 in sleep_calls


async def test_worker_runtime_claim_conflict_is_non_fatal(settings: Settings) -> None:
    api_client = FakeApiClient(claim_error=WorkerClaimConflictError("busy"))
    sleeps: list[float] = []
    runtime = WorkerRuntime(
        settings=settings,
        api_client=cast(Any, api_client),
        random_uniform=lambda _min, _max: 4.0,
    )
    runtime._heartbeat_ready.set()

    async def fake_sleep(timeout: float) -> None:
        sleeps.append(timeout)

    runtime._sleep_until_shutdown = fake_sleep  # type: ignore[method-assign]

    processed = await runtime.run_once()

    assert processed is False
    assert api_client.worker_heartbeats == []
    assert api_client.claim_calls == 1
    assert sleeps == [4.0]
    assert runtime._running is True


async def test_worker_runtime_transient_claim_failure_uses_bounded_backoff(
    settings: Settings,
) -> None:
    api_client = FakeApiClient(claim_error=WorkerTransientError("temporary"))
    sleeps: list[float] = []
    runtime = WorkerRuntime(
        settings=settings,
        api_client=cast(Any, api_client),
        random_uniform=lambda _min, _max: 8.0,
    )
    runtime._heartbeat_ready.set()

    async def fake_sleep(timeout: float) -> None:
        sleeps.append(timeout)

    runtime._sleep_until_shutdown = fake_sleep  # type: ignore[method-assign]

    processed = await runtime.run_once()

    assert processed is False
    assert api_client.worker_heartbeats == []
    assert api_client.claim_calls == 1
    assert sleeps == [15.0]
    assert runtime._running is True


async def test_worker_runtime_authentication_failure_remains_fatal(
    settings: Settings,
) -> None:
    api_client = FakeApiClient(
        claim_error=WorkerAuthenticationError("claim_job authentication failed")
    )
    runtime = WorkerRuntime(settings=settings, api_client=cast(Any, api_client))
    runtime._heartbeat_ready.set()

    with pytest.raises(WorkerAuthenticationError):
        await runtime.run_once()

    assert api_client.worker_heartbeats == []
    assert runtime._running is False
