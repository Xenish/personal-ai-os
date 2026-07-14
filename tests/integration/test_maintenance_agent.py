from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from personal_ai_os.api.app import create_app
from personal_ai_os.application.services.jobs import JobLeasingService
from personal_ai_os.domain.jobs.types import JobAttemptState, JobState
from personal_ai_os.domain.workers.types import TrustLevel, WorkerState
from personal_ai_os.maintenance.runtime import MaintenanceRuntime
from personal_ai_os.persistence.db import DatabaseSessionFactory
from personal_ai_os.persistence.models.audit import AuditEvent
from personal_ai_os.persistence.models.jobs import Job, JobAttempt
from personal_ai_os.persistence.models.workers import Worker, WorkerCredential, WorkerHeartbeat
from personal_ai_os.settings import Settings
from personal_ai_os.worker.client import CoreApiClient


async def test_maintenance_run_once_recovers_expired_attempts_with_batch_limit(
    settings: Settings,
) -> None:
    await _clear_maintenance_tables(settings)
    worker_id = await _create_worker_with_state(
        settings,
        display_name="worker-a",
        state=WorkerState.ONLINE,
        max_concurrent_jobs=1,
    )
    first_job_id = await _insert_job_record(settings, max_attempts=2, state=JobState.RUNNING)
    second_job_id = await _insert_job_record(settings, max_attempts=2, state=JobState.RUNNING)
    first_attempt_id = await _insert_active_attempt(
        settings,
        job_id=first_job_id,
        worker_id=worker_id,
        attempt_number=1,
        expires_at=datetime.now(UTC) - timedelta(seconds=5),
    )
    second_attempt_id = await _insert_active_attempt(
        settings,
        job_id=second_job_id,
        worker_id=worker_id,
        attempt_number=1,
        expires_at=datetime.now(UTC) - timedelta(seconds=5),
    )

    runtime = MaintenanceRuntime(
        settings=settings.model_copy(
            update={
                "maintenance_recovery_batch_size": 1,
                "maintenance_stale_reconcile_batch_size": 0,
            }
        )
    )
    result = await runtime.run_once()

    first_attempt = await _get_attempt(settings, first_attempt_id)
    second_attempt = await _get_attempt(settings, second_attempt_id)
    first_job = await _get_job(settings, first_job_id)
    second_job = await _get_job(settings, second_job_id)

    assert result.lock_acquired is True
    assert result.recovery_result.recovered_attempt_count == 1
    assert first_attempt is not None
    assert second_attempt is not None
    assert first_job is not None
    assert second_job is not None
    assert (
        sum(attempt.state is JobAttemptState.EXPIRED for attempt in (first_attempt, second_attempt))
        == 1
    )
    assert sum(job.state is JobState.QUEUED for job in (first_job, second_job)) == 1


async def test_maintenance_run_once_reconciles_stale_worker_states_with_batch_limit(
    settings: Settings,
) -> None:
    await _clear_maintenance_tables(settings)
    first_worker_id = await _create_worker_with_state(
        settings,
        display_name="worker-a",
        state=WorkerState.ONLINE,
        max_concurrent_jobs=1,
    )
    second_worker_id = await _create_worker_with_state(
        settings,
        display_name="worker-b",
        state=WorkerState.ONLINE,
        max_concurrent_jobs=1,
    )
    first_job_id = await _insert_job_record(settings, max_attempts=2, state=JobState.RUNNING)
    second_job_id = await _insert_job_record(settings, max_attempts=2, state=JobState.RUNNING)
    await _insert_active_attempt(
        settings,
        job_id=first_job_id,
        worker_id=first_worker_id,
        attempt_number=1,
        expires_at=datetime.now(UTC) + timedelta(seconds=30),
    )
    await _insert_active_attempt(
        settings,
        job_id=second_job_id,
        worker_id=second_worker_id,
        attempt_number=1,
        expires_at=datetime.now(UTC) + timedelta(seconds=30),
    )

    runtime = MaintenanceRuntime(
        settings=settings.model_copy(
            update={
                "maintenance_recovery_batch_size": 0,
                "maintenance_stale_reconcile_batch_size": 1,
            }
        )
    )
    result = await runtime.run_once()

    first_worker = await _get_worker(settings, first_worker_id)
    second_worker = await _get_worker(settings, second_worker_id)
    assert result.lock_acquired is True
    assert result.reconciliation_result.reconciled_worker_count == 1
    assert first_worker is not None
    assert second_worker is not None
    assert sum(worker.state is WorkerState.BUSY for worker in (first_worker, second_worker)) == 1
    assert sum(worker.state is WorkerState.ONLINE for worker in (first_worker, second_worker)) == 1


