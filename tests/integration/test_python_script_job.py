from __future__ import annotations

import asyncio
import contextlib
import os
import subprocess
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from personal_ai_os.api.app import create_app
from personal_ai_os.domain.jobs.types import ArtifactRole, JobAttemptState, JobState
from personal_ai_os.domain.workers.types import WorkerState
from personal_ai_os.persistence.db import DatabaseSessionFactory
from personal_ai_os.persistence.models.jobs import Job, JobArtifact, JobAttempt
from personal_ai_os.persistence.models.workers import Worker, WorkerCredential, WorkerHeartbeat
from personal_ai_os.settings import Settings
from personal_ai_os.worker.client import CoreApiClient
from personal_ai_os.worker.runtime import WorkerRuntime

DOCKER_TEST_IMAGE = os.environ.get("SANDBOX_TEST_IMAGE_REFERENCE", "python:3.12-alpine")


async def test_python_script_job_starts_created_and_cannot_be_claimed(settings: Settings) -> None:
    await _clear_python_job_tables(settings)
    app = _create_app_with_env({"SANDBOX_IMAGE_REFERENCE": DOCKER_TEST_IMAGE})

    async with _client(app) as client:
        worker_id, credential = await _enroll_approve_online_worker(
            client,
            settings,
            display_name="python-worker",
            capabilities=["docker", "python_script_v1"],
            allowed_job_types=["python_script"],
        )
        response = await client.post(
            "/api/v1/jobs",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={"job_type": "python_script", "priority": 0, "max_attempts": 2},
        )
        claim = await client.post(
            "/api/v1/workers/me/jobs/claim",
            headers={"Authorization": f"Bearer {credential}"},
        )

    assert response.status_code == 201
    assert response.json()["state"] == "created"
    assert claim.status_code == 204
    job = await _get_job(settings, uuid.UUID(response.json()["job_id"]))
    worker = await _get_worker(settings, worker_id)
    assert job is not None
    assert worker is not None
    assert job.state is JobState.CREATED
    assert worker.state in {WorkerState.ONLINE, WorkerState.OFFLINE}


async def test_python_script_enqueue_requires_script_artifact(settings: Settings) -> None:
    await _clear_python_job_tables(settings)
    app = _create_app_with_env({"SANDBOX_IMAGE_REFERENCE": DOCKER_TEST_IMAGE})

    async with _client(app) as client:
        create = await client.post(
            "/api/v1/jobs",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={"job_type": "python_script", "priority": 0, "max_attempts": 2},
        )
        job_id = create.json()["job_id"]
        enqueue = await client.post(
            f"/api/v1/jobs/{job_id}/enqueue",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={
                "schema_version": 1,
                "script_artifact_id": str(uuid.uuid4()),
                "arguments": [],
            },
        )

    assert enqueue.status_code == 404


async def test_python_script_enqueue_rejects_another_jobs_artifact(settings: Settings) -> None:
    await _clear_python_job_tables(settings)
    app = _create_app_with_env({"SANDBOX_IMAGE_REFERENCE": DOCKER_TEST_IMAGE})

    async with _client(app) as client:
        first_job_id = await _create_python_script_draft_job(client, settings)
        second_job_id = await _create_python_script_draft_job(client, settings)
        upload = await client.post(
            f"/api/v1/jobs/{first_job_id}/artifacts/input",
            headers={"X-Admin-Token": settings.admin_api_token},
            files={
                "logical_path": (None, "script.py"),
                "upload": ("script.py", b"print('hi')", "text/x-python"),
            },
        )
        enqueue = await client.post(
            f"/api/v1/jobs/{second_job_id}/enqueue",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={
                "schema_version": 1,
                "script_artifact_id": upload.json()["artifact_id"],
                "arguments": [],
            },
        )

    assert enqueue.status_code == 409


