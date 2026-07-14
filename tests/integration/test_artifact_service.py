from __future__ import annotations

import hashlib
import os
import shutil
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from personal_ai_os.api.app import create_app
from personal_ai_os.domain.jobs.types import ArtifactRole
from personal_ai_os.persistence.db import DatabaseSessionFactory
from personal_ai_os.persistence.models.audit import AuditEvent
from personal_ai_os.persistence.models.jobs import Job, JobArtifact, JobAttempt
from personal_ai_os.persistence.models.workers import Worker, WorkerCredential, WorkerHeartbeat
from personal_ai_os.settings import Settings
from personal_ai_os.worker.artifacts import ExpectedOutput, collect_output_artifacts
from personal_ai_os.worker.errors import JobExecutionError


async def test_admin_input_artifact_upload_list_and_download(
    tmp_path: Path,
    settings: Settings,
) -> None:
    artifact_root = tmp_path / "artifacts"
    await _clear_artifact_state(settings, artifact_root)
    app = _create_app_with_env({"ARTIFACT_STORAGE_ROOT": str(artifact_root)})

    async with _client(app) as client:
        job_id = await _create_job(client, settings)
        unauthorized = await client.post(
            f"/api/v1/jobs/{job_id}/artifacts/input",
            files={
                "logical_path": (None, "script.py"),
                "upload": ("script.py", b"print('hi')", "text/x-python"),
            },
        )
        assert unauthorized.status_code == 401

        upload = await client.post(
            f"/api/v1/jobs/{job_id}/artifacts/input",
            headers={"X-Admin-Token": settings.admin_api_token},
            files={
                "logical_path": (None, "script.py"),
                "upload": ("script.py", b"print('hi')", "text/x-python"),
            },
        )
        assert upload.status_code == 201
        payload = upload.json()
        assert "storage_key" not in payload
        assert "uri" not in payload
        assert payload["logical_path"] == "script.py"
        assert payload["role"] == "input"
        assert payload["size_bytes"] == len(b"print('hi')")
        assert payload["sha256"] == hashlib.sha256(b"print('hi')").hexdigest()

        artifact_id = uuid.UUID(payload["artifact_id"])
        list_response = await client.get(
            f"/api/v1/jobs/{job_id}/artifacts",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        assert list_response.status_code == 200
        assert [item["artifact_id"] for item in list_response.json()] == [str(artifact_id)]

        download = await client.get(
            f"/api/v1/artifacts/{artifact_id}/download",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        assert download.status_code == 200
        assert download.content == b"print('hi')"

    artifact = await _get_artifact(settings, artifact_id)
    audit_events = await _get_audit_events(settings)
    assert artifact is not None
    assert artifact.role is ArtifactRole.INPUT
    assert artifact.logical_path == "script.py"
    assert artifact.content_type == "text/x-python"
    assert artifact.size_bytes == len(b"print('hi')")
    assert artifact.sha256 == hashlib.sha256(b"print('hi')").hexdigest()
    assert any(event.event_type == "artifact.input_stored" for event in audit_events)
    assert any(event.event_type == "artifact.downloaded" for event in audit_events)


async def test_input_artifact_is_immutable_by_logical_path(
    tmp_path: Path,
    settings: Settings,
) -> None:
    artifact_root = tmp_path / "artifacts"
    await _clear_artifact_state(settings, artifact_root)
    app = _create_app_with_env({"ARTIFACT_STORAGE_ROOT": str(artifact_root)})

    async with _client(app) as client:
        job_id = await _create_job(client, settings)
        first = await client.post(
            f"/api/v1/jobs/{job_id}/artifacts/input",
            headers={"X-Admin-Token": settings.admin_api_token},
            files={
                "logical_path": (None, "script.py"),
                "upload": ("script.py", b"print('first')", "text/x-python"),
            },
        )
        second = await client.post(
            f"/api/v1/jobs/{job_id}/artifacts/input",
            headers={"X-Admin-Token": settings.admin_api_token},
            files={
                "logical_path": (None, "script.py"),
                "upload": ("script.py", b"print('second')", "text/x-python"),
            },
        )

    assert first.status_code == 201
    assert second.status_code == 409


async def test_path_traversal_and_absolute_paths_are_rejected(
    tmp_path: Path,
    settings: Settings,
) -> None:
    artifact_root = tmp_path / "artifacts"
    await _clear_artifact_state(settings, artifact_root)
    app = _create_app_with_env({"ARTIFACT_STORAGE_ROOT": str(artifact_root)})

    async with _client(app) as client:
        job_id = await _create_job(client, settings)
        traversal = await client.post(
            f"/api/v1/jobs/{job_id}/artifacts/input",
            headers={"X-Admin-Token": settings.admin_api_token},
            files={
                "logical_path": (None, "../secret.py"),
                "upload": ("secret.py", b"x=1", "text/x-python"),
            },
        )
        absolute = await client.post(
            f"/api/v1/jobs/{job_id}/artifacts/input",
            headers={"X-Admin-Token": settings.admin_api_token},
            files={
                "logical_path": (None, "/tmp/secret.py"),
                "upload": ("secret.py", b"x=1", "text/x-python"),
            },
        )

    assert traversal.status_code == 400
    assert absolute.status_code == 400
    assert await _list_artifacts(settings) == []


async def test_partial_upload_cleanup_occurs_on_input_size_limit(
    tmp_path: Path,
    settings: Settings,
) -> None:
    artifact_root = tmp_path / "artifacts"
    await _clear_artifact_state(settings, artifact_root)
    app = _create_app_with_env(
        {
            "ARTIFACT_STORAGE_ROOT": str(artifact_root),
            "ARTIFACT_MAX_INPUT_SIZE_BYTES": "8",
        }
    )

    async with _client(app) as client:
        job_id = await _create_job(client, settings)
        response = await client.post(
            f"/api/v1/jobs/{job_id}/artifacts/input",
            headers={"X-Admin-Token": settings.admin_api_token},
            files={
                "logical_path": (None, "large.bin"),
                "upload": ("large.bin", b"0123456789", "application/octet-stream"),
            },
        )

    assert response.status_code == 413
    assert await _list_artifacts(settings) == []
    assert not any(path.is_file() for path in artifact_root.rglob("*"))


async def test_worker_output_upload_requires_attempt_ownership_and_valid_auth(
    tmp_path: Path,
    settings: Settings,
) -> None:
    artifact_root = tmp_path / "artifacts"
    await _clear_artifact_state(settings, artifact_root)
    app = _create_app_with_env({"ARTIFACT_STORAGE_ROOT": str(artifact_root)})

    async with _client(app) as client:
        worker_a_id, credential_a = await _enroll_approve_online_worker(
            client, settings, "worker-a"
        )
        _, credential_b = await _enroll_approve_online_worker(client, settings, "worker-b")
        job_id = await _create_job(client, settings)
        claim = await _claim_job(client, credential_a)

        missing_auth = await client.post(
            f"/api/v1/job-attempts/{claim['attempt_id']}/artifacts/output",
            headers={"X-Lease-Token": claim["lease_token"]},
            files={
                "logical_path": (None, "result.json"),
                "upload": ("result.json", b"{}", "application/json"),
            },
        )
        wrong_worker = await client.post(
            f"/api/v1/job-attempts/{claim['attempt_id']}/artifacts/output",
            headers={
                "Authorization": f"Bearer {credential_b}",
                "X-Lease-Token": claim["lease_token"],
            },
            files={
                "logical_path": (None, "result.json"),
                "upload": ("result.json", b"{}", "application/json"),
            },
        )

    assert missing_auth.status_code == 401
    assert wrong_worker.status_code == 403
    assert await _list_artifacts(settings) == []
    assert await _get_job(settings, job_id) is not None
    assert await _get_worker(settings, worker_a_id) is not None


async def test_worker_output_upload_rejects_expired_lease(
    tmp_path: Path,
    settings: Settings,
) -> None:
    artifact_root = tmp_path / "artifacts"
    await _clear_artifact_state(settings, artifact_root)
    app = _create_app_with_env({"ARTIFACT_STORAGE_ROOT": str(artifact_root)})

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "worker-a")
        await _create_job(client, settings)
        claim = await _claim_job(client, credential)
        await _expire_attempt(settings, uuid.UUID(claim["attempt_id"]))
        response = await client.post(
            f"/api/v1/job-attempts/{claim['attempt_id']}/artifacts/output",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": claim["lease_token"],
            },
            files={
                "logical_path": (None, "result.json"),
                "upload": ("result.json", b"{}", "application/json"),
            },
        )

    assert response.status_code == 409
    assert await _list_artifacts(settings) == []


