from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import delete, select

from personal_ai_os.api.app import create_app
from personal_ai_os.application.errors import ConflictError
from personal_ai_os.application.services.jobs import JobLeasingService
from personal_ai_os.domain.jobs.types import JobAttemptState, JobState
from personal_ai_os.domain.workers.types import TrustLevel, WorkerState
from personal_ai_os.persistence.db import DatabaseSessionFactory
from personal_ai_os.persistence.models.audit import AuditEvent
from personal_ai_os.persistence.models.jobs import Job, JobAttempt
from personal_ai_os.persistence.models.workers import Worker, WorkerCredential, WorkerHeartbeat
from personal_ai_os.settings import Settings


async def test_create_job_creates_queued_job(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        response = await client.post(
            "/api/v1/jobs",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={
                "job_type": "echo",
                "priority": 10,
                "payload": {"message": "hello"},
                "required_capabilities": ["python"],
                "required_trust_level": "standard",
                "max_attempts": 3,
            },
        )

    assert response.status_code == 201
    payload = response.json()
    assert payload["state"] == "queued"

    job = await _get_job(settings, uuid.UUID(payload["job_id"]))
    assert job is not None
    assert job.state is JobState.QUEUED


async def test_create_job_requires_admin_auth(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        response = await client.post(
            "/api/v1/jobs",
            json={"job_type": "echo", "payload": {"message": "hello"}},
        )

    assert response.status_code == 401


async def test_claim_job_creates_single_assigned_attempt(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "m5-primary")
        job_id = await _create_job(client, settings)
        response = await client.post(
            "/api/v1/workers/me/jobs/claim",
            headers={"Authorization": f"Bearer {credential}"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert uuid.UUID(payload["job_id"]) == job_id
    assert payload["lease_token"]

    job = await _get_job(settings, job_id)
    attempts = await _get_job_attempts(settings, job_id)
    assert job is not None
    assert job.state is JobState.RUNNING
    assert len(attempts) == 1
    assert attempts[0].state is JobAttemptState.ASSIGNED
    assert attempts[0].lease_token_hash != payload["lease_token"]


async def test_claim_job_returns_no_content_when_no_job_available(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "m5-primary")
        response = await client.post(
            "/api/v1/workers/me/jobs/claim",
            headers={"Authorization": f"Bearer {credential}"},
        )

    assert response.status_code == 204


async def test_renew_lease_extends_lease_expiration(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "worker-a")
        await _create_job(client, settings)
        claim_payload = await _claim_job(client, credential)
        previous_expiry = datetime.fromisoformat(claim_payload["lease_expires_at"])
        response = await client.post(
            f"/api/v1/job-attempts/{claim_payload['attempt_id']}/renew-lease",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": claim_payload["lease_token"],
            },
            json={"lease_extension_seconds": 120, "payload": {"progress": 1}},
        )

    assert response.status_code == 200
    attempt = await _get_attempt(settings, uuid.UUID(claim_payload["attempt_id"]))
    assert attempt is not None
    assert attempt.lease_expires_at is not None
    assert attempt.lease_expires_at > previous_expiry


async def test_wrong_worker_cannot_renew_lease(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential_one = await _enroll_approve_online_worker(client, settings, "worker-a")
        _, credential_two = await _enroll_approve_online_worker(client, settings, "worker-b")
        await _create_job(client, settings)
        claim_payload = await _claim_job(client, credential_one)
        response = await client.post(
            f"/api/v1/job-attempts/{claim_payload['attempt_id']}/renew-lease",
            headers={
                "Authorization": f"Bearer {credential_two}",
                "X-Lease-Token": claim_payload["lease_token"],
            },
            json={"payload": {}},
        )

    assert response.status_code == 403


async def test_wrong_lease_token_is_rejected(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "worker-a")
        await _create_job(client, settings)
        claim_payload = await _claim_job(client, credential)
        response = await client.post(
            f"/api/v1/job-attempts/{claim_payload['attempt_id']}/renew-lease",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": "wrong-token",
            },
            json={"payload": {}},
        )

    assert response.status_code == 403


async def test_removed_attempt_heartbeat_route_returns_not_found(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "worker-a")
        await _create_job(client, settings)
        claim_payload = await _claim_job(client, credential)
        response = await client.post(
            f"/api/v1/job-attempts/{claim_payload['attempt_id']}/heartbeat",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": claim_payload["lease_token"],
            },
            json={"payload": {}},
        )

    assert response.status_code == 404


async def test_worker_heartbeat_endpoint_remains_available(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        worker_id, credential = await _enroll_approve_online_worker(client, settings, "worker-a")
        response = await client.post(
            f"/api/v1/workers/{worker_id}/heartbeat",
            headers={"Authorization": f"Bearer {credential}"},
            json={"payload": {"status": "idle"}},
        )

    assert response.status_code == 200


async def test_expired_lease_cannot_be_renewed(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "worker-a")
        await _create_job(client, settings)
        claim_payload = await _claim_job(client, credential)
        await _expire_attempt(settings, uuid.UUID(claim_payload["attempt_id"]))
        response = await client.post(
            f"/api/v1/job-attempts/{claim_payload['attempt_id']}/renew-lease",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": claim_payload["lease_token"],
            },
            json={"payload": {}},
        )

    assert response.status_code == 409


async def test_expired_lease_cannot_complete(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "worker-a")
        job_id = await _create_job(client, settings)
        claim_payload = await _claim_job(client, credential)
        await _expire_attempt(settings, uuid.UUID(claim_payload["attempt_id"]))
        response = await client.post(
            f"/api/v1/job-attempts/{claim_payload['attempt_id']}/complete",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": claim_payload["lease_token"],
            },
            json={"result": {"ok": True}},
        )

    assert response.status_code == 409
    job = await _get_job(settings, job_id)
    assert job is not None
    assert job.state is JobState.RUNNING


async def test_lock_wait_expiry_blocks_then_rejects_complete(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        worker_id, credential = await _enroll_approve_online_worker(client, settings, "worker-a")
        job_id = await _create_job(client, settings)
        claim_payload = await _claim_job(client, credential)
        await _set_attempt_lease_expiration(
            settings,
            uuid.UUID(claim_payload["attempt_id"]),
            datetime.now(UTC) + timedelta(milliseconds=50),
        )

    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as lock_session:
        lock_result = await lock_session.execute(
            select(JobAttempt)
            .where(JobAttempt.id == uuid.UUID(claim_payload["attempt_id"]))
            .with_for_update()
        )
        assert lock_result.scalar_one() is not None
        started = asyncio.Event()
        completion_task = asyncio.create_task(
            _invoke_attempt_operation(
                settings=settings,
                worker_id=worker_id,
                operation="complete",
                attempt_id=uuid.UUID(claim_payload["attempt_id"]),
                lease_token=str(claim_payload["lease_token"]),
                started=started,
            )
        )
        await started.wait()
        await asyncio.sleep(1.0)
        await lock_session.commit()
    await db_factory.engine.dispose()

    outcome = await completion_task
    job = await _get_job(settings, job_id)
    attempt = await _get_attempt(settings, uuid.UUID(claim_payload["attempt_id"]))
    assert outcome == "conflict"
    assert job is not None
    assert attempt is not None
    assert job.state is JobState.RUNNING
    assert attempt.state in {JobAttemptState.ASSIGNED, JobAttemptState.RUNNING}


async def test_lock_wait_expiry_blocks_then_rejects_fail_and_renew(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    for operation in ("fail", "renew"):
        async with _client(app) as client:
            worker_id, credential = await _enroll_approve_online_worker(
                client,
                settings,
                f"worker-{operation}",
            )
            job_id = await _create_job(client, settings)
            claim_payload = await _claim_job(client, credential)
            await _set_attempt_lease_expiration(
                settings,
                uuid.UUID(claim_payload["attempt_id"]),
                datetime.now(UTC) + timedelta(milliseconds=50),
            )

        db_factory = DatabaseSessionFactory(settings.database_url)
        async with db_factory.session() as lock_session:
            lock_result = await lock_session.execute(
                select(JobAttempt)
                .where(JobAttempt.id == uuid.UUID(claim_payload["attempt_id"]))
                .with_for_update()
            )
            assert lock_result.scalar_one() is not None
            started = asyncio.Event()
            task = asyncio.create_task(
                _invoke_attempt_operation(
                    settings=settings,
                    worker_id=worker_id,
                    operation=operation,
                    attempt_id=uuid.UUID(claim_payload["attempt_id"]),
                    lease_token=str(claim_payload["lease_token"]),
                    started=started,
                )
            )
            await started.wait()
            await asyncio.sleep(1.0)
            await lock_session.commit()
        await db_factory.engine.dispose()

        outcome = await task
        job = await _get_job(settings, job_id)
        attempt = await _get_attempt(settings, uuid.UUID(claim_payload["attempt_id"]))
        assert outcome == "conflict"
        assert job is not None
        assert attempt is not None
        assert job.state is JobState.RUNNING
        assert attempt.state in {JobAttemptState.ASSIGNED, JobAttemptState.RUNNING}
        await _clear_job_leasing_tables(settings)


async def test_recovery_and_completion_race_has_single_winner(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        worker_id, credential = await _enroll_approve_online_worker(client, settings, "worker-a")
        job_id = await _create_job(client, settings, max_attempts=2)
        claim_payload = await _claim_job(client, credential)
        await _expire_attempt(settings, uuid.UUID(claim_payload["attempt_id"]))

    completion_task = asyncio.create_task(
        _invoke_attempt_operation(
            settings=settings,
            worker_id=worker_id,
            operation="complete",
            attempt_id=uuid.UUID(claim_payload["attempt_id"]),
            lease_token=str(claim_payload["lease_token"]),
        )
    )
    recovery_task = asyncio.create_task(
        _run_recovery_once(settings.model_copy(update={"job_retry_delay_seconds": 0}))
    )
    completion_outcome, recovery_result = await asyncio.gather(completion_task, recovery_task)

    attempt = await _get_attempt(settings, uuid.UUID(claim_payload["attempt_id"]))
    job = await _get_job(settings, job_id)
    attempts = await _get_job_attempts(settings, job_id)
    assert completion_outcome == "conflict"
    assert recovery_result.recovered_attempt_count == 1
    assert attempt is not None
    assert job is not None
    assert attempt.state is JobAttemptState.EXPIRED
    assert job.state is JobState.QUEUED
    assert (
        len(
            [
                item
                for item in attempts
                if item.state in {JobAttemptState.ASSIGNED, JobAttemptState.RUNNING}
            ]
        )
        == 0
    )


async def test_duplicate_completion_returns_conflict_without_mutating_job(
    settings: Settings,
) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "worker-a")
        job_id = await _create_job(client, settings)
        claim_payload = await _claim_job(client, credential)
        first_response = await client.post(
            f"/api/v1/job-attempts/{claim_payload['attempt_id']}/complete",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": claim_payload["lease_token"],
            },
            json={"result": {"ok": True}},
        )
        second_response = await client.post(
            f"/api/v1/job-attempts/{claim_payload['attempt_id']}/complete",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": claim_payload["lease_token"],
            },
            json={"result": {"ok": False}},
        )

    assert first_response.status_code == 200
    assert second_response.status_code == 409
    job = await _get_job(settings, job_id)
    assert job is not None
    assert job.state is JobState.COMPLETED
    assert job.result == {"ok": True}


async def test_two_workers_cannot_hold_active_attempts_for_same_job(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client_one, _client(app) as client_two:
        _, credential_one = await _enroll_approve_online_worker(client_one, settings, "worker-a")
        _, credential_two = await _enroll_approve_online_worker(client_two, settings, "worker-b")
        job_id = await _create_job(client_one, settings)

        async def claim(client: AsyncClient, credential: str) -> Response:
            return await client.post(
                "/api/v1/workers/me/jobs/claim",
                headers={"Authorization": f"Bearer {credential}"},
            )

        first_response, second_response = await asyncio.gather(
            claim(client_one, credential_one),
            claim(client_two, credential_two),
        )

    statuses = sorted([first_response.status_code, second_response.status_code])
    assert statuses == [200, 204]
    attempts = await _get_job_attempts(settings, job_id)
    active_attempts = [
        attempt
        for attempt in attempts
        if attempt.state in {JobAttemptState.ASSIGNED, JobAttemptState.RUNNING}
    ]
    assert len(active_attempts) == 1


async def test_recovery_marks_expired_attempt_terminal_and_requeues_when_attempts_remain(
    settings: Settings,
) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "worker-a")
        job_id = await _create_job(client, settings, max_attempts=2)
        claim_payload = await _claim_job(client, credential)
        await _expire_attempt(settings, uuid.UUID(claim_payload["attempt_id"]))

    result = await _run_recovery_once(settings)

    attempt = await _get_attempt(settings, uuid.UUID(claim_payload["attempt_id"]))
    job = await _get_job(settings, job_id)
    assert result.recovered_attempt_count == 1
    assert result.requeued_job_count == 1
    assert attempt is not None
    assert job is not None
    assert attempt.state is JobAttemptState.EXPIRED
    assert attempt.finished_at is not None
    assert job.state is JobState.QUEUED
    assert job.available_at > datetime.now(UTC) - timedelta(seconds=1)


async def test_recovery_fails_job_when_max_attempts_reached(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "worker-a")
        job_id = await _create_job(client, settings, max_attempts=1)
        claim_payload = await _claim_job(client, credential)
        await _expire_attempt(settings, uuid.UUID(claim_payload["attempt_id"]))

    result = await _run_recovery_once(settings)

    attempt = await _get_attempt(settings, uuid.UUID(claim_payload["attempt_id"]))
    job = await _get_job(settings, job_id)
    assert result.recovered_attempt_count == 1
    assert result.failed_job_count == 1
    assert attempt is not None
    assert job is not None
    assert attempt.state is JobAttemptState.EXPIRED
    assert job.state is JobState.FAILED
    assert job.result == {"error_code": "LEASE_EXPIRED_MAX_ATTEMPTS_REACHED"}


async def test_second_worker_can_claim_requeued_job_and_first_cannot_complete_old_attempt(
    settings: Settings,
) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential_one = await _enroll_approve_online_worker(client, settings, "worker-a")
        _, credential_two = await _enroll_approve_online_worker(client, settings, "worker-b")
        job_id = await _create_job(client, settings, max_attempts=2)
        first_claim = await _claim_job(client, credential_one)
        await _expire_attempt(settings, uuid.UUID(first_claim["attempt_id"]))
        await _run_recovery_once(settings.model_copy(update={"job_retry_delay_seconds": 0}))
        second_claim_response = await client.post(
            "/api/v1/workers/me/jobs/claim",
            headers={"Authorization": f"Bearer {credential_two}"},
        )
        stale_complete_response = await client.post(
            f"/api/v1/job-attempts/{first_claim['attempt_id']}/complete",
            headers={
                "Authorization": f"Bearer {credential_one}",
                "X-Lease-Token": first_claim["lease_token"],
            },
            json={"result": {"ok": True}},
        )

    assert second_claim_response.status_code == 200
    assert stale_complete_response.status_code == 409
    second_claim = second_claim_response.json()
    attempts = await _get_job_attempts(settings, job_id)
    assert len(attempts) == 2
    assert {attempt.attempt_number for attempt in attempts} == {1, 2}
    assert uuid.UUID(second_claim["job_id"]) == job_id


async def test_recovery_is_safe_when_invoked_concurrently(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "worker-a")
        job_id = await _create_job(client, settings, max_attempts=2)
        claim_payload = await _claim_job(client, credential)
        await _expire_attempt(settings, uuid.UUID(claim_payload["attempt_id"]))

    first_result, second_result = await asyncio.gather(
        _run_recovery_once(settings),
        _run_recovery_once(settings),
    )

    attempt = await _get_attempt(settings, uuid.UUID(claim_payload["attempt_id"]))
    job = await _get_job(settings, job_id)
    assert first_result.recovered_attempt_count + second_result.recovered_attempt_count == 1
    assert attempt is not None
    assert job is not None
    assert attempt.state is JobAttemptState.EXPIRED
    assert job.state is JobState.QUEUED


async def test_audit_events_omit_plaintext_lease_tokens(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "worker-a")
        await _create_job(client, settings, max_attempts=2)
        claim_payload = await _claim_job(client, credential)
        await client.post(
            f"/api/v1/job-attempts/{claim_payload['attempt_id']}/renew-lease",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": claim_payload["lease_token"],
            },
            json={"payload": {"progress": 1}},
        )
        await _expire_attempt(settings, uuid.UUID(claim_payload["attempt_id"]))
        await _run_recovery_once(settings.model_copy(update={"job_retry_delay_seconds": 0}))

    event_payloads = [str(event.payload) for event in await _get_audit_events(settings)]
    assert all(claim_payload["lease_token"] not in payload for payload in event_payloads)