async def test_python_script_enqueue_locks_input_artifacts(settings: Settings) -> None:
    await _clear_python_job_tables(settings)
    app = _create_app_with_env({"SANDBOX_IMAGE_REFERENCE": DOCKER_TEST_IMAGE})

    async with _client(app) as client:
        job_id = await _create_python_script_draft_job(client, settings)
        upload = await client.post(
            f"/api/v1/jobs/{job_id}/artifacts/input",
            headers={"X-Admin-Token": settings.admin_api_token},
            files={
                "logical_path": (None, "script.py"),
                "upload": ("script.py", b"print('hi')", "text/x-python"),
            },
        )
        artifact_id = upload.json()["artifact_id"]
        enqueue = await client.post(
            f"/api/v1/jobs/{job_id}/enqueue",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={
                "schema_version": 1,
                "script_artifact_id": artifact_id,
                "arguments": [],
            },
        )
        second_upload = await client.post(
            f"/api/v1/jobs/{job_id}/artifacts/input",
            headers={"X-Admin-Token": settings.admin_api_token},
            files={
                "logical_path": (None, "second.py"),
                "upload": ("second.py", b"print('later')", "text/x-python"),
            },
        )

    assert enqueue.status_code == 200
    assert second_upload.status_code == 409


async def test_python_script_duplicate_enqueue_is_rejected(settings: Settings) -> None:
    await _clear_python_job_tables(settings)
    app = _create_app_with_env({"SANDBOX_IMAGE_REFERENCE": DOCKER_TEST_IMAGE})

    async with _client(app) as client:
        job_id = await _create_python_script_draft_job(client, settings)
        upload = await client.post(
            f"/api/v1/jobs/{job_id}/artifacts/input",
            headers={"X-Admin-Token": settings.admin_api_token},
            files={
                "logical_path": (None, "script.py"),
                "upload": ("script.py", b"print('hi')", "text/x-python"),
            },
        )
        artifact_id = upload.json()["artifact_id"]
        first = await client.post(
            f"/api/v1/jobs/{job_id}/enqueue",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={
                "schema_version": 1,
                "script_artifact_id": artifact_id,
                "arguments": [],
            },
        )
        second = await client.post(
            f"/api/v1/jobs/{job_id}/enqueue",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={
                "schema_version": 1,
                "script_artifact_id": artifact_id,
                "arguments": [],
            },
        )

    assert first.status_code == 200
    assert second.status_code == 409


async def test_ineligible_worker_cannot_claim_enqueued_python_script(settings: Settings) -> None:
    await _clear_python_job_tables(settings)
    app = _create_app_with_env({"SANDBOX_IMAGE_REFERENCE": DOCKER_TEST_IMAGE})

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(
            client,
            settings,
            display_name="echo-only-worker",
            capabilities=["python"],
            allowed_job_types=["echo"],
        )
        await _create_and_enqueue_python_script_job(client, settings, b"print('hello')")
        claim = await client.post(
            "/api/v1/workers/me/jobs/claim",
            headers={"Authorization": f"Bearer {credential}"},
        )

    assert claim.status_code == 204


async def test_output_upload_idempotency_returns_existing_artifact(settings: Settings) -> None:
    await _clear_python_job_tables(settings)
    app = _create_app_with_env({"SANDBOX_IMAGE_REFERENCE": DOCKER_TEST_IMAGE})

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(
            client,
            settings,
            display_name="python-worker",
            capabilities=["docker", "python_script_v1"],
            allowed_job_types=["python_script"],
        )
        await _create_and_enqueue_python_script_job(client, settings, b"print('hello')")
        claim = await client.post(
            "/api/v1/workers/me/jobs/claim",
            headers={"Authorization": f"Bearer {credential}"},
        )
        assert claim.status_code == 200
        claim_payload = claim.json()
        headers = {
            "Authorization": f"Bearer {credential}",
            "X-Lease-Token": claim_payload["lease_token"],
            "Idempotency-Key": "same-output-key",
        }
        first = await client.post(
            f"/api/v1/job-attempts/{claim_payload['attempt_id']}/artifacts/output",
            headers=headers,
            files={
                "logical_path": (None, "result.txt"),
                "upload": ("result.txt", b"hello", "text/plain"),
            },
        )
        second = await client.post(
            f"/api/v1/job-attempts/{claim_payload['attempt_id']}/artifacts/output",
            headers=headers,
            files={
                "logical_path": (None, "result.txt"),
                "upload": ("result.txt", b"hello", "text/plain"),
            },
        )

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["artifact_id"] == second.json()["artifact_id"]


