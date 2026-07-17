from __future__ import annotations

import asyncio
import os
import uuid
from datetime import UTC, datetime

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from personal_ai_os.api.app import create_app
from personal_ai_os.application.services.jobs import JobLeasingService
from personal_ai_os.domain.jobs.types import JobAttemptState, JobState
from personal_ai_os.domain.workers.types import WorkerState
from personal_ai_os.persistence.db import DatabaseSessionFactory
from personal_ai_os.persistence.models.audit import AuditEvent
from personal_ai_os.persistence.models.jobs import Job, JobAttempt
from personal_ai_os.persistence.models.tools import ToolActiveVersion, ToolDefinition
from personal_ai_os.persistence.models.workers import Worker, WorkerCredential, WorkerHeartbeat
from personal_ai_os.settings import Settings
from personal_ai_os.worker.client import CoreApiClient
from personal_ai_os.worker.handlers import EchoJobHandler
from personal_ai_os.worker.runtime import WorkerRuntime


class BlockingEchoJobHandler:
    def __init__(
        self,
        *,
        started: asyncio.Event,
        release: asyncio.Event,
        delegate: EchoJobHandler | None = None,
    ) -> None:
        self._started = started
        self._release = release
        self._delegate = delegate or EchoJobHandler()

    async def execute(
        self,
        claimed_job,
        worker_id: str,
        cancellation_event: asyncio.Event,
    ) -> dict[str, object]:
        self._started.set()
        await self._release.wait()
        return await self._delegate.execute(claimed_job, worker_id, cancellation_event)


async def test_worker_runtime_executes_echo_job_and_completes_it(settings: Settings) -> None:
    await _clear_worker_agent_tables(settings)
    await _set_echo_tool_enabled(settings, enabled=True)
    app = create_app()

    async with _client(app) as admin_client:
        worker_id, credential = await _enroll_approve_online_worker(admin_client, settings)
        job_id = await _create_job(
            admin_client,
            settings,
            payload={"message": "merhaba"},
        )

    runtime_settings = settings.model_copy(
        update={
            "worker_id": str(worker_id),
            "worker_bearer_token": credential,
            "worker_claim_min_interval_seconds": 0,
            "worker_claim_max_interval_seconds": 0,
            "job_lease_renew_interval_seconds": 20,
        }
    )

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Authorization": f"Bearer {credential}"},
    ) as http_client:
        runtime = WorkerRuntime(
            settings=runtime_settings,
            api_client=CoreApiClient(
                base_url="http://testserver",
                worker_id=str(worker_id),
                worker_bearer_token=credential,
                http_client=http_client,
            ),
        )
        processed = await runtime.run_once()

    assert processed is True

    job = await _get_job(settings, job_id)
    worker = await _get_worker(settings, worker_id)
    attempt = await _get_latest_attempt_for_job(settings, job_id)
    assert job is not None
    assert worker is not None
    assert attempt is not None
    assert job.state is JobState.COMPLETED
    assert attempt.state is JobAttemptState.COMPLETED
    assert worker.state is WorkerState.ONLINE
    assert job.result is not None
    assert job.result["message"] == "merhaba"
    assert job.result["worker_id"] == str(worker_id)
    assert isinstance(job.result["executed_at"], str)
    executed_at = datetime.fromisoformat(job.result["executed_at"])
    assert executed_at.tzinfo is not None