async def test_worker_can_list_and_download_only_input_artifacts_for_claimed_job(
    tmp_path: Path,
    settings: Settings,
) -> None:
    artifact_root = tmp_path / "artifacts"
    await _clear_artifact_state(settings, artifact_root)
    app = _create_app_with_env({"ARTIFACT_STORAGE_ROOT": str(artifact_root)})

    async with _client(app) as client:
        _, credential_a = await _enroll_approve_online_worker(client, settings, "worker-a")
        _, credential_b = await _enroll_approve_online_worker(client, settings, "worker-b")
        job_id = await _create_job(client, settings)
        upload = await client.post(
            f"/api/v1/jobs/{job_id}/artifacts/input",
            headers={"X-Admin-Token": settings.admin_api_token},
            files={
                "logical_path": (None, "script.py"),
                "upload": ("script.py", b"print('job')", "text/x-python"),
            },
        )
        artifact_id = upload.json()["artifact_id"]
        claim = await _claim_job(client, credential_a)

        listed = await client.get(
            f"/api/v1/job-attempts/{claim['attempt_id']}/artifacts/input",
            headers={
                "Authorization": f"Bearer {credential_a}",
                "X-Lease-Token": claim["lease_token"],
            },
        )
        downloaded = await client.get(
            f"/api/v1/job-attempts/{claim['attempt_id']}/artifacts/{artifact_id}/download",
            headers={
                "Authorization": f"Bearer {credential_a}",
                "X-Lease-Token": claim["lease_token"],
            },
        )
        denied = await client.get(
            f"/api/v1/job-attempts/{claim['attempt_id']}/artifacts/{artifact_id}/download",
            headers={
                "Authorization": f"Bearer {credential_b}",
                "X-Lease-Token": claim["lease_token"],
            },
        )

    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert downloaded.status_code == 200
    assert downloaded.content == b"print('job')"
    assert denied.status_code == 403