async def test_maintenance_reconciles_worker_to_degraded_after_stale_heartbeat(
    settings: Settings,
) -> None:
    await _clear_maintenance_tables(settings)
    worker_id = await _create_worker_with_state(
        settings,
        display_name="worker-stale",
        state=WorkerState.ONLINE,
        max_concurrent_jobs=1,
        last_heartbeat_at=datetime.now(UTC) - timedelta(seconds=60),
    )

    runtime = MaintenanceRuntime(
        settings=settings.model_copy(
            update={
                "maintenance_recovery_batch_size": 0,
                "maintenance_stale_reconcile_batch_size": 0,
                "maintenance_worker_liveness_batch_size": 1,
                "worker_degraded_after_seconds": 30,
                "worker_offline_after_seconds": 120,
            }
        )
    )
    result = await runtime.run_once()

    worker = await _get_worker(settings, worker_id)
    assert result.liveness_result.reconciled_worker_count == 1
    assert worker is not None
    assert worker.state is WorkerState.DEGRADED


async def test_maintenance_reconciles_worker_to_offline_after_expired_heartbeat(
    settings: Settings,
) -> None:
    await _clear_maintenance_tables(settings)
    worker_id = await _create_worker_with_state(
        settings,
        display_name="worker-offline",
        state=WorkerState.DEGRADED,
        max_concurrent_jobs=1,
        last_heartbeat_at=datetime.now(UTC) - timedelta(seconds=180),
    )

    runtime = MaintenanceRuntime(
        settings=settings.model_copy(
            update={
                "maintenance_recovery_batch_size": 0,
                "maintenance_stale_reconcile_batch_size": 0,
                "maintenance_worker_liveness_batch_size": 1,
                "worker_degraded_after_seconds": 30,
                "worker_offline_after_seconds": 90,
            }
        )
    )
    result = await runtime.run_once()

    worker = await _get_worker(settings, worker_id)
    assert result.liveness_result.reconciled_worker_count == 1
    assert worker is not None
    assert worker.state is WorkerState.OFFLINE


async def test_maintenance_liveness_batch_limit_processes_one_worker(
    settings: Settings,
) -> None:
    await _clear_maintenance_tables(settings)
    first_worker_id = await _create_worker_with_state(
        settings,
        display_name="worker-a",
        state=WorkerState.ONLINE,
        max_concurrent_jobs=1,
        last_heartbeat_at=datetime.now(UTC) - timedelta(seconds=80),
    )
    second_worker_id = await _create_worker_with_state(
        settings,
        display_name="worker-b",
        state=WorkerState.ONLINE,
        max_concurrent_jobs=1,
        last_heartbeat_at=datetime.now(UTC) - timedelta(seconds=80),
    )

    runtime = MaintenanceRuntime(
        settings=settings.model_copy(
            update={
                "maintenance_recovery_batch_size": 0,
                "maintenance_stale_reconcile_batch_size": 0,
                "maintenance_worker_liveness_batch_size": 1,
                "worker_degraded_after_seconds": 30,
                "worker_offline_after_seconds": 120,
            }
        )
    )
    result = await runtime.run_once()

    first_worker = await _get_worker(settings, first_worker_id)
    second_worker = await _get_worker(settings, second_worker_id)
    assert result.liveness_result.reconciled_worker_count == 1
    assert first_worker is not None
    assert second_worker is not None
    assert (
        sum(worker.state is WorkerState.DEGRADED for worker in (first_worker, second_worker)) == 1
    )
    assert sum(worker.state is WorkerState.ONLINE for worker in (first_worker, second_worker)) == 1