async def test_worker_runtime_marks_invalid_echo_payload_failed(settings: Settings) -> None:
    await _clear_worker_agent_tables(settings)
    await _set_echo_tool_enabled(settings, enabled=True)
    app = create_app()

    async with _client(app) as admin_client:
        worker_id, credential = await _enroll_approve_online_worker(admin_client, settings)
        job_id = await _create_job(
            admin_client,
            settings,
            payload={"message": 123},
        )

    runtime_settings = settings.model_copy(
        update={
            "worker_id": str(worker_id),
            "worker_bearer_token": credential,
            "worker_claim_min_interval_seconds": 0,
            "worker_claim_max_interval_seconds": 0,
        }
    )

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Authorization": f"Bearer {credential}"},
    ) as http_client:
        runtime = WorkerRuntime(
            settings=runtime_settings,
            api_client=CoreApiClient(
                base_url="http://testserver",
                worker_id=str(worker_id),
                worker_bearer_token=credential,
                http_client=http_client,
            ),
        )
        processed = await runtime.run_once()

    assert processed is True

    job = await _get_job(settings, job_id)
    attempt = await _get_latest_attempt_for_job(settings, job_id)
    worker = await _get_worker(settings, worker_id)
    assert job is not None
    assert attempt is not None
    assert worker is not None
    assert job.state is JobState.FAILED
    assert attempt.state is JobAttemptState.FAILED
    assert attempt.error_code == "INVALID_ECHO_PAYLOAD"
    assert worker.state is WorkerState.ONLINE


async def test_worker_runtime_renews_lease_and_reports_busy_then_online(settings: Settings) -> None:
    await _clear_worker_agent_tables(settings)
    await _set_echo_tool_enabled(settings, enabled=True)
    app = create_app()

    async with _client(app) as admin_client:
        worker_id, credential = await _enroll_approve_online_worker(admin_client, settings)
        job_id = await _create_job(
            admin_client,
            settings,
            payload={"message": "merhaba"},
        )

    runtime_settings = settings.model_copy(
        update={
            "worker_id": str(worker_id),
            "worker_bearer_token": credential,
            "job_lease_seconds": 5,
            "job_lease_renew_interval_seconds": 0,
        }
    )
    started = asyncio.Event()
    release = asyncio.Event()

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Authorization": f"Bearer {credential}"},
    ) as http_client:
        runtime = WorkerRuntime(
            settings=runtime_settings,
            api_client=CoreApiClient(
                base_url="http://testserver",
                worker_id=str(worker_id),
                worker_bearer_token=credential,
                http_client=http_client,
            ),
            handlers={
                "echo": BlockingEchoJobHandler(
                    started=started,
                    release=release,
                    delegate=EchoJobHandler(delay_seconds=0.05),
                )
            },
        )
        execution_task = asyncio.create_task(runtime.run_once())
        await asyncio.wait_for(started.wait(), timeout=1)
        running_worker = await _wait_for_worker_state(
            settings,
            worker_id,
            WorkerState.BUSY,
            timeout=1,
        )
        assert running_worker.state is WorkerState.BUSY
        release.set()
        processed = await asyncio.wait_for(execution_task, timeout=2)

    assert processed is True

    attempt = await _get_latest_attempt_for_job(settings, job_id)
    job = await _get_job(settings, job_id)
    worker = await _wait_for_worker_state(settings, worker_id, WorkerState.ONLINE, timeout=1)
    audit_events = await _get_audit_events(settings)
    assert attempt is not None
    assert job is not None
    assert worker is not None
    assert worker.state is WorkerState.ONLINE
    assert attempt.state is JobAttemptState.COMPLETED
    assert job.state is JobState.COMPLETED
    assert any(event.event_type == "job_attempt.lease_renewed" for event in audit_events)
    assert any(event.event_type == "job.completed" for event in audit_events)


