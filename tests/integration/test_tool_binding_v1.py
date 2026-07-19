import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from personal_ai_os.api.app import create_app
from personal_ai_os.domain.jobs.types import JobState
from personal_ai_os.domain.tools.types import ToolBindingType
from personal_ai_os.persistence.db import DatabaseSessionFactory
from personal_ai_os.persistence.models.audit import AuditEvent
from personal_ai_os.persistence.models.jobs import Job, JobArtifact, JobAttempt
from personal_ai_os.persistence.models.tools import (
    ToolActiveVersion,
    ToolDefinition,
    ToolExecutionBinding,
    ToolVersion,
)
from personal_ai_os.persistence.models.workers import Worker, WorkerCredential, WorkerHeartbeat
from personal_ai_os.settings import Settings


@pytest_asyncio.fixture(autouse=True)
async def restore_native_tool_state(settings: Settings) -> AsyncIterator[None]:
    snapshot = await _snapshot_tool_registry_state(settings, tool_ids=("echo", "python_script"))
    try:
        yield
    finally:
        await _restore_tool_registry_state(settings, snapshot)


async def test_echo_job_create_requires_enabled_tool(settings: Settings) -> None:
    await _clear_job_tables(settings)
    await _set_tool_enabled(settings, tool_id="echo", enabled=False)
    app = create_app()

    async with _client(app) as client:
        response = await client.post(
            "/api/v1/jobs",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={"job_type": "echo", "payload": {"message": "hello"}},
        )

    assert response.status_code == 409
    assert response.json()["detail"] == {
        "code": "TOOL_DISABLED",
        "message": "echo tool is disabled",
    }
    assert await _count_jobs(settings) == 0


async def test_echo_job_create_rejects_mismatched_binding(settings: Settings) -> None:
    await _clear_job_tables(settings)
    original = await _get_binding_snapshot(settings, tool_id="echo")
    assert original is not None
    await _update_binding(
        settings,
        tool_id="echo",
        binding_type=ToolBindingType.PYTHON_SCRIPT_DRAFT_ARTIFACT_ENQUEUE,
        job_type="echo",
        execution_profile="python-safe-offline-v1",
    )
    app = create_app()

    try:
        async with _client(app) as client:
            response = await client.post(
                "/api/v1/jobs",
                headers={"X-Admin-Token": settings.admin_api_token},
                json={"job_type": "echo", "payload": {"message": "hello"}},
            )
    finally:
        await _restore_binding(settings, original)

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "TOOL_BINDING_MISMATCH"
    assert await _count_jobs(settings) == 0