async def test_output_upload_hashing_and_no_storage_path_leak(
    tmp_path: Path,
    settings: Settings,
) -> None:
    artifact_root = tmp_path / "artifacts"
    await _clear_artifact_state(settings, artifact_root)
    app = _create_app_with_env({"ARTIFACT_STORAGE_ROOT": str(artifact_root)})
    body = b'{"ok": true}'

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "worker-a")
        await _create_job(client, settings)
        claim = await _claim_job(client, credential)
        response = await client.post(
            f"/api/v1/job-attempts/{claim['attempt_id']}/artifacts/output",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": claim["lease_token"],
            },
            files={
                "logical_path": (None, "result.json"),
                "upload": ("result.json", body, "application/json"),
            },
        )

    assert response.status_code == 201
    payload = response.json()
    assert "storage_key" not in payload
    assert "uri" not in payload
    assert payload["size_bytes"] == len(body)
    assert payload["sha256"] == hashlib.sha256(body).hexdigest()

    artifact = await _get_artifact(settings, uuid.UUID(payload["artifact_id"]))
    assert artifact is not None
    assert artifact.sha256 == hashlib.sha256(body).hexdigest()
    assert artifact.size_bytes == len(body)
    assert artifact.role is ArtifactRole.OUTPUT


async def test_output_artifact_count_limit_is_enforced(
    tmp_path: Path,
    settings: Settings,
) -> None:
    artifact_root = tmp_path / "artifacts"
    await _clear_artifact_state(settings, artifact_root)
    app = _create_app_with_env(
        {
            "ARTIFACT_STORAGE_ROOT": str(artifact_root),
            "ARTIFACT_MAX_OUTPUT_ARTIFACT_COUNT": "1",
        }
    )

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "worker-a")
        await _create_job(client, settings)
        claim = await _claim_job(client, credential)
        first = await client.post(
            f"/api/v1/job-attempts/{claim['attempt_id']}/artifacts/output",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": claim["lease_token"],
            },
            files={
                "logical_path": (None, "a.txt"),
                "upload": ("a.txt", b"a", "text/plain"),
            },
        )
        second = await client.post(
            f"/api/v1/job-attempts/{claim['attempt_id']}/artifacts/output",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": claim["lease_token"],
            },
            files={
                "logical_path": (None, "b.txt"),
                "upload": ("b.txt", b"b", "text/plain"),
            },
        )

    assert first.status_code == 201
    assert second.status_code == 413


async def test_output_artifact_total_and_single_file_limits_are_enforced(
    tmp_path: Path,
    settings: Settings,
) -> None:
    artifact_root = tmp_path / "artifacts"
    await _clear_artifact_state(settings, artifact_root)
    app = _create_app_with_env(
        {
            "ARTIFACT_STORAGE_ROOT": str(artifact_root),
            "ARTIFACT_MAX_OUTPUT_FILE_SIZE_BYTES": "4",
            "ARTIFACT_MAX_OUTPUT_TOTAL_SIZE_BYTES": "6",
        }
    )

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "worker-a")
        await _create_job(client, settings)
        claim = await _claim_job(client, credential)
        too_large = await client.post(
            f"/api/v1/job-attempts/{claim['attempt_id']}/artifacts/output",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": claim["lease_token"],
            },
            files={
                "logical_path": (None, "big.txt"),
                "upload": ("big.txt", b"12345", "text/plain"),
            },
        )
        first = await client.post(
            f"/api/v1/job-attempts/{claim['attempt_id']}/artifacts/output",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": claim["lease_token"],
            },
            files={
                "logical_path": (None, "one.txt"),
                "upload": ("one.txt", b"1234", "text/plain"),
            },
        )
        total_limit = await client.post(
            f"/api/v1/job-attempts/{claim['attempt_id']}/artifacts/output",
            headers={
                "Authorization": f"Bearer {credential}",
                "X-Lease-Token": claim["lease_token"],
            },
            files={
                "logical_path": (None, "two.txt"),
                "upload": ("two.txt", b"123", "text/plain"),
            },
        )

    assert too_large.status_code == 413
    assert first.status_code == 201
    assert total_limit.status_code == 413