async def test_real_failover_between_two_workers_rejects_stale_result(settings: Settings) -> None:
    await _clear_worker_agent_tables(settings)
    await _set_echo_tool_enabled(settings, enabled=True)
    previous_job_lease_seconds = os.environ.get("JOB_LEASE_SECONDS")
    os.environ["JOB_LEASE_SECONDS"] = "1"
    try:
        app = create_app()
    finally:
        if previous_job_lease_seconds is None:
            os.environ.pop("JOB_LEASE_SECONDS", None)
        else:
            os.environ["JOB_LEASE_SECONDS"] = previous_job_lease_seconds

    async with _client(app) as admin_client:
        worker_a_id, worker_a_credential = await _enroll_approve_online_worker(
            admin_client,
            settings,
            display_name="worker-a",
        )
        worker_b_id, worker_b_credential = await _enroll_approve_online_worker(
            admin_client,
            settings,
            display_name="worker-b",
        )
        job_id = await _create_job(
            admin_client,
            settings,
            payload={"message": "failover"},
            max_attempts=2,
        )

    async with (
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
            headers={"Authorization": f"Bearer {worker_a_credential}"},
        ) as worker_a_http_client,
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
            headers={"Authorization": f"Bearer {worker_b_credential}"},
        ) as worker_b_http_client,
    ):
        worker_a_api_client = CoreApiClient(
            base_url="http://testserver",
            worker_id=str(worker_a_id),
            worker_bearer_token=worker_a_credential,
            http_client=worker_a_http_client,
        )
        worker_b_api_client = CoreApiClient(
            base_url="http://testserver",
            worker_id=str(worker_b_id),
            worker_bearer_token=worker_b_credential,
            http_client=worker_b_http_client,
        )

        first_claim = await worker_a_api_client.claim_job()
        assert first_claim is not None

        seconds_until_expiry = (first_claim.lease_expires_at - datetime.now(UTC)).total_seconds()
        await asyncio.sleep(max(seconds_until_expiry, 0) + 0.5)
        first_attempt_before_recovery = await _get_attempt(settings, first_claim.attempt_id)
        assert first_attempt_before_recovery is not None
        assert first_attempt_before_recovery.state in {
            JobAttemptState.ASSIGNED,
            JobAttemptState.RUNNING,
        }
        assert first_attempt_before_recovery.lease_expires_at is not None
        assert first_attempt_before_recovery.lease_expires_at <= datetime.now(UTC)
        recovery_result = await _run_recovery_once(
            settings.model_copy(update={"job_retry_delay_seconds": 0})
        )
        assert recovery_result.recovered_attempt_count == 1

        second_claim = await worker_b_api_client.claim_job()
        assert second_claim is not None
        await worker_b_api_client.complete_attempt(
            attempt_id=second_claim.attempt_id,
            lease_token=second_claim.lease_token,
            result={"message": "failover", "worker_id": str(worker_b_id)},
        )

        stale_complete_response = await worker_a_http_client.post(
            f"/api/v1/job-attempts/{first_claim.attempt_id}/complete",
            headers={"X-Lease-Token": first_claim.lease_token},
            json={"result": {"message": "stale", "worker_id": str(worker_a_id)}},
        )

    attempts = await _get_job_attempts(settings, job_id)
    job = await _get_job(settings, job_id)
    assert stale_complete_response.status_code == 409
    assert job is not None
    assert job.state is JobState.COMPLETED
    assert job.result is not None
    assert job.result["message"] == "failover"
    assert job.result["worker_id"] == str(worker_b_id)
    assert len(attempts) == 2

    attempt_by_number = {attempt.attempt_number: attempt for attempt in attempts}
    assert attempt_by_number[1].worker_id == worker_a_id
    assert attempt_by_number[1].state is JobAttemptState.EXPIRED
    assert attempt_by_number[2].attempt_number == 2
    assert attempt_by_number[2].worker_id == worker_b_id
    assert attempt_by_number[2].state is JobAttemptState.COMPLETED


async def _enroll_approve_online_worker(
    client: AsyncClient,
    settings: Settings,
    *,
    display_name: str = "m5-primary",
) -> tuple[uuid.UUID, str]:
    enroll_response = await client.post(
        "/api/v1/workers/enroll",
        json={
            "display_name": display_name,
            "public_key": None,
            "capabilities": ["python"],
            "allowed_job_types": ["echo"],
            "max_concurrent_jobs": 1,
        },
    )
    worker_id = uuid.UUID(enroll_response.json()["worker_id"])
    approve_response = await client.post(
        f"/api/v1/workers/{worker_id}/approve",
        headers={"X-Admin-Token": settings.admin_api_token},
        json={
            "trust_level": "standard",
            "allowed_job_types": ["echo"],
            "max_concurrent_jobs": 1,
        },
    )
    credential = str(approve_response.json()["credential_token"])
    heartbeat_response = await client.post(
        f"/api/v1/workers/{worker_id}/heartbeat",
        headers={"Authorization": f"Bearer {credential}"},
        json={"payload": {"status": "idle"}},
    )
    assert heartbeat_response.status_code == 200
    return worker_id, credential


