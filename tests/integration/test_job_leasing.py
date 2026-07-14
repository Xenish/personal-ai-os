from __future__ import annotations

import asyncio
import uuid

from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import delete, func, select

from personal_ai_os.api.app import create_app
from personal_ai_os.domain.jobs.types import JobAttemptState, JobState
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


async def test_attempt_heartbeat_rejects_wrong_lease_token(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "m5-primary")
        await _create_job(client, settings)
        claim_response = await client.post(
            "/api/v1/workers/me/jobs/claim",
            headers={"Authorization": f"Bearer {credential}"},
        )
        attempt_id = claim_response.json()["attempt_id"]
        response = await client.post(
            f"/api/v1/job-attempts/{attempt_id}/heartbeat",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": "wrong-token",
            },
            json={"payload": {"progress": 1}},
        )

    assert response.status_code == 403


async def test_attempt_heartbeat_transitions_to_running_and_extends_lease(
    settings: Settings,
) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "m5-primary")
        await _create_job(client, settings)
        claim_response = await client.post(
            "/api/v1/workers/me/jobs/claim",
            headers={"Authorization": f"Bearer {credential}"},
        )
        claim_payload = claim_response.json()
        response = await client.post(
            f"/api/v1/job-attempts/{claim_payload['attempt_id']}/heartbeat",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": claim_payload["lease_token"],
            },
            json={"lease_extension_seconds": 120, "payload": {"progress": 1}},
        )

    assert response.status_code == 200
    assert response.json()["state"] == "running"

    attempt = await _get_attempt(settings, uuid.UUID(claim_payload["attempt_id"]))
    assert attempt is not None
    assert attempt.state is JobAttemptState.RUNNING


async def test_complete_attempt_marks_job_completed(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "m5-primary")
        job_id = await _create_job(client, settings)
        claim_payload = (
            await client.post(
                "/api/v1/workers/me/jobs/claim",
                headers={"Authorization": f"Bearer {credential}"},
            )
        ).json()
        response = await client.post(
            f"/api/v1/job-attempts/{claim_payload['attempt_id']}/complete",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": claim_payload["lease_token"],
            },
            json={"result": {"ok": True}},
        )

    assert response.status_code == 200
    job = await _get_job(settings, job_id)
    assert job is not None
    assert job.state is JobState.COMPLETED
    assert job.result == {"ok": True}


async def test_fail_attempt_retryable_requeues_job(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "m5-primary")
        job_id = await _create_job(client, settings)
        claim_payload = (
            await client.post(
                "/api/v1/workers/me/jobs/claim",
                headers={"Authorization": f"Bearer {credential}"},
            )
        ).json()
        response = await client.post(
            f"/api/v1/job-attempts/{claim_payload['attempt_id']}/fail",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": claim_payload["lease_token"],
            },
            json={
                "error_code": "TEMP_FAIL",
                "error_message": "temporary failure",
                "retryable": True,
            },
        )

    assert response.status_code == 200
    job = await _get_job(settings, job_id)
    assert job is not None
    assert job.state is JobState.QUEUED


async def test_fail_attempt_non_retryable_marks_job_failed(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "m5-primary")
        job_id = await _create_job(client, settings)
        claim_payload = (
            await client.post(
                "/api/v1/workers/me/jobs/claim",
                headers={"Authorization": f"Bearer {credential}"},
            )
        ).json()
        response = await client.post(
            f"/api/v1/job-attempts/{claim_payload['attempt_id']}/fail",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": claim_payload["lease_token"],
            },
            json={
                "error_code": "FATAL_FAIL",
                "error_message": "fatal failure",
                "retryable": False,
            },
        )

    assert response.status_code == 200
    job = await _get_job(settings, job_id)
    assert job is not None
    assert job.state is JobState.FAILED