async def test_symlink_output_artifacts_are_rejected_before_upload(
    tmp_path: Path,
    settings: Settings,
) -> None:
    artifact_root = tmp_path / "artifacts"
    await _clear_artifact_state(settings, artifact_root)
    app = _create_app_with_env({"ARTIFACT_STORAGE_ROOT": str(artifact_root)})
    output_root = tmp_path / "output"
    output_root.mkdir(parents=True, exist_ok=True)
    real_file = tmp_path / "real.txt"
    real_file.write_text("data", encoding="utf-8")
    (output_root / "result.txt").symlink_to(real_file)

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "worker-a")
        await _create_job(client, settings)
        await _claim_job(client, credential)

    try:
        collect_output_artifacts(
            output_root=output_root,
            expected_outputs=[ExpectedOutput(path="result.txt", required=True)],
        )
    except JobExecutionError as exc:
        assert exc.error_code == "SYMLINK_OUTPUT_ARTIFACT"
    else:
        raise AssertionError("expected symlink output artifact rejection")

    assert await _list_artifacts(settings) == []


async def test_output_collector_rejects_escape_paths(
    tmp_path: Path,
    settings: Settings,
) -> None:
    artifact_root = tmp_path / "artifacts"
    await _clear_artifact_state(settings, artifact_root)
    app = _create_app_with_env({"ARTIFACT_STORAGE_ROOT": str(artifact_root)})
    output_root = tmp_path / "output"
    output_root.mkdir(parents=True, exist_ok=True)

    async with _client(app) as client:
        _, credential = await _enroll_approve_online_worker(client, settings, "worker-a")
        await _create_job(client, settings)
        await _claim_job(client, credential)

    try:
        collect_output_artifacts(
            output_root=output_root,
            expected_outputs=[ExpectedOutput(path="../escape.txt", required=False)],
        )
    except JobExecutionError as exc:
        assert exc.error_code == "INVALID_OUTPUT_ARTIFACT_PATH"
    else:
        raise AssertionError("expected output path traversal rejection")

    assert await _list_artifacts(settings) == []


@asynccontextmanager
async def _client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        yield client


def _create_app_with_env(overrides: dict[str, str]) -> FastAPI:
    with _environment_overrides(overrides):
        return create_app()


@contextmanager
def _environment_overrides(overrides: dict[str, str]) -> Iterator[None]:
    original_values = {key: os.environ.get(key) for key in overrides}
    for key, value in overrides.items():
        os.environ[key] = value
    try:
        yield
    finally:
        for key, value in original_values.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


async def _clear_artifact_state(settings: Settings, artifact_root: Path) -> None:
    if artifact_root.exists():
        shutil.rmtree(artifact_root)
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        for model in (
            AuditEvent,
            JobArtifact,
            JobAttempt,
            Job,
            WorkerHeartbeat,
            WorkerCredential,
            Worker,
        ):
            await session.execute(delete(model))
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
            "max_attempts": 2,
        },
    )
    assert response.status_code == 201
    return uuid.UUID(response.json()["job_id"])


async def _claim_job(client: AsyncClient, credential: str) -> dict[str, object]:
    response = await client.post(
        "/api/v1/workers/me/jobs/claim",
        headers={"Authorization": f"Bearer {credential}"},
    )
    assert response.status_code == 200
    return response.json()


async def _expire_attempt(settings: Settings, attempt_id: uuid.UUID) -> None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        attempt = await session.get(JobAttempt, attempt_id)
        assert attempt is not None
        attempt.lease_expires_at = datetime.now(UTC) - timedelta(seconds=5)
        await session.commit()
    await db_factory.engine.dispose()


async def _list_artifacts(settings: Settings) -> list[JobArtifact]:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        result = await session.execute(select(JobArtifact).order_by(JobArtifact.created_at.asc()))
        artifacts = list(result.scalars().all())
    await db_factory.engine.dispose()
    return artifacts


async def _get_artifact(settings: Settings, artifact_id: uuid.UUID) -> JobArtifact | None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        artifact = await session.get(JobArtifact, artifact_id)
    await db_factory.engine.dispose()
    return artifact


async def _get_audit_events(settings: Settings) -> list[AuditEvent]:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        result = await session.execute(select(AuditEvent).order_by(AuditEvent.created_at.asc()))
        events = list(result.scalars().all())
    await db_factory.engine.dispose()
    return events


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