async def _create_job(
    client: AsyncClient,
    settings: Settings,
    *,
    payload: dict[str, object],
    max_attempts: int = 1,
) -> uuid.UUID:
    response = await client.post(
        "/api/v1/jobs",
        headers={"X-Admin-Token": settings.admin_api_token},
        json={
            "job_type": "echo",
            "priority": 10,
            "payload": payload,
            "required_capabilities": ["python"],
            "required_trust_level": "standard",
            "max_attempts": max_attempts,
        },
    )
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["job_id"])


async def _clear_worker_agent_tables(settings: Settings) -> None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        for model in (
            AuditEvent,
            JobAttempt,
            Job,
            WorkerHeartbeat,
            WorkerCredential,
            Worker,
        ):
            await session.execute(delete(model))
        await session.commit()
    await db_factory.engine.dispose()


async def _set_echo_tool_enabled(settings: Settings, *, enabled: bool) -> None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        definition_id = await session.scalar(
            select(ToolDefinition.id).where(ToolDefinition.tool_id == "echo").limit(1)
        )
        assert definition_id is not None
        active = await session.get(ToolActiveVersion, definition_id)
        assert active is not None
        active.enabled = enabled
        await session.commit()
    await db_factory.engine.dispose()


async def _run_recovery_once(settings: Settings):
    db_factory = DatabaseSessionFactory(settings.database_url)
    try:
        async with db_factory.session() as session:
            service = JobLeasingService(session=session, settings=settings)
            return await service.recover_expired_attempts()
    finally:
        await db_factory.engine.dispose()


async def _get_job(settings: Settings, job_id: uuid.UUID) -> Job | None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        job = await session.get(Job, job_id)
    await db_factory.engine.dispose()
    return job


async def _get_worker(settings: Settings, worker_id: uuid.UUID) -> Worker | None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        worker = await session.get(Worker, worker_id)
    await db_factory.engine.dispose()
    return worker


async def _wait_for_worker_state(
    settings: Settings,
    worker_id: uuid.UUID,
    expected: WorkerState,
    *,
    timeout: float,
) -> Worker:
    async with asyncio.timeout(timeout):
        while True:
            worker = await _get_worker(settings, worker_id)
            if worker is not None and worker.state is expected:
                return worker
            await asyncio.sleep(0.01)


async def _get_latest_attempt_for_job(settings: Settings, job_id: uuid.UUID) -> JobAttempt | None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        result = await session.execute(
            select(JobAttempt)
            .where(JobAttempt.job_id == job_id)
            .order_by(JobAttempt.attempt_number.desc())
            .limit(1)
        )
        attempt = result.scalar_one_or_none()
    await db_factory.engine.dispose()
    return attempt


async def _get_attempt(settings: Settings, attempt_id: uuid.UUID) -> JobAttempt | None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        attempt = await session.get(JobAttempt, attempt_id)
    await db_factory.engine.dispose()
    return attempt


async def _get_job_attempts(settings: Settings, job_id: uuid.UUID) -> list[JobAttempt]:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        result = await session.execute(
            select(JobAttempt)
            .where(JobAttempt.job_id == job_id)
            .order_by(JobAttempt.attempt_number.asc())
        )
        attempts = list(result.scalars().all())
    await db_factory.engine.dispose()
    return attempts


async def _get_audit_events(settings: Settings) -> list[AuditEvent]:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        result = await session.execute(select(AuditEvent).order_by(AuditEvent.created_at.asc()))
        events = list(result.scalars().all())
    await db_factory.engine.dispose()
    return events


def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")
