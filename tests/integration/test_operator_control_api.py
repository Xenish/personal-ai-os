from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select, update

from personal_ai_os.api.app import create_app
from personal_ai_os.persistence.db import DatabaseSessionFactory
from personal_ai_os.persistence.models.audit import AuditEvent
from personal_ai_os.persistence.models.jobs import Job, JobArtifact, JobAttempt
from personal_ai_os.persistence.models.workers import (
    Worker,
    WorkerCredential,
    WorkerHeartbeat,
    WorkerPairing,
)
from personal_ai_os.settings import Settings

FORBIDDEN_FIELDS = (
    "credential_hash",
    "token_hash",
    "lease_token_hash",
    "pairing_code_hash",
    "bootstrap_secret_hash",
    "storage_key",
    "/Users/",
)


async def test_admin_can_create_pairing_code_and_worker_can_claim_and_receive_single_use_credential(
    settings: Settings,
) -> None:
    await _clear_operator_tables(settings)
    app = create_app()

    async with _client(app) as client:
        create_response = await client.post(
            "/api/v1/worker-pairings",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        assert create_response.status_code == 201
        pairing_id = uuid.UUID(create_response.json()["pairing_id"])
        pairing_code = create_response.json()["pairing_code"]

        claim_response = await client.post(
            "/api/v1/worker-pairings/claim",
            json={
                "pairing_code": pairing_code,
                "display_name": "M1 Secondary",
                "public_key": None,
                "reported_capabilities": ["python", "docker"],
                "agent_version": "1.2.3",
            },
        )
        assert claim_response.status_code == 200
        bootstrap_secret = claim_response.json()["bootstrap_secret"]

        pairing = await _get_pairing(settings, pairing_id)
        assert pairing is not None
        assert pairing.pairing_code_hash != pairing_code
        assert pairing.bootstrap_secret_hash != bootstrap_secret

        approve_response = await client.post(
            f"/api/v1/worker-pairings/{pairing_id}/approve",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={
                "trust_level": "high",
                "allowed_job_types": ["python_script_job"],
                "approved_capabilities": ["python"],
                "max_concurrent_jobs": 2,
                "display_name_override": "M1 Approved",
            },
        )
        assert approve_response.status_code == 200

        status_response = await client.get(
            f"/api/v1/worker-pairings/{pairing_id}/status",
            headers={"Authorization": f"Bearer {bootstrap_secret}"},
        )
        assert status_response.status_code == 200
        credential = status_response.json()["worker_credential"]
        assert credential

        second_status_response = await client.get(
            f"/api/v1/worker-pairings/{pairing_id}/status",
            headers={"Authorization": f"Bearer {bootstrap_secret}"},
        )
        assert second_status_response.status_code == 200
        assert second_status_response.json()["worker_credential"] is None

    status_payload = status_response.json()
    credentials = await _get_worker_credentials(
        settings,
        uuid.UUID(status_payload["worker_id"]),
    )
    assert len(credentials) == 1
    assert credentials[0].credential_hash != credential


async def test_invalid_or_expired_pairing_code_is_rejected(settings: Settings) -> None:
    await _clear_operator_tables(settings)
    app = create_app()

    async with _client(app) as client:
        invalid = await client.post(
            "/api/v1/worker-pairings/claim",
            json={
                "pairing_code": "wrong",
                "display_name": "x",
                "public_key": None,
                "reported_capabilities": [],
                "agent_version": "1",
            },
        )
        assert invalid.status_code == 403

        created = await client.post(
            "/api/v1/worker-pairings",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        pairing_id = uuid.UUID(created.json()["pairing_id"])
        pairing_code = created.json()["pairing_code"]
        await _expire_pairing_code(settings, pairing_id)

        expired = await client.post(
            "/api/v1/worker-pairings/claim",
            json={
                "pairing_code": pairing_code,
                "display_name": "x",
                "public_key": None,
                "reported_capabilities": [],
                "agent_version": "1",
            },
        )
        assert expired.status_code == 409


async def test_pairing_code_cannot_be_claimed_twice_and_pending_pairing_is_listed(
    settings: Settings,
) -> None:
    await _clear_operator_tables(settings)
    app = create_app()

    async with _client(app) as client:
        created = await client.post(
            "/api/v1/worker-pairings",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        pairing_id = uuid.UUID(created.json()["pairing_id"])
        pairing_code = created.json()["pairing_code"]

        first = await client.post(
            "/api/v1/worker-pairings/claim",
            json={
                "pairing_code": pairing_code,
                "display_name": "worker-a",
                "public_key": None,
                "reported_capabilities": ["python"],
                "agent_version": "1",
            },
        )
        assert first.status_code == 200

        second = await client.post(
            "/api/v1/worker-pairings/claim",
            json={
                "pairing_code": pairing_code,
                "display_name": "worker-b",
                "public_key": None,
                "reported_capabilities": ["python"],
                "agent_version": "1",
            },
        )
        assert second.status_code == 409

        pairings = await client.get(
            "/api/v1/worker-pairings",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        assert pairings.status_code == 200
        assert any(item["pairing_id"] == str(pairing_id) for item in pairings.json()["items"])


async def test_non_admin_cannot_create_pairing_code(settings: Settings) -> None:
    await _clear_operator_tables(settings)
    app = create_app()

    async with _client(app) as client:
        response = await client.post("/api/v1/worker-pairings")

    assert response.status_code == 401


async def test_rejected_pairing_cannot_receive_credential(settings: Settings) -> None:
    await _clear_operator_tables(settings)
    app = create_app()

    async with _client(app) as client:
        pairing_id, bootstrap_secret = await _create_claimed_pairing(client, settings, "worker-a")
        reject_response = await client.post(
            f"/api/v1/worker-pairings/{pairing_id}/reject",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        assert reject_response.status_code == 200

        status_response = await client.get(
            f"/api/v1/worker-pairings/{pairing_id}/status",
            headers={"Authorization": f"Bearer {bootstrap_secret}"},
        )
        assert status_response.status_code == 200
        assert status_response.json()["status"] == "rejected"
        assert status_response.json()["worker_credential"] is None


async def test_worker_and_job_operator_lists_support_filters_and_deterministic_pagination(
    settings: Settings,
) -> None:
    await _clear_operator_tables(settings)
    app = create_app()

    async with _client(app) as client:
        first_worker_id, first_credential = await _pair_approve_and_get_credential(
            client,
            settings,
            display_name="alpha",
            reported_capabilities=["python", "docker"],
            approved_capabilities=["python"],
        )
        await _heartbeat_worker(client, first_worker_id, first_credential)
        second_worker_id, _ = await _pair_approve_and_get_credential(
            client,
            settings,
            display_name="beta",
            reported_capabilities=["python"],
            approved_capabilities=["python"],
        )
        await _create_job(
            client,
            settings,
            payload={"message": "one"},
            required_capabilities=["python"],
        )
        await _create_job(
            client,
            settings,
            payload={"message": "two"},
            required_capabilities=["python"],
        )

        workers_page_one = await client.get(
            "/api/v1/operator/workers?limit=1&search=a&effective_capability=python",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        assert workers_page_one.status_code == 200
        assert len(workers_page_one.json()["items"]) == 1
        next_cursor = workers_page_one.json()["next_cursor"]
        assert next_cursor is not None

        workers_page_two = await client.get(
            f"/api/v1/operator/workers?limit=1&cursor={next_cursor}",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        assert workers_page_two.status_code == 200
        assert workers_page_two.json()["items"]
        assert (
            workers_page_one.json()["items"][0]["worker_id"]
            != workers_page_two.json()["items"][0]["worker_id"]
        )

        jobs_page = await client.get(
            f"/api/v1/operator/jobs?limit=10&worker_id={first_worker_id}",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        assert jobs_page.status_code == 200
        assert jobs_page.json()["items"] == []

        del second_worker_id


async def test_operator_job_detail_artifacts_events_and_cancellation_are_sanitized(
    settings: Settings,
) -> None:
    await _clear_operator_tables(settings)
    app = create_app()

    async with _client(app) as client:
        worker_id, credential = await _pair_approve_and_get_credential(
            client,
            settings,
            display_name="runner",
            reported_capabilities=["python"],
            approved_capabilities=["python"],
        )
        await _heartbeat_worker(client, worker_id, credential)
        job_id = await _create_job(client, settings, payload={"message": "hello"})
        artifact_id = await _create_input_artifact(client, settings, job_id)

        detail_response = await client.get(
            f"/api/v1/operator/jobs/{job_id}",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        assert detail_response.status_code == 200
        serialized = json.dumps(detail_response.json())
        for forbidden in FORBIDDEN_FIELDS:
            assert forbidden not in serialized

        artifacts_response = await client.get(
            f"/api/v1/operator/jobs/{job_id}/artifacts",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        assert artifacts_response.status_code == 200
        assert artifacts_response.json()[0]["artifact_id"] == str(artifact_id)

        artifact_detail = await client.get(
            f"/api/v1/operator/artifacts/{artifact_id}",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        assert artifact_detail.status_code == 200
        assert "storage_key" not in json.dumps(artifact_detail.json())

        events_response = await client.get(
            "/api/v1/operator/events",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        assert events_response.status_code == 200
        assert "credential_hash" not in json.dumps(events_response.json())

        cancel_response = await client.post(
            f"/api/v1/operator/jobs/{job_id}/cancel",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        assert cancel_response.status_code == 200
        assert cancel_response.json()["state"] == "cancelled"


async def test_running_job_cancellation_returns_conflict(settings: Settings) -> None:
    await _clear_operator_tables(settings)
    app = create_app()

    async with _client(app) as client:
        worker_id, credential = await _pair_approve_and_get_credential(
            client,
            settings,
            display_name="runner",
            reported_capabilities=["python"],
            approved_capabilities=["python"],
        )
        await _heartbeat_worker(client, worker_id, credential)
        job_id = await _create_job(client, settings, payload={"message": "hello"})
        claim_response = await client.post(
            "/api/v1/workers/me/jobs/claim",
            headers={"Authorization": f"Bearer {credential}"},
        )
        assert claim_response.status_code == 200

        cancel_response = await client.post(
            f"/api/v1/operator/jobs/{job_id}/cancel",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        assert cancel_response.status_code == 409


async def _create_claimed_pairing(
    client: AsyncClient,
    settings: Settings,
    display_name: str,
    reported_capabilities: list[str] | None = None,
) -> tuple[uuid.UUID, str]:
    created = await client.post(
        "/api/v1/worker-pairings",
        headers={"X-Admin-Token": settings.admin_api_token},
    )
    pairing_id = uuid.UUID(created.json()["pairing_id"])
    pairing_code = created.json()["pairing_code"]
    claimed = await client.post(
        "/api/v1/worker-pairings/claim",
        json={
            "pairing_code": pairing_code,
            "display_name": display_name,
            "public_key": None,
            "reported_capabilities": reported_capabilities or ["python"],
            "agent_version": "1.0.0",
        },
    )
    assert claimed.status_code == 200
    return pairing_id, claimed.json()["bootstrap_secret"]


async def _pair_approve_and_get_credential(
    client: AsyncClient,
    settings: Settings,
    *,
    display_name: str,
    reported_capabilities: list[str],
    approved_capabilities: list[str],
) -> tuple[uuid.UUID, str]:
    pairing_id, bootstrap_secret = await _create_claimed_pairing(
        client,
        settings,
        display_name,
        reported_capabilities,
    )
    approve = await client.post(
        f"/api/v1/worker-pairings/{pairing_id}/approve",
        headers={"X-Admin-Token": settings.admin_api_token},
        json={
            "trust_level": "standard",
            "allowed_job_types": ["echo"],
            "approved_capabilities": approved_capabilities,
            "max_concurrent_jobs": 1,
            "display_name_override": display_name,
        },
    )
    assert approve.status_code == 200
    status_response = await client.get(
        f"/api/v1/worker-pairings/{pairing_id}/status",
        headers={"Authorization": f"Bearer {bootstrap_secret}"},
    )
    assert status_response.status_code == 200
    payload = status_response.json()
    return uuid.UUID(payload["worker_id"]), payload["worker_credential"]


async def _heartbeat_worker(client: AsyncClient, worker_id: uuid.UUID, credential: str) -> None:
    response = await client.post(
        f"/api/v1/workers/{worker_id}/heartbeat",
        headers={"Authorization": f"Bearer {credential}"},
        json={"payload": {"status": "idle"}},
    )
    assert response.status_code == 200


async def _create_job(
    client: AsyncClient,
    settings: Settings,
    *,
    payload: dict[str, object],
    required_capabilities: list[str] | None = None,
) -> uuid.UUID:
    response = await client.post(
        "/api/v1/jobs",
        headers={"X-Admin-Token": settings.admin_api_token},
        json={
            "job_type": "echo",
            "priority": 0,
            "payload": payload,
            "required_capabilities": required_capabilities or ["python"],
            "required_trust_level": "standard",
            "max_attempts": 2,
        },
    )
    assert response.status_code == 201
    return uuid.UUID(response.json()["job_id"])


async def _create_input_artifact(
    client: AsyncClient,
    settings: Settings,
    job_id: uuid.UUID,
) -> uuid.UUID:
    response = await client.post(
        f"/api/v1/jobs/{job_id}/artifacts/input",
        headers={"X-Admin-Token": settings.admin_api_token},
        data={"logical_path": "main.py"},
        files={"upload": ("main.py", b"print('hi')", "text/x-python")},
    )
    assert response.status_code == 201
    return uuid.UUID(response.json()["artifact_id"])


async def _get_pairing(settings: Settings, pairing_id: uuid.UUID) -> WorkerPairing | None:
    async with DatabaseSessionFactory(settings.database_url).session() as session:
        return await session.get(WorkerPairing, pairing_id)


async def _get_worker_credentials(
    settings: Settings,
    worker_id: uuid.UUID,
) -> list[WorkerCredential]:
    async with DatabaseSessionFactory(settings.database_url).session() as session:
        result = await session.execute(
            select(WorkerCredential)
            .where(WorkerCredential.worker_id == worker_id)
            .order_by(WorkerCredential.created_at.asc())
        )
        return list(result.scalars().all())


async def _expire_pairing_code(settings: Settings, pairing_id: uuid.UUID) -> None:
    async with DatabaseSessionFactory(settings.database_url).session() as session:
        await session.execute(
            update(WorkerPairing)
            .where(WorkerPairing.id == pairing_id)
            .values(pairing_code_expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )
        await session.commit()


async def _clear_operator_tables(settings: Settings) -> None:
    async with DatabaseSessionFactory(settings.database_url).session() as session:
        for model in (
            WorkerHeartbeat,
            WorkerCredential,
            WorkerPairing,
            JobArtifact,
            JobAttempt,
            Job,
            Worker,
            AuditEvent,
        ):
            await session.execute(delete(model))
        await session.commit()


def _transport(app: FastAPI) -> ASGITransport:
    return ASGITransport(app=app)


def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=_transport(app), base_url="http://testserver")