async def test_output_upload_idempotency_rejects_different_content(settings: Settings) -> None:
    await _clear_python_job_tables(settings)
    app = _create_app_with_env({"SANDBOX_IMAGE_REFERENCE": DOCKER_TEST_IMAGE})

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(
            client,
            settings,
            display_name="python-worker",
            capabilities=["docker", "python_script_v1"],
            allowed_job_types=["python_script"],
        )
        await _create_and_enqueue_python_script_job(client, settings, b"print('hello')")
        claim = await client.post(
            "/api/v1/workers/me/jobs/claim",
            headers={"Authorization": f"Bearer {credential}"},
        )
        assert claim.status_code == 200
        claim_payload = claim.json()
        headers = {
            "Authorization": f"Bearer {credential}",
            "X-Lease-Token": claim_payload["lease_token"],
            "Idempotency-Key": "same-output-key",
        }
        first = await client.post(
            f"/api/v1/job-attempts/{claim_payload['attempt_id']}/artifacts/output",
            headers=headers,
            files={
                "logical_path": (None, "result.txt"),
                "upload": ("result.txt", b"hello", "text/plain"),
            },
        )
        second = await client.post(
            f"/api/v1/job-attempts/{claim_payload['attempt_id']}/artifacts/output",
            headers=headers,
            files={
                "logical_path": (None, "result.txt"),
                "upload": ("result.txt", b"different", "text/plain"),
            },
        )

    assert first.status_code == 201
    assert second.status_code == 409


