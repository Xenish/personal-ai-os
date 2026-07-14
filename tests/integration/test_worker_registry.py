from __future__ import annotations

import hashlib
import uuid

from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from personal_ai_os.api.app import create_app
from personal_ai_os.persistence.db import DatabaseSessionFactory
from personal_ai_os.persistence.models.audit import AuditEvent
from personal_ai_os.persistence.models.workers import Worker, WorkerCredential, WorkerHeartbeat
from personal_ai_os.settings import Settings


async def test_worker_enroll_creates_pending_approval_worker(settings: Settings) -> None:
    await _clear_worker_registry_tables(settings)
    app = create_app()

    async with _client(app) as client:
        response = await client.post(
            "/api/v1/workers/enroll",
            json={
                "display_name": "m5-primary",
                "public_key": None,
                "capabilities": ["python", "docker"],
                "allowed_job_types": ["echo"],
                "max_concurrent_jobs": 2,
            },
        )

    assert response.status_code == 201
    payload = response.json()
    assert payload["state"] == "pending_approval"

    worker_id = uuid.UUID(payload["worker_id"])
    db_worker = await _get_worker(settings, worker_id)
    assert db_worker is not None
    assert db_worker.state.value == "pending_approval"
    assert db_worker.trust_level.value == "standard"


async def test_worker_approve_creates_hashed_credential(settings: Settings) -> None:
    await _clear_worker_registry_tables(settings)
    app = create_app()

    async with _client(app) as client:
        worker_id = await _enroll_worker(client)
        response = await client.post(
            f"/api/v1/workers/{worker_id}/approve",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={
                "trust_level": "high",
                "allowed_job_types": ["echo", "python_script_job"],
                "max_concurrent_jobs": 4,
            },
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["worker"]["state"] == "offline"
    assert payload["credential_token"]

    credentials = await _get_worker_credentials(settings, worker_id)
    assert len(credentials) == 1
    assert (
        credentials[0].credential_hash
        == hashlib.sha256(payload["credential_token"].encode("utf-8")).hexdigest()
    )
    assert credentials[0].credential_hash != payload["credential_token"]
    assert credentials[0].revoked_at is None


async def test_worker_approve_duplicate_returns_conflict(settings: Settings) -> None:
    await _clear_worker_registry_tables(settings)
    app = create_app()

    async with _client(app) as client:
        worker_id = await _enroll_worker(client)
        await client.post(
            f"/api/v1/workers/{worker_id}/approve",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={
                "trust_level": "standard",
                "allowed_job_types": ["echo"],
                "max_concurrent_jobs": 1,
            },
        )
        response = await client.post(
            f"/api/v1/workers/{worker_id}/approve",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={
                "trust_level": "standard",
                "allowed_job_types": ["echo"],
                "max_concurrent_jobs": 1,
            },
        )

    assert response.status_code == 409


async def test_worker_heartbeat_requires_auth(settings: Settings) -> None:
    await _clear_worker_registry_tables(settings)
    app = create_app()

    async with _client(app) as client:
        worker_id = await _enroll_worker(client)
        response = await client.post(
            f"/api/v1/workers/{worker_id}/heartbeat",
            json={"payload": {"load": 0.1}},
        )

    assert response.status_code == 401


async def test_worker_heartbeat_rejects_wrong_credential(settings: Settings) -> None:
    await _clear_worker_registry_tables(settings)
    app = create_app()

    async with _client(app) as client:
        worker_id, _ = await _enroll_and_approve_worker(client, settings)
        response = await client.post(
            f"/api/v1/workers/{worker_id}/heartbeat",
            headers={"Authorization": "Bearer wrong-token"},
            json={"payload": {"load": 0.1}},
        )

    assert response.status_code == 403


async def test_worker_heartbeat_updates_worker_and_creates_record(settings: Settings) -> None:
    await _clear_worker_registry_tables(settings)
    app = create_app()

    async with _client(app) as client:
        worker_id, credential = await _enroll_and_approve_worker(client, settings)
        response = await client.post(
            f"/api/v1/workers/{worker_id}/heartbeat",
            headers={"Authorization": f"Bearer {credential}"},
            json={"payload": {"load": 0.1}},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["state"] == "online"

    worker = await _get_worker(settings, worker_id)
    heartbeats = await _get_worker_heartbeats(settings, worker_id)
    assert worker is not None
    assert worker.state.value == "online"
    assert worker.last_heartbeat_at is not None
    assert len(heartbeats) == 1
    assert heartbeats[0].payload == {"load": 0.1}


async def test_worker_detail_reports_static_capabilities_for_secondary_worker(
    settings: Settings,
) -> None:
    await _clear_worker_registry_tables(settings)
    app = create_app()

    async with _client(app) as client:
        response = await client.post(
            "/api/v1/workers/enroll",
            json={
                "display_name": "m1-secondary",
                "public_key": None,
                "capabilities": ["python", "arm64"],
                "allowed_job_types": ["echo"],
                "max_concurrent_jobs": 1,
            },
        )
        worker_id = uuid.UUID(response.json()["worker_id"])
        await client.post(
            f"/api/v1/workers/{worker_id}/approve",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={
                "trust_level": "standard",
                "allowed_job_types": ["echo"],
                "max_concurrent_jobs": 1,
            },
        )
        detail_response = await client.get(
            f"/api/v1/workers/{worker_id}",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert detail_response.status_code == 200
    payload = detail_response.json()
    assert payload["display_name"] == "m1-secondary"
    assert payload["capabilities"] == ["python", "arm64"]
    assert payload["allowed_job_types"] == ["echo"]


async def test_worker_list_and_get_require_admin_token(settings: Settings) -> None:
    await _clear_worker_registry_tables(settings)
    app = create_app()

    async with _client(app) as client:
        worker_id = await _enroll_worker(client)
        list_response = await client.get("/api/v1/workers")
        detail_response = await client.get(f"/api/v1/workers/{worker_id}")

    assert list_response.status_code == 401
    assert detail_response.status_code == 401


async def test_worker_drain_is_idempotent(settings: Settings) -> None:
    await _clear_worker_registry_tables(settings)
    app = create_app()

    async with _client(app) as client:
        worker_id, credential = await _enroll_and_approve_worker(client, settings)
        await client.post(
            f"/api/v1/workers/{worker_id}/heartbeat",
            headers={"Authorization": f"Bearer {credential}"},
            json={"payload": {}},
        )
        first_response = await client.post(
            f"/api/v1/workers/{worker_id}/drain",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        second_response = await client.post(
            f"/api/v1/workers/{worker_id}/drain",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert first_response.status_code == 200
    assert second_response.status_code == 200
    assert first_response.json()["state"] == "draining"
    assert second_response.json()["state"] == "draining"


async def test_worker_revoke_revokes_credentials_and_blocks_heartbeat(settings: Settings) -> None:
    await _clear_worker_registry_tables(settings)
    app = create_app()

    async with _client(app) as client:
        worker_id, credential = await _enroll_and_approve_worker(client, settings)
        revoke_response = await client.post(
            f"/api/v1/workers/{worker_id}/revoke",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        heartbeat_response = await client.post(
            f"/api/v1/workers/{worker_id}/heartbeat",
            headers={"Authorization": f"Bearer {credential}"},
            json={"payload": {}},
        )

    assert revoke_response.status_code == 200
    assert revoke_response.json()["state"] == "revoked"
    assert heartbeat_response.status_code == 403

    credentials = await _get_worker_credentials(settings, worker_id)
    assert len(credentials) == 1
    assert credentials[0].revoked_at is not None


async def test_worker_registry_writes_audit_events(settings: Settings) -> None:
    await _clear_worker_registry_tables(settings)
    app = create_app()

    async with _client(app) as client:
        worker_id, credential = await _enroll_and_approve_worker(client, settings)
        await client.post(
            f"/api/v1/workers/{worker_id}/heartbeat",
            headers={"Authorization": f"Bearer {credential}"},
            json={"payload": {}},
        )
        await client.post(
            f"/api/v1/workers/{worker_id}/drain",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        await client.post(
            f"/api/v1/workers/{worker_id}/revoke",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    event_types = {event.event_type for event in await _get_audit_events(settings)}
    assert {
        "worker.enrolled",
        "worker.approved",
        "worker.heartbeat_received",
        "worker.draining_requested",
        "worker.revoked",
    }.issubset(event_types)


async def _enroll_worker(client: AsyncClient) -> uuid.UUID:
    response = await client.post(
        "/api/v1/workers/enroll",
        json={
            "display_name": "m5-primary",
            "public_key": None,
            "capabilities": ["python"],
            "allowed_job_types": ["echo"],
            "max_concurrent_jobs": 1,
        },
    )
    response.raise_for_status()
    return uuid.UUID(response.json()["worker_id"])


async def _enroll_and_approve_worker(
    client: AsyncClient,
    settings: Settings,
) -> tuple[uuid.UUID, str]:
    worker_id = await _enroll_worker(client)
    response = await client.post(
        f"/api/v1/workers/{worker_id}/approve",
        headers={"X-Admin-Token": settings.admin_api_token},
        json={
            "trust_level": "standard",
            "allowed_job_types": ["echo"],
            "max_concurrent_jobs": 2,
        },
    )
    response.raise_for_status()
    return worker_id, response.json()["credential_token"]


def _client(app: object) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")


async def _clear_worker_registry_tables(settings: Settings) -> None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        for model in (AuditEvent, WorkerHeartbeat, WorkerCredential, Worker):
            await session.execute(delete(model))
        await session.commit()
    await db_factory.engine.dispose()


async def _get_worker(settings: Settings, worker_id: uuid.UUID) -> Worker | None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        worker = await session.get(Worker, worker_id)
    await db_factory.engine.dispose()
    return worker


async def _get_worker_credentials(
    settings: Settings,
    worker_id: uuid.UUID,
) -> list[WorkerCredential]:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        result = await session.execute(
            select(WorkerCredential)
            .where(WorkerCredential.worker_id == worker_id)
            .order_by(WorkerCredential.created_at.asc())
        )
        credentials = list(result.scalars().all())
    await db_factory.engine.dispose()
    return credentials


async def _get_worker_heartbeats(
    settings: Settings,
    worker_id: uuid.UUID,
) -> list[WorkerHeartbeat]:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        result = await session.execute(
            select(WorkerHeartbeat)
            .where(WorkerHeartbeat.worker_id == worker_id)
            .order_by(WorkerHeartbeat.observed_at.asc())
        )
        heartbeats = list(result.scalars().all())
    await db_factory.engine.dispose()
    return heartbeats


async def _get_audit_events(settings: Settings) -> list[AuditEvent]:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        result = await session.execute(select(AuditEvent).order_by(AuditEvent.created_at.asc()))
        events = list(result.scalars().all())
    await db_factory.engine.dispose()
    return events