async def test_maintenance_advisory_lock_blocks_second_instance_from_work(
    settings: Settings,
) -> None:
    await _clear_maintenance_tables(settings)
    worker_id = await _create_worker_with_state(
        settings,
        display_name="worker-a",
        state=WorkerState.ONLINE,
        max_concurrent_jobs=1,
    )
    job_id = await _insert_job_record(settings, max_attempts=2, state=JobState.RUNNING)
    attempt_id = await _insert_active_attempt(
        settings,
        job_id=job_id,
        worker_id=worker_id,
        attempt_number=1,
        expires_at=datetime.now(UTC) - timedelta(seconds=5),
    )

    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.engine.connect() as connection:
        async with db_factory.session(bind=connection) as session:
            service = JobLeasingService(session=session, settings=settings)
            acquired = await service.try_acquire_maintenance_advisory_lock(
                settings.maintenance_advisory_lock_key
            )
            assert acquired is True

            runtime = MaintenanceRuntime(settings=settings)
            result = await runtime.run_once()

            attempt = await _get_attempt(settings, attempt_id)
            assert result.lock_acquired is False
            assert attempt is not None
            assert attempt.state is JobAttemptState.ASSIGNED

            released = await service.release_maintenance_advisory_lock(
                settings.maintenance_advisory_lock_key
            )
            assert released is True
    await db_factory.engine.dispose()


async def test_maintenance_reconciliation_preserves_protected_states(
    settings: Settings,
) -> None:
    await _clear_maintenance_tables(settings)
    online_worker_id = await _create_worker_with_state(
        settings,
        display_name="worker-online",
        state=WorkerState.ONLINE,
        max_concurrent_jobs=1,
    )
    offline_worker_id = await _create_worker_with_state(
        settings,
        display_name="worker-offline",
        state=WorkerState.OFFLINE,
        max_concurrent_jobs=1,
    )
    degraded_worker_id = await _create_worker_with_state(
        settings,
        display_name="worker-degraded",
        state=WorkerState.DEGRADED,
        max_concurrent_jobs=1,
    )
    for worker_id in (online_worker_id, offline_worker_id, degraded_worker_id):
        job_id = await _insert_job_record(settings, max_attempts=2, state=JobState.RUNNING)
        await _insert_active_attempt(
            settings,
            job_id=job_id,
            worker_id=worker_id,
            attempt_number=1,
            expires_at=datetime.now(UTC) + timedelta(seconds=30),
        )

    runtime = MaintenanceRuntime(
        settings=settings.model_copy(
            update={
                "maintenance_recovery_batch_size": 0,
                "maintenance_stale_reconcile_batch_size": 5,
            }
        )
    )
    result = await runtime.run_once()

    online_worker = await _get_worker(settings, online_worker_id)
    offline_worker = await _get_worker(settings, offline_worker_id)
    degraded_worker = await _get_worker(settings, degraded_worker_id)
    assert result.reconciliation_result.reconciled_worker_count == 1
    assert online_worker is not None
    assert offline_worker is not None
    assert degraded_worker is not None
    assert online_worker.state is WorkerState.BUSY
    assert offline_worker.state is WorkerState.OFFLINE
    assert degraded_worker.state is WorkerState.DEGRADED


async def test_maintenance_liveness_does_not_overwrite_revoked_or_disabled(
    settings: Settings,
) -> None:
    await _clear_maintenance_tables(settings)
    revoked_worker_id = await _create_worker_with_state(
        settings,
        display_name="worker-revoked",
        state=WorkerState.REVOKED,
        max_concurrent_jobs=1,
        last_heartbeat_at=datetime.now(UTC) - timedelta(seconds=180),
    )
    disabled_worker_id = await _create_worker_with_state(
        settings,
        display_name="worker-disabled",
        state=WorkerState.DISABLED,
        max_concurrent_jobs=1,
        last_heartbeat_at=datetime.now(UTC) - timedelta(seconds=180),
    )

    runtime = MaintenanceRuntime(
        settings=settings.model_copy(
            update={
                "maintenance_recovery_batch_size": 0,
                "maintenance_stale_reconcile_batch_size": 0,
                "maintenance_worker_liveness_batch_size": 5,
                "worker_degraded_after_seconds": 30,
                "worker_offline_after_seconds": 90,
            }
        )
    )
    result = await runtime.run_once()

    revoked_worker = await _get_worker(settings, revoked_worker_id)
    disabled_worker = await _get_worker(settings, disabled_worker_id)
    assert result.liveness_result.reconciled_worker_count == 0
    assert revoked_worker is not None
    assert disabled_worker is not None
    assert revoked_worker.state is WorkerState.REVOKED
    assert disabled_worker.state is WorkerState.DISABLED