async def test_python_script_job_end_to_end_success(tmp_path: Path, settings: Settings) -> None:
    _require_docker_and_test_image()
    await _clear_python_job_tables(settings)
    app = _create_app_with_env({"SANDBOX_IMAGE_REFERENCE": DOCKER_TEST_IMAGE})

    script = (
        b"from pathlib import Path\n"
        b"Path('/job/output/result.txt').write_text('hello from sandbox', encoding='utf-8')\n"
        b"print('success')\n"
    )

    async with _client(app) as admin_client:
        worker_id, credential = await _enroll_approve_online_worker(
            admin_client,
            settings,
            display_name="python-worker",
            capabilities=["docker", "python_script_v1"],
            allowed_job_types=["python_script"],
        )
        job_id = await _create_and_enqueue_python_script_job(admin_client, settings, script)

    runtime_settings = settings.model_copy(
        update={
            "worker_id": str(worker_id),
            "worker_bearer_token": credential,
            "worker_claim_min_interval_seconds": 0,
            "worker_claim_max_interval_seconds": 0,
            "sandbox_image_reference": DOCKER_TEST_IMAGE,
            "sandbox_allow_mutable_image_test_override": True,
            "sandbox_workspace_root": str(tmp_path / "worker-sandboxes"),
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
        processed = await asyncio.wait_for(runtime.run_once(), timeout=30)

    assert processed is True
    job = await _get_job(settings, job_id)
    attempt = await _get_latest_attempt_for_job(settings, job_id)
    artifacts = await _get_job_artifacts(settings, job_id)
    assert job is not None
    assert attempt is not None
    assert job.state is JobState.COMPLETED
    assert attempt.state is JobAttemptState.COMPLETED
    assert job.result is not None
    assert job.result["termination_reason"] == "completed"
    assert job.result["exit_code"] == 0
    assert "success" in job.result["stdout_preview"]
    assert len(job.result["artifact_ids"]) == 1
    assert [
        artifact.logical_path for artifact in artifacts if artifact.role is ArtifactRole.OUTPUT
    ] == ["result.txt"]


async def test_python_script_job_non_zero_exit_is_terminal_failure(
    tmp_path: Path,
    settings: Settings,
) -> None:
    _require_docker_and_test_image()
    await _clear_python_job_tables(settings)
    app = _create_app_with_env({"SANDBOX_IMAGE_REFERENCE": DOCKER_TEST_IMAGE})

    script = b"import sys\nprint('boom')\nsys.exit(7)\n"

    async with _client(app) as admin_client:
        worker_id, credential = await _enroll_approve_online_worker(
            admin_client,
            settings,
            display_name="python-worker",
            capabilities=["docker", "python_script_v1"],
            allowed_job_types=["python_script"],
        )
        job_id = await _create_and_enqueue_python_script_job(admin_client, settings, script)

    runtime_settings = settings.model_copy(
        update={
            "worker_id": str(worker_id),
            "worker_bearer_token": credential,
            "worker_claim_min_interval_seconds": 0,
            "worker_claim_max_interval_seconds": 0,
            "sandbox_image_reference": DOCKER_TEST_IMAGE,
            "sandbox_allow_mutable_image_test_override": True,
            "sandbox_workspace_root": str(tmp_path / "worker-sandboxes"),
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
        processed = await asyncio.wait_for(runtime.run_once(), timeout=30)

    assert processed is True
    job = await _get_job(settings, job_id)
    attempt = await _get_latest_attempt_for_job(settings, job_id)
    assert job is not None
    assert attempt is not None
    assert job.state is JobState.FAILED
    assert attempt.state is JobAttemptState.FAILED
    assert attempt.error_code == "PYTHON_SCRIPT_NON_ZERO_EXIT"
    assert job.result is not None
    assert job.result["termination_reason"] == "non_zero_exit"
    assert job.result["exit_code"] == 7


async def test_python_script_job_timeout_is_terminal_failure(
    tmp_path: Path,
    settings: Settings,
) -> None:
    _require_docker_and_test_image()
    await _clear_python_job_tables(settings)
    app = _create_app_with_env({"SANDBOX_IMAGE_REFERENCE": DOCKER_TEST_IMAGE})

    script = b"import time\nwhile True:\n    time.sleep(1)\n"

    async with _client(app) as admin_client:
        worker_id, credential = await _enroll_approve_online_worker(
            admin_client,
            settings,
            display_name="python-worker",
            capabilities=["docker", "python_script_v1"],
            allowed_job_types=["python_script"],
        )
        job_id = await _create_and_enqueue_python_script_job(admin_client, settings, script)

    runtime_settings = settings.model_copy(
        update={
            "worker_id": str(worker_id),
            "worker_bearer_token": credential,
            "worker_claim_min_interval_seconds": 0,
            "worker_claim_max_interval_seconds": 0,
            "sandbox_image_reference": DOCKER_TEST_IMAGE,
            "sandbox_allow_mutable_image_test_override": True,
            "sandbox_workspace_root": str(tmp_path / "worker-sandboxes"),
            "sandbox_timeout_seconds": 1,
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
        processed = await asyncio.wait_for(runtime.run_once(), timeout=30)

    assert processed is True
    job = await _get_job(settings, job_id)
    attempt = await _get_latest_attempt_for_job(settings, job_id)
    assert job is not None
    assert attempt is not None
    assert job.state is JobState.FAILED
    assert attempt.state is JobAttemptState.FAILED
    assert attempt.error_code == "PYTHON_SCRIPT_TIMEOUT"
    assert job.result is not None
    assert job.result["termination_reason"] == "timeout"


def _require_docker_and_test_image() -> None:
    with contextlib.suppress(FileNotFoundError):
        completed = subprocess.run(
            ["docker", "info"],
            check=False,
            capture_output=True,
            text=True,
        )
        if completed.returncode == 0:
            image_check = subprocess.run(
                ["docker", "image", "inspect", DOCKER_TEST_IMAGE],
                check=False,
                capture_output=True,
                text=True,
            )
            if image_check.returncode == 0:
                return
            pull = subprocess.run(
                ["docker", "pull", DOCKER_TEST_IMAGE],
                check=False,
                capture_output=True,
                text=True,
            )
            if pull.returncode == 0:
                return
    pytest.skip("docker is genuinely unavailable for python_script end-to-end tests")


@contextmanager
def _override_env(values: dict[str, str]) -> Iterator[None]:
    previous = {key: os.environ.get(key) for key in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _create_app_with_env(values: dict[str, str]) -> FastAPI:
    with _override_env(values):
        return create_app()


@asynccontextmanager
async def _client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        yield client


async def _create_python_script_draft_job(client: AsyncClient, settings: Settings) -> uuid.UUID:
    response = await client.post(
        "/api/v1/jobs",
        headers={"X-Admin-Token": settings.admin_api_token},
        json={"job_type": "python_script", "priority": 0, "max_attempts": 2},
    )
    assert response.status_code == 201
    return uuid.UUID(response.json()["job_id"])


async def _create_and_enqueue_python_script_job(
    client: AsyncClient,
    settings: Settings,
    script_bytes: bytes,
) -> uuid.UUID:
    job_id = await _create_python_script_draft_job(client, settings)
    upload = await client.post(
        f"/api/v1/jobs/{job_id}/artifacts/input",
        headers={"X-Admin-Token": settings.admin_api_token},
        files={
            "logical_path": (None, "script.py"),
            "upload": ("script.py", script_bytes, "text/x-python"),
        },
    )
    assert upload.status_code == 201
    artifact_id = upload.json()["artifact_id"]
    enqueue = await client.post(
        f"/api/v1/jobs/{job_id}/enqueue",
        headers={"X-Admin-Token": settings.admin_api_token},
        json={
            "schema_version": 1,
            "script_artifact_id": artifact_id,
            "arguments": [],
        },
    )
    assert enqueue.status_code == 200
    return job_id


async def _enroll_approve_online_worker(
    client: AsyncClient,
    settings: Settings,
    *,
    display_name: str,
    capabilities: list[str],
    allowed_job_types: list[str],
) -> tuple[uuid.UUID, str]:
    enroll = await client.post(
        "/api/v1/workers/enroll",
        json={
            "display_name": display_name,
            "capabilities": capabilities,
            "allowed_job_types": allowed_job_types,
            "max_concurrent_jobs": 1,
        },
    )
    assert enroll.status_code == 201
    worker_id = uuid.UUID(enroll.json()["worker_id"])
    approve = await client.post(
        f"/api/v1/workers/{worker_id}/approve",
        headers={"X-Admin-Token": settings.admin_api_token},
        json={
            "trust_level": "standard",
            "allowed_job_types": allowed_job_types,
            "max_concurrent_jobs": 1,
        },
    )
    assert approve.status_code == 200
    credential = approve.json()["credential_token"]
    heartbeat = await client.post(
        f"/api/v1/workers/{worker_id}/heartbeat",
        headers={"Authorization": f"Bearer {credential}"},
        json={"payload": {"status": "idle"}},
    )
    assert heartbeat.status_code == 200
    return worker_id, credential


async def _clear_python_job_tables(settings: Settings) -> None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        await session.execute(delete(JobArtifact))
        await session.execute(delete(JobAttempt))
        await session.execute(delete(Job))
        await session.execute(delete(WorkerHeartbeat))
        await session.execute(delete(WorkerCredential))
        await session.execute(delete(Worker))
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


async def _get_job_artifacts(settings: Settings, job_id: uuid.UUID) -> list[JobArtifact]:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        result = await session.execute(
            select(JobArtifact)
            .where(JobArtifact.job_id == job_id)
            .order_by(JobArtifact.created_at.asc())
        )
        artifacts = list(result.scalars().all())
    await db_factory.engine.dispose()
    return artifacts