async def test_echo_jobs_already_queued_are_unchanged_after_disable(settings: Settings) -> None:
    await _clear_job_tables(settings)
    await _set_tool_enabled(settings, tool_id="echo", enabled=True)
    app = create_app()

    async with _client(app) as client:
        create = await client.post(
            "/api/v1/jobs",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={"job_type": "echo", "payload": {"message": "hello"}},
        )
        disable = await client.post(
            "/api/v1/operator/tools/echo/disable",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        worker_id, credential = await _enroll_approve_online_worker(
            client,
            settings,
            display_name="echo-worker",
            capabilities=["python"],
            allowed_job_types=["echo"],
        )
        claim = await client.post(
            "/api/v1/workers/me/jobs/claim",
            headers={"Authorization": f"Bearer {credential}"},
        )

    assert create.status_code == 201
    assert disable.status_code == 200
    assert claim.status_code == 200
    assert claim.json()["job_type"] == "echo"
    assert worker_id


async def test_python_script_draft_create_requires_enabled_tool(settings: Settings) -> None:
    await _clear_job_tables(settings)
    await _set_tool_enabled(settings, tool_id="python_script", enabled=False)
    app = create_app()

    async with _client(app) as client:
        response = await client.post(
            "/api/v1/jobs",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={"job_type": "python_script", "priority": 0, "max_attempts": 2},
        )

    assert response.status_code == 409
    assert response.json()["detail"] == {
        "code": "TOOL_DISABLED",
        "message": "python_script tool is disabled",
    }
    assert await _count_jobs(settings) == 0


async def test_python_script_enqueue_rechecks_tool_enabled(settings: Settings) -> None:
    await _clear_job_tables(settings)
    await _set_tool_enabled(settings, tool_id="python_script", enabled=True)
    app = create_app()

    async with _client(app) as client:
        create = await client.post(
            "/api/v1/jobs",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={"job_type": "python_script", "priority": 0, "max_attempts": 2},
        )
        job_id = uuid.UUID(create.json()["job_id"])
        upload = await client.post(
            f"/api/v1/jobs/{job_id}/artifacts/input",
            headers={"X-Admin-Token": settings.admin_api_token},
            files={
                "logical_path": (None, "script.py"),
                "upload": ("script.py", b"print('hi')", "text/x-python"),
            },
        )
        disable = await client.post(
            "/api/v1/operator/tools/python_script/disable",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        enqueue = await client.post(
            f"/api/v1/jobs/{job_id}/enqueue",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={
                "schema_version": 1,
                "script_artifact_id": upload.json()["artifact_id"],
                "arguments": [],
            },
        )

    assert create.status_code == 201
    assert upload.status_code == 201
    assert disable.status_code == 200
    assert enqueue.status_code == 409
    assert enqueue.json()["detail"]["code"] == "TOOL_DISABLED"
    job = await _get_job(settings, job_id)
    assert job is not None
    assert job.state is JobState.CREATED
    assert job.payload == {}


async def test_python_script_enqueue_rejects_mismatched_binding(settings: Settings) -> None:
    await _clear_job_tables(settings)
    await _set_tool_enabled(settings, tool_id="python_script", enabled=True)
    original = await _get_binding_snapshot(settings, tool_id="python_script")
    assert original is not None
    app = create_app()

    async with _client(app) as client:
        create = await client.post(
            "/api/v1/jobs",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={"job_type": "python_script", "priority": 0, "max_attempts": 2},
        )
        job_id = uuid.UUID(create.json()["job_id"])
        upload = await client.post(
            f"/api/v1/jobs/{job_id}/artifacts/input",
            headers={"X-Admin-Token": settings.admin_api_token},
            files={
                "logical_path": (None, "script.py"),
                "upload": ("script.py", b"print('hi')", "text/x-python"),
            },
        )

    await _update_binding(
        settings,
        tool_id="python_script",
        binding_type=ToolBindingType.ECHO_JOB,
        job_type="python_script",
        execution_profile=None,
    )
    app = create_app()

    try:
        async with _client(app) as client:
            enqueue = await client.post(
                f"/api/v1/jobs/{job_id}/enqueue",
                headers={"X-Admin-Token": settings.admin_api_token},
                json={
                    "schema_version": 1,
                    "script_artifact_id": upload.json()["artifact_id"],
                    "arguments": [],
                },
            )
    finally:
        await _restore_binding(settings, original)

    assert enqueue.status_code == 409
    assert enqueue.json()["detail"]["code"] == "TOOL_BINDING_MISMATCH"
    job = await _get_job(settings, job_id)
    assert job is not None
    assert job.state is JobState.CREATED


async def test_python_script_enqueue_rejects_missing_active_binding_state(
    settings: Settings,
) -> None:
    await _clear_job_tables(settings)
    await _set_tool_enabled(settings, tool_id="python_script", enabled=True)
    app = create_app()

    async with _client(app) as client:
        create = await client.post(
            "/api/v1/jobs",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={"job_type": "python_script", "priority": 0, "max_attempts": 2},
        )
        job_id = uuid.UUID(create.json()["job_id"])
        upload = await client.post(
            f"/api/v1/jobs/{job_id}/artifacts/input",
            headers={"X-Admin-Token": settings.admin_api_token},
            files={
                "logical_path": (None, "script.py"),
                "upload": ("script.py", b"print('hi')", "text/x-python"),
            },
        )

    snapshot = await _delete_active_pointer(settings, tool_id="python_script")
    app = create_app()
    try:
        async with _client(app) as client:
            enqueue = await client.post(
                f"/api/v1/jobs/{job_id}/enqueue",
                headers={"X-Admin-Token": settings.admin_api_token},
                json={
                    "schema_version": 1,
                    "script_artifact_id": upload.json()["artifact_id"],
                    "arguments": [],
                },
            )
    finally:
        await _restore_active_pointer(settings, snapshot)

    assert enqueue.status_code == 409
    assert enqueue.json()["detail"]["code"] == "TOOL_BINDING_UNAVAILABLE"
    job = await _get_job(settings, job_id)
    assert job is not None
    assert job.state is JobState.CREATED


async def test_python_script_queued_job_is_unaffected_after_disable(settings: Settings) -> None:
    await _clear_job_tables(settings)
    await _set_tool_enabled(settings, tool_id="python_script", enabled=True)
    app = create_app()

    async with _client(app) as client:
        create = await client.post(
            "/api/v1/jobs",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={"job_type": "python_script", "priority": 0, "max_attempts": 2},
        )
        job_id = uuid.UUID(create.json()["job_id"])
        upload = await client.post(
            f"/api/v1/jobs/{job_id}/artifacts/input",
            headers={"X-Admin-Token": settings.admin_api_token},
            files={
                "logical_path": (None, "script.py"),
                "upload": ("script.py", b"print('queued')", "text/x-python"),
            },
        )
        enqueue = await client.post(
            f"/api/v1/jobs/{job_id}/enqueue",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={
                "schema_version": 1,
                "script_artifact_id": upload.json()["artifact_id"],
                "arguments": [],
            },
        )
        disable = await client.post(
            "/api/v1/operator/tools/python_script/disable",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        _, credential = await _enroll_approve_online_worker(
            client,
            settings,
            display_name="python-worker",
            capabilities=["docker", "python_script_v1"],
            allowed_job_types=["python_script"],
        )
        claim = await client.post(
            "/api/v1/workers/me/jobs/claim",
            headers={"Authorization": f"Bearer {credential}"},
        )

    assert create.status_code == 201
    assert enqueue.status_code == 200
    assert disable.status_code == 200
    assert claim.status_code == 200
    assert claim.json()["job_type"] == "python_script"


async def test_python_script_enqueue_keeps_payload_contract(settings: Settings) -> None:
    await _clear_job_tables(settings)
    await _set_tool_enabled(settings, tool_id="python_script", enabled=True)
    app = create_app()

    async with _client(app) as client:
        create = await client.post(
            "/api/v1/jobs",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={"job_type": "python_script", "priority": 0, "max_attempts": 2},
        )
        job_id = uuid.UUID(create.json()["job_id"])
        upload = await client.post(
            f"/api/v1/jobs/{job_id}/artifacts/input",
            headers={"X-Admin-Token": settings.admin_api_token},
            files={
                "logical_path": (None, "script.py"),
                "upload": ("script.py", b"print('hello')", "text/x-python"),
            },
        )
        enqueue = await client.post(
            f"/api/v1/jobs/{job_id}/enqueue",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={
                "schema_version": 1,
                "script_artifact_id": upload.json()["artifact_id"],
                "arguments": ["--flag"],
            },
        )

    assert enqueue.status_code == 200
    payload = enqueue.json()["payload"]
    assert payload["schema_version"] == 1
    assert payload["script_artifact_id"] == upload.json()["artifact_id"]
    assert payload["arguments"] == ["--flag"]
    assert enqueue.json()["execution_profile"] == "python-safe-offline-v1"


@asynccontextmanager
async def _client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        yield client


async def _clear_job_tables(settings: Settings) -> None:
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


async def _set_tool_enabled(settings: Settings, *, tool_id: str, enabled: bool) -> None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        definition_id = await _get_tool_definition_id(session, tool_id)
        active = await session.get(ToolActiveVersion, definition_id)
        assert active is not None
        active.enabled = enabled
        session.add(
            AuditEvent(
                event_type="test.tool_state_set",
                actor_type="system",
                actor_id="test",
                resource_type="tool",
                resource_id=tool_id,
                payload={"enabled": enabled},
            )
        )
        await session.commit()
    await db_factory.engine.dispose()


async def _snapshot_tool_registry_state(
    settings: Settings,
    *,
    tool_ids: tuple[str, ...],
) -> dict[str, object]:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        definitions = (
            (
                await session.execute(
                    select(ToolDefinition)
                    .where(ToolDefinition.tool_id.in_(tool_ids))
                    .order_by(ToolDefinition.tool_id.asc())
                )
            )
            .scalars()
            .all()
        )
        definition_by_id = {definition.id: definition for definition in definitions}
        definition_ids = list(definition_by_id.keys())
        versions = (
            (
                await session.execute(
                    select(ToolVersion)
                    .where(ToolVersion.tool_definition_id.in_(definition_ids))
                    .order_by(ToolVersion.tool_definition_id.asc(), ToolVersion.version.asc())
                )
            )
            .scalars()
            .all()
        )
        version_ids = [version.id for version in versions]
        bindings = (
            (
                await session.execute(
                    select(ToolExecutionBinding)
                    .where(ToolExecutionBinding.tool_version_id.in_(version_ids))
                    .order_by(ToolExecutionBinding.tool_version_id.asc())
                )
            )
            .scalars()
            .all()
        )
        active_rows = (
            (
                await session.execute(
                    select(ToolActiveVersion)
                    .where(ToolActiveVersion.tool_definition_id.in_(definition_ids))
                    .order_by(ToolActiveVersion.tool_definition_id.asc())
                )
            )
            .scalars()
            .all()
        )

    await db_factory.engine.dispose()
    return {
        "definitions": {
            definition.tool_id: str(definition.id)
            for definition in definitions
            if definition.tool_id in tool_ids
        },
        "versions": [_row_to_snapshot(version) for version in versions],
        "bindings": [_row_to_snapshot(binding) for binding in bindings],
        "active_rows": [_row_to_snapshot(active_row) for active_row in active_rows],
    }


async def _restore_tool_registry_state(
    settings: Settings,
    snapshot: dict[str, object],
) -> None:
    definition_ids = [uuid.UUID(value) for value in dict(snapshot["definitions"]).values()]
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        await session.execute(
            delete(ToolActiveVersion).where(
                ToolActiveVersion.tool_definition_id.in_(definition_ids)
            )
        )
        await session.execute(
            delete(ToolVersion).where(ToolVersion.tool_definition_id.in_(definition_ids))
        )
        await session.flush()
        for version in list(snapshot["versions"]):
            session.add(ToolVersion(**version))
        await session.flush()
        for binding in list(snapshot["bindings"]):
            session.add(ToolExecutionBinding(**binding))
        await session.flush()
        for active_row in list(snapshot["active_rows"]):
            session.add(ToolActiveVersion(**active_row))
        await session.commit()
    await db_factory.engine.dispose()


def _row_to_snapshot(row: object) -> dict[str, object]:
    table = row.__table__
    return {column.name: getattr(row, column.name) for column in table.columns}


async def _count_jobs(settings: Settings) -> int:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        rows = await session.execute(select(Job.id))
        count = len(list(rows.scalars().all()))
    await db_factory.engine.dispose()
    return count


async def _get_job(settings: Settings, job_id: uuid.UUID) -> Job | None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        job = await session.get(Job, job_id)
    await db_factory.engine.dispose()
    return job


async def _get_binding_snapshot(
    settings: Settings,
    *,
    tool_id: str,
) -> dict[str, str | uuid.UUID | None] | None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        definition_id = await _get_tool_definition_id(session, tool_id)
        active = await session.get(ToolActiveVersion, definition_id)
        assert active is not None
        result = await session.execute(
            select(ToolExecutionBinding)
            .join(ToolVersion, ToolVersion.id == ToolExecutionBinding.tool_version_id)
            .where(ToolVersion.id == active.active_tool_version_id)
            .limit(1)
        )
        binding = result.scalar_one_or_none()
        if binding is None:
            return None
        snapshot = {
            "tool_version_id": binding.tool_version_id,
            "binding_type": binding.binding_type.value,
            "job_type": binding.job_type,
            "execution_profile": binding.execution_profile,
        }
    await db_factory.engine.dispose()
    return snapshot


async def _update_binding(
    settings: Settings,
    *,
    tool_id: str,
    binding_type: ToolBindingType,
    job_type: str,
    execution_profile: str | None,
) -> None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        definition_id = await _get_tool_definition_id(session, tool_id)
        active = await session.get(ToolActiveVersion, definition_id)
        assert active is not None
        result = await session.execute(
            select(ToolExecutionBinding)
            .join(ToolVersion, ToolVersion.id == ToolExecutionBinding.tool_version_id)
            .where(ToolVersion.id == active.active_tool_version_id)
            .limit(1)
        )
        binding = result.scalar_one()
        binding.binding_type = binding_type
        binding.job_type = job_type
        binding.execution_profile = execution_profile
        await session.commit()
    await db_factory.engine.dispose()


async def _restore_binding(
    settings: Settings,
    snapshot: dict[str, str | uuid.UUID | None],
) -> None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        binding = await session.scalar(
            select(ToolExecutionBinding)
            .where(ToolExecutionBinding.tool_version_id == snapshot["tool_version_id"])
            .limit(1)
        )
        assert binding is not None
        binding.binding_type = ToolBindingType(snapshot["binding_type"])
        binding.job_type = str(snapshot["job_type"])
        binding.execution_profile = (
            None if snapshot["execution_profile"] is None else str(snapshot["execution_profile"])
        )
        await session.commit()
    await db_factory.engine.dispose()


async def _delete_active_pointer(
    settings: Settings,
    *,
    tool_id: str,
) -> dict[str, str | uuid.UUID | bool]:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        definition_id = await _get_tool_definition_id(session, tool_id)
        active = await session.get(ToolActiveVersion, definition_id)
        assert active is not None
        snapshot = {
            "tool_definition_id": active.tool_definition_id,
            "active_tool_version_id": active.active_tool_version_id,
            "enabled": active.enabled,
        }
        await session.delete(active)
        await session.commit()
    await db_factory.engine.dispose()
    return snapshot


async def _restore_active_pointer(
    settings: Settings,
    snapshot: dict[str, str | uuid.UUID | bool],
) -> None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        session.add(
            ToolActiveVersion(
                tool_definition_id=snapshot["tool_definition_id"],
                active_tool_version_id=snapshot["active_tool_version_id"],
                enabled=bool(snapshot["enabled"]),
            )
        )
        await session.commit()
    await db_factory.engine.dispose()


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


async def _get_tool_definition_id(session, tool_id: str) -> uuid.UUID:
    result = await session.execute(
        select(ToolDefinition.id).where(ToolDefinition.tool_id == tool_id).limit(1)
    )
    definition_id = result.scalar_one_or_none()
    assert definition_id is not None
    return definition_id