async def test_bounded_maintenance_recovery_preserves_failover_path(settings: Settings) -> None:
    await _clear_maintenance_tables(settings)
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

        while True:
            first_attempt = await _get_attempt(settings, first_claim.attempt_id)
            assert first_attempt is not None
            assert first_attempt.lease_expires_at is not None
            seconds_until_expiry = (
                first_attempt.lease_expires_at - datetime.now(UTC)
            ).total_seconds()
            if seconds_until_expiry <= 0:
                break
            await asyncio.sleep(min(seconds_until_expiry + 0.1, 0.25))

        runtime = MaintenanceRuntime(
            settings=settings.model_copy(
                update={
                    "job_retry_delay_seconds": 0,
                    "maintenance_recovery_batch_size": 1,
                    "maintenance_stale_reconcile_batch_size": 5,
                    "maintenance_worker_liveness_batch_size": 0,
                }
            )
        )
        maintenance_result = await runtime.run_once()
        assert maintenance_result.recovery_result.recovered_attempt_count == 1

        second_claim = await worker_b_api_client.claim_job()
        assert second_claim is not None
        assert second_claim.job_id == job_id
        assert second_claim.attempt_number == 2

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
        assert stale_complete_response.status_code == 409

    job = await _get_job(settings, job_id)
    attempts = await _get_job_attempts(settings, job_id)
    await _set_worker_last_heartbeat_at(
        settings,
        worker_a_id,
        datetime.now(UTC) - timedelta(seconds=180),
    )
    degraded_runtime = MaintenanceRuntime(
        settings=settings.model_copy(
            update={
                "maintenance_recovery_batch_size": 0,
                "maintenance_stale_reconcile_batch_size": 0,
                "maintenance_worker_liveness_batch_size": 1,
                "worker_degraded_after_seconds": 30,
                "worker_offline_after_seconds": 240,
            }
        )
    )
    degraded_result = await degraded_runtime.run_once()
    worker_a = await _get_worker(settings, worker_a_id)
    await _set_worker_last_heartbeat_at(
        settings,
        worker_a_id,
        datetime.now(UTC) - timedelta(seconds=300),
    )
    offline_runtime = MaintenanceRuntime(
        settings=settings.model_copy(
            update={
                "maintenance_recovery_batch_size": 0,
                "maintenance_stale_reconcile_batch_size": 0,
                "maintenance_worker_liveness_batch_size": 1,
                "worker_degraded_after_seconds": 30,
                "worker_offline_after_seconds": 90,
            }
        )
    )
    offline_result = await offline_runtime.run_once()
    worker_a_after_offline = await _get_worker(settings, worker_a_id)
    assert job is not None
    assert worker_a is not None
    assert worker_a_after_offline is not None
    assert job.state is JobState.COMPLETED
    assert len(attempts) == 2
    assert attempts[0].worker_id == worker_a_id
    assert attempts[0].state is JobAttemptState.EXPIRED
    assert attempts[1].worker_id == worker_b_id
    assert attempts[1].state is JobAttemptState.COMPLETED
    assert degraded_result.liveness_result.reconciled_worker_count == 1
    assert worker_a.state is WorkerState.DEGRADED
    assert offline_result.liveness_result.reconciled_worker_count == 1
    assert worker_a_after_offline.state is WorkerState.OFFLINE