async def test_revoked_worker_cannot_claim(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        worker_id, credential = await _enroll_approve_online_worker(client, settings, "m5-primary")
        await client.post(
            f"/api/v1/workers/{worker_id}/revoke",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        await _create_job(client, settings)
        response = await client.post(
            "/api/v1/workers/me/jobs/claim",
            headers={"Authorization": f"Bearer {credential}"},
        )

    assert response.status_code == 403


async def test_job_leasing_writes_audit_events(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "m5-primary")
        await _create_job(client, settings)
        claim_payload = (
            await client.post(
                "/api/v1/workers/me/jobs/claim",
                headers={"Authorization": f"Bearer {credential}"},
            )
        ).json()
        await client.post(
            f"/api/v1/job-attempts/{claim_payload['attempt_id']}/heartbeat",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": claim_payload["lease_token"],
            },
            json={"payload": {}},
        )
        await client.post(
            f"/api/v1/job-attempts/{claim_payload['attempt_id']}/complete",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": claim_payload["lease_token"],
            },
            json={"result": {"ok": True}},
        )

    event_types = {event.event_type for event in await _get_audit_events(settings)}
    assert {
        "job.created",
        "job.claimed",
        "job_attempt.heartbeat_received",
        "job.completed",
    }.issubset(event_types)


async def test_concurrent_claim_allows_only_one_winner(settings: Settings) -> None:
    await _clear_job_leasing_tables(settings)
    app = create_app()

    async with _client(app) as client_one, _client(app) as client_two:
        _, credential_one = await _enroll_approve_online_worker(client_one, settings, "m5-primary")
        _, credential_two = await _enroll_approve_online_worker(
            client_two,
            settings,
            "m1-secondary",
        )
        job_id = await _create_job(client_one, settings)

        async def claim(client: AsyncClient, credential: str) -> Response:
            return await client.post(
                "/api/v1/workers/me/jobs/claim",
                headers={"Authorization": f"Bearer {credential}"},
            )

        response_one, response_two = await asyncio.gather(
            claim(client_one, credential_one),
            claim(client_two, credential_two),
        )

    statuses = sorted([response_one.status_code, response_two.status_code])
    assert statuses == [200, 204]

    job = await _get_job(settings, job_id)
    active_attempt_count = await _count_active_attempts(settings, job_id)
    assert job is not None
    assert job.state is JobState.RUNNING
    assert active_attempt_count == 1


def _client(app: object) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")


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
            "max_concurrent_jobs": 2,
        },
    )
    enroll_response.raise_for_status()
    worker_id = uuid.UUID(enroll_response.json()["worker_id"])

    approve_response = await client.post(
        f"/api/v1/workers/{worker_id}/approve",
        headers={"X-Admin-Token": settings.admin_api_token},
        json={
            "trust_level": "standard",
            "allowed_job_types": ["echo"],
            "max_concurrent_jobs": 2,
        },
    )
    approve_response.raise_for_status()
    credential = approve_response.json()["credential_token"]

    heartbeat_response = await client.post(
        f"/api/v1/workers/{worker_id}/heartbeat",
        headers={"Authorization": f"Bearer {credential}"},
        json={"payload": {}},
    )
    heartbeat_response.raise_for_status()
    return worker_id, credential


async def _create_job(client: AsyncClient, settings: Settings) -> uuid.UUID:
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
    response.raise_for_status()
    return uuid.UUID(response.json()["job_id"])


async def _clear_job_leasing_tables(settings: Settings) -> None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        for model in (AuditEvent, WorkerHeartbeat, WorkerCredential, JobAttempt, Job, Worker):
            await session.execute(delete(model))
        await session.commit()
    await db_factory.engine.dispose()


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
            .order_by(JobAttempt.attempt_number.asc())
        )
        attempts = list(result.scalars().all())
    await db_factory.engine.dispose()
    return attempts


async def _count_active_attempts(settings: Settings, job_id: uuid.UUID) -> int:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        result = await session.execute(
            select(func.count(JobAttempt.id)).where(
                JobAttempt.job_id == job_id,
                JobAttempt.state.in_([JobAttemptState.ASSIGNED, JobAttemptState.RUNNING]),
            )
        )
        count = int(result.scalar_one())
    await db_factory.engine.dispose()
    return count


async def _get_audit_events(settings: Settings) -> list[AuditEvent]:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        result = await session.execute(select(AuditEvent).order_by(AuditEvent.created_at.asc()))
        events = list(result.scalars().all())
    await db_factory.engine.dispose()
    return events