async def test_end_to_end_recovery_and_failover_between_workers(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential_one = await _enroll_approve_online_worker(client, settings, "worker-a")
        worker_two_id, credential_two = await _enroll_approve_online_worker(
            client,
            settings,
            "worker-b",
        )
        job_id = await _create_job(client, settings, max_attempts=2)
        first_claim = await _claim_job(client, credential_one)
        await _expire_attempt(settings, uuid.UUID(first_claim["attempt_id"]))
        await _run_recovery_once(settings.model_copy(update={"job_retry_delay_seconds": 0}))
        second_claim_response = await client.post(
            "/api/v1/workers/me/jobs/claim",
            headers={"Authorization": f"Bearer {credential_two}"},
        )
        second_claim = second_claim_response.json()
        complete_response = await client.post(
            f"/api/v1/job-attempts/{second_claim['attempt_id']}/complete",
            headers={
                "Authorization": f"Bearer {credential_two}",
                "X-Lease-Token": second_claim["lease_token"],
            },
            json={"result": {"message": "hello", "worker_id": str(worker_two_id)}},
        )

    assert second_claim_response.status_code == 200
    assert complete_response.status_code == 200
    attempts = await _get_job_attempts(settings, job_id)
    job = await _get_job(settings, job_id)
    assert job is not None
    assert job.state is JobState.COMPLETED
    assert job.result == {"message": "hello", "worker_id": str(worker_two_id)}
    assert len(attempts) == 2
    attempt_by_number = {attempt.attempt_number: attempt for attempt in attempts}
    assert attempt_by_number[1].state is JobAttemptState.EXPIRED
    assert attempt_by_number[2].state is JobAttemptState.COMPLETED


async def test_recovery_of_sole_attempt_changes_busy_worker_to_online(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()
    async with _client(app) as client:
        worker_id, credential = await _enroll_approve_online_worker(client, settings, "worker-a")
        await _create_job(client, settings, max_attempts=2)
        claim_payload = await _claim_job(client, credential)
        await _expire_attempt(settings, uuid.UUID(claim_payload["attempt_id"]))

    await _run_recovery_once(settings)

    worker = await _get_worker(settings, worker_id)
    assert worker is not None
    assert worker.state is WorkerState.ONLINE


async def test_expired_attempt_does_not_force_online_when_another_active_attempt_exists(
    settings: Settings,
) -> None:
    await _clear_job_leasing_tables(settings)
    worker_id = await _create_worker_with_state(
        settings,
        max_concurrent_jobs=1,
        state=WorkerState.BUSY,
    )
    job_one_id = await _insert_job_record(settings, max_attempts=2, state=JobState.RUNNING)
    job_two_id = await _insert_job_record(settings, max_attempts=2, state=JobState.RUNNING)
    await _insert_active_attempt(
        settings,
        job_id=job_one_id,
        worker_id=worker_id,
        attempt_number=1,
        expires_at=datetime.now(UTC) - timedelta(seconds=5),
    )
    await _insert_active_attempt(
        settings,
        job_id=job_two_id,
        worker_id=worker_id,
        attempt_number=1,
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )

    await _run_recovery_once(settings)

    worker = await _get_worker(settings, worker_id)
    assert worker is not None
    assert worker.state is WorkerState.BUSY


async def test_worker_with_capacity_two_remains_online_with_one_active_attempt(
    settings: Settings,
) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()
    async with _client(app) as client:
        worker_id, credential = await _enroll_approve_online_worker_with_capacity(
            client,
            settings,
            display_name="worker-a",
            max_concurrent_jobs=2,
        )
        await _create_job(client, settings)
        await _claim_job(client, credential)

    worker = await _get_worker(settings, worker_id)
    assert worker is not None
    assert worker.state is WorkerState.ONLINE


async def test_worker_with_capacity_two_becomes_busy_with_two_active_attempts(
    settings: Settings,
) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()
    async with _client(app) as client:
        worker_id, credential = await _enroll_approve_online_worker_with_capacity(
            client,
            settings,
            display_name="worker-a",
            max_concurrent_jobs=2,
        )
        await _create_job(client, settings)
        await _create_job(client, settings)
        await _claim_job(client, credential)
        await _claim_job(client, credential)

    worker = await _get_worker(settings, worker_id)
    assert worker is not None
    assert worker.state is WorkerState.BUSY


async def test_completing_one_of_two_active_attempts_changes_busy_to_online(
    settings: Settings,
) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()
    async with _client(app) as client:
        worker_id, credential = await _enroll_approve_online_worker_with_capacity(
            client,
            settings,
            display_name="worker-a",
            max_concurrent_jobs=2,
        )
        await _create_job(client, settings)
        await _create_job(client, settings)
        first_claim = await _claim_job(client, credential)
        await _claim_job(client, credential)
        response = await client.post(
            f"/api/v1/job-attempts/{first_claim['attempt_id']}/complete",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": first_claim["lease_token"],
            },
            json={"result": {"ok": True}},
        )

    assert response.status_code == 200
    worker = await _get_worker(settings, worker_id)
    assert worker is not None
    assert worker.state is WorkerState.ONLINE


async def test_recovery_does_not_overwrite_draining_degraded_or_offline(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    for protected_state in (WorkerState.DRAINING, WorkerState.DEGRADED, WorkerState.OFFLINE):
        worker_id = await _create_worker_with_state(
            settings,
            max_concurrent_jobs=1,
            state=protected_state,
        )
        job_id = await _insert_job_record(settings, max_attempts=2, state=JobState.RUNNING)
        await _insert_active_attempt(
            settings,
            job_id=job_id,
            worker_id=worker_id,
            attempt_number=1,
            expires_at=datetime.now(UTC) - timedelta(seconds=5),
        )

        await _run_recovery_once(settings)

        worker = await _get_worker(settings, worker_id)
        assert worker is not None
        assert worker.state is protected_state
        await _clear_job_leasing_tables(settings)


async def test_concurrent_claim_and_completion_leave_worker_state_consistent(
    settings: Settings,
) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()
    async with _client(app) as client:
        worker_id, credential = await _enroll_approve_online_worker_with_capacity(
            client,
            settings,
            display_name="worker-a",
            max_concurrent_jobs=2,
        )
        await _create_job(client, settings)
        await _create_job(client, settings)
        first_claim = await _claim_job(client, credential)

        complete_task = asyncio.create_task(
            client.post(
                f"/api/v1/job-attempts/{first_claim['attempt_id']}/complete",
                headers={
                    "Authorization": f"Bearer {credential}",
                    "X-Lease-Token": first_claim["lease_token"],
                },
                json={"result": {"ok": True}},
            )
        )
        claim_task = asyncio.create_task(
            client.post(
                "/api/v1/workers/me/jobs/claim",
                headers={"Authorization": f"Bearer {credential}"},
            )
        )
        complete_response, claim_response = await asyncio.gather(complete_task, claim_task)

    assert complete_response.status_code == 200
    assert claim_response.status_code in {200, 204}
    worker = await _get_worker(settings, worker_id)
    active_count = await _count_active_attempts_for_worker(settings, worker_id)
    assert worker is not None
    expected_state = WorkerState.BUSY if active_count >= 2 else WorkerState.ONLINE
    assert worker.state is expected_state


async def _claim_job(client: AsyncClient, credential: str) -> dict[str, object]:
    response = await client.post(
        "/api/v1/workers/me/jobs/claim",
        headers={"Authorization": f"Bearer {credential}"},
    )
    assert response.status_code == 200
    return response.json()


async def _run_recovery_once(settings: Settings):
    db_factory = DatabaseSessionFactory(settings.database_url)
    try:
        async with db_factory.session() as session:
            service = JobLeasingService(session=session, settings=settings)
            return await service.recover_expired_attempts()
    finally:
        await db_factory.engine.dispose()


async def _invoke_attempt_operation(
    *,
    settings: Settings,
    worker_id: uuid.UUID,
    operation: str,
    attempt_id: uuid.UUID,
    lease_token: str,
    started: asyncio.Event | None = None,
) -> str:
    db_factory = DatabaseSessionFactory(settings.database_url)
    try:
        async with db_factory.session() as session:
            worker = await session.get(Worker, worker_id)
            assert worker is not None
            service = JobLeasingService(session=session, settings=settings)
            try:
                if started is not None:
                    started.set()
                if operation == "complete":
                    await service.complete_attempt(
                        attempt_id=attempt_id,
                        worker=worker,
                        lease_token=lease_token,
                        result={"ok": True},
                    )
                elif operation == "fail":
                    await service.fail_attempt(
                        attempt_id=attempt_id,
                        worker=worker,
                        lease_token=lease_token,
                        error_code="TEMP_FAIL",
                        error_message="temporary failure",
                        retryable=True,
                    )
                elif operation == "renew":
                    await service.renew_attempt_lease(
                        attempt_id=attempt_id,
                        worker=worker,
                        lease_token=lease_token,
                        lease_extension_seconds=settings.job_lease_seconds,
                        payload={"status": "running"},
                    )
                else:
                    raise AssertionError(f"unsupported operation: {operation}")
            except ConflictError:
                await session.rollback()
                return "conflict"
            return "ok"
    finally:
        await db_factory.engine.dispose()


async def _expire_attempt(settings: Settings, attempt_id: uuid.UUID) -> None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        attempt = await session.get(JobAttempt, attempt_id)
        assert attempt is not None
        attempt.lease_expires_at = datetime.now(UTC) - timedelta(seconds=5)
        await session.commit()
    await db_factory.engine.dispose()


async def _set_attempt_lease_expiration(
    settings: Settings,
    attempt_id: uuid.UUID,
    expires_at: datetime,
) -> None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        attempt = await session.get(JobAttempt, attempt_id)
        assert attempt is not None
        attempt.lease_expires_at = expires_at
        await session.commit()
    await db_factory.engine.dispose()


async def _enroll_approve_online_worker(
    client: AsyncClient,
    settings: Settings,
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


async def _enroll_approve_online_worker_with_capacity(
    client: AsyncClient,
    settings: Settings,
    *,
    display_name: str,
    max_concurrent_jobs: int,
) -> tuple[uuid.UUID, str]:
    enroll_response = await client.post(
        "/api/v1/workers/enroll",
        json={
            "display_name": display_name,
            "public_key": None,
            "capabilities": ["python"],
            "allowed_job_types": ["echo"],
            "max_concurrent_jobs": max_concurrent_jobs,
        },
    )
    worker_id = uuid.UUID(enroll_response.json()["worker_id"])
    approve_response = await client.post(
        f"/api/v1/workers/{worker_id}/approve",
        headers={"X-Admin-Token": settings.admin_api_token},
        json={
            "trust_level": "standard",
            "allowed_job_types": ["echo"],
            "max_concurrent_jobs": max_concurrent_jobs,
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
    max_attempts: int = 3,
) -> uuid.UUID:
    response = await client.post(
        "/api/v1/jobs",
        headers={"X-Admin-Token": settings.admin_api_token},
        json={
            "job_type": "echo",
            "priority": 10,
            "payload": {"message": "hello"},
            "required_capabilities": ["python"],
            "required_trust_level": "standard",
            "max_attempts": max_attempts,
        },
    )
    assert response.status_code == 201
    return uuid.UUID(response.json()["job_id"])


async def _clear_job_leasing_tables(settings: Settings) -> None:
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
    max_concurrent_jobs: int,
    state: WorkerState,
) -> uuid.UUID:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        worker = Worker(
            display_name=f"worker-{state.value}",
            public_key=None,
            state=state,
            trust_level=TrustLevel.STANDARD,
            capabilities=["python"],
            allowed_job_types=["echo"],
            max_concurrent_jobs=max_concurrent_jobs,
        )
        session.add(worker)
        await session.commit()
        worker_id = worker.id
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
            started_at=datetime.now(UTC),
        )
        session.add(job)
        await session.commit()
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
            state=JobAttemptState.RUNNING,
            lease_token_hash="test-hash",
            lease_expires_at=expires_at,
            started_at=datetime.now(UTC),
        )
        session.add(attempt)
        await session.commit()
        attempt_id = attempt.id
    await db_factory.engine.dispose()
    return attempt_id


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


async def _count_active_attempts_for_worker(settings: Settings, worker_id: uuid.UUID) -> int:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        result = await session.execute(
            select(JobAttempt)
            .where(JobAttempt.worker_id == worker_id)
            .where(JobAttempt.state.in_([JobAttemptState.ASSIGNED, JobAttemptState.RUNNING]))
        )
        count = len(list(result.scalars().all()))
    await db_factory.engine.dispose()
    return count


def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")