async def test_worker_heartbeat_recovers_degraded_or_offline_worker_to_online(
    settings: Settings,
) -> None:
    await _clear_maintenance_tables(settings)
    app = create_app()

    async with _client(app) as client:
        worker_id, credential = await _enroll_approve_online_worker(
            client,
            settings,
            display_name="worker-recover",
        )

    await _set_worker_state(settings, worker_id, WorkerState.DEGRADED)
    async with _client(app) as client:
        degraded_response = await client.post(
            f"/api/v1/workers/{worker_id}/heartbeat",
            headers={"Authorization": f"Bearer {credential}"},
            json={"payload": {"status": "idle"}},
        )

    await _set_worker_state(settings, worker_id, WorkerState.OFFLINE)
    async with _client(app) as client:
        offline_response = await client.post(
            f"/api/v1/workers/{worker_id}/heartbeat",
            headers={"Authorization": f"Bearer {credential}"},
            json={"payload": {"status": "idle"}},
        )

    worker = await _get_worker(settings, worker_id)
    assert degraded_response.status_code == 200
    assert offline_response.status_code == 200
    assert worker is not None
    assert worker.state is WorkerState.ONLINE


@asynccontextmanager
async def _client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        yield client


async def _clear_maintenance_tables(settings: Settings) -> None:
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


async def _create_worker_with_state(
    settings: Settings,
    *,
    display_name: str,
    state: WorkerState,
    max_concurrent_jobs: int,
    last_heartbeat_at: datetime | None = None,
) -> uuid.UUID:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        worker = Worker(
            display_name=display_name,
            public_key=None,
            state=state,
            capabilities=["python"],
            allowed_job_types=["echo"],
            max_concurrent_jobs=max_concurrent_jobs,
            last_heartbeat_at=last_heartbeat_at,
        )
        session.add(worker)
        await session.flush()
        await session.commit()
        await session.refresh(worker)
        worker_id = worker.id
        assert worker_id is not None
    await db_factory.engine.dispose()
    return worker_id


async def _insert_job_record(
    settings: Settings,
    *,
    max_attempts: int,
    state: JobState,
) -> uuid.UUID:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        job = Job(
            job_type="echo",
            state=state,
            priority=10,
            payload={"message": "hello"},
            required_capabilities=["python"],
            required_trust_level=TrustLevel.STANDARD,
            max_attempts=max_attempts,
            available_at=datetime.now(UTC),
        )
        session.add(job)
        await session.commit()
        await session.refresh(job)
        job_id = job.id
    await db_factory.engine.dispose()
    return job_id


async def _insert_active_attempt(
    settings: Settings,
    *,
    job_id: uuid.UUID,
    worker_id: uuid.UUID,
    attempt_number: int,
    expires_at: datetime,
) -> uuid.UUID:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        attempt = JobAttempt(
            job_id=job_id,
            worker_id=worker_id,
            attempt_number=attempt_number,
            state=JobAttemptState.ASSIGNED,
            lease_token_hash=f"lease-{attempt_number}",
            lease_expires_at=expires_at,
            started_at=datetime.now(UTC),
        )
        session.add(attempt)
        await session.commit()
        await session.refresh(attempt)
        attempt_id = attempt.id
    await db_factory.engine.dispose()
    return attempt_id


async def _get_job(settings: Settings, job_id: uuid.UUID) -> Job | None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        job = await session.get(Job, job_id)
    await db_factory.engine.dispose()
    return job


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
            .order_by(JobAttempt.attempt_number)
        )
        attempts = list(result.scalars().all())
    await db_factory.engine.dispose()
    return attempts


async def _get_worker(settings: Settings, worker_id: uuid.UUID) -> Worker | None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        worker = await session.get(Worker, worker_id)
    await db_factory.engine.dispose()
    return worker


async def _set_worker_state(settings: Settings, worker_id: uuid.UUID, state: WorkerState) -> None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        worker = await session.get(Worker, worker_id)
        assert worker is not None
        worker.state = state
        await session.commit()
    await db_factory.engine.dispose()


async def _set_worker_last_heartbeat_at(
    settings: Settings,
    worker_id: uuid.UUID,
    observed_at: datetime,
) -> None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        worker = await session.get(Worker, worker_id)
        assert worker is not None
        worker.last_heartbeat_at = observed_at
        await session.commit()
    await db_factory.engine.dispose()


async def _enroll_approve_online_worker(
    client: AsyncClient,
    settings: Settings,
    *,
    display_name: str,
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
    max_attempts: int,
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
    assert response.status_code == 201
    return uuid.UUID(response.json()["job_id"])
