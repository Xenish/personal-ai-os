from __future__ import annotations

import asyncio
import uuid
from datetime import datetime

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from personal_ai_os.api.app import create_app
from personal_ai_os.domain.jobs.types import JobAttemptState, JobState
from personal_ai_os.domain.workers.types import WorkerState
from personal_ai_os.persistence.db import DatabaseSessionFactory
from personal_ai_os.persistence.models.audit import AuditEvent
from personal_ai_os.persistence.models.jobs import Job, JobAttempt
from personal_ai_os.persistence.models.workers import Worker, WorkerCredential, WorkerHeartbeat
from personal_ai_os.settings import Settings
from personal_ai_os.worker.client import CoreApiClient
from personal_ai_os.worker.handlers import EchoJobHandler
from personal_ai_os.worker.runtime import WorkerRuntime


async def test_worker_runtime_executes_echo_job_and_completes_it(settings: Settings) -> None:
    await _clear_worker_agent_tables(settings)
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
            "worker_claim_poll_interval_seconds": 0,
            "worker_lease_renewal_interval_seconds": 20,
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
            "worker_claim_poll_interval_seconds": 0,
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
            "worker_lease_renewal_interval_seconds": 0,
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
            handlers={"echo": EchoJobHandler(delay_seconds=0.05)},
        )
        execution_task = asyncio.create_task(runtime.run_once())
        await asyncio.sleep(0.01)
        running_worker = await _get_worker(settings, worker_id)
        assert running_worker is not None
        assert running_worker.state is WorkerState.BUSY
        processed = await execution_task

    assert processed is True

    attempt = await _get_latest_attempt_for_job(settings, job_id)
    job = await _get_job(settings, job_id)
    worker = await _get_worker(settings, worker_id)
    audit_events = await _get_audit_events(settings)
    assert attempt is not None
    assert job is not None
    assert worker is not None
    assert worker.state is WorkerState.ONLINE
    assert attempt.state is JobAttemptState.COMPLETED
    assert job.state is JobState.COMPLETED
    assert any(event.event_type == "job_attempt.heartbeat_received" for event in audit_events)
    assert any(event.event_type == "job.completed" for event in audit_events)


async def _enroll_approve_online_worker(
    client: AsyncClient, settings: Settings
) -> tuple[uuid.UUID, str]:
    enroll_response = await client.post(
        "/api/v1/workers/enroll",
        json={
            "display_name": "m5-primary",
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
            "max_attempts": 1,
        },
    )
    assert response.status_code == 201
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


async def _get_audit_events(settings: Settings) -> list[AuditEvent]:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        result = await session.execute(select(AuditEvent).order_by(AuditEvent.created_at.asc()))
        events = list(result.scalars().all())
    await db_factory.engine.dispose()
    return events


def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")
