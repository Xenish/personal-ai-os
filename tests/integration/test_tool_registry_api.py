from __future__ import annotations

import uuid

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from personal_ai_os.api.app import create_app
from personal_ai_os.domain.tools.types import ToolDeprecationState
from personal_ai_os.persistence.db import DatabaseSessionFactory
from personal_ai_os.persistence.models.audit import AuditEvent
from personal_ai_os.persistence.models.tools import (
    ToolDefinition,
    ToolExecutionBinding,
    ToolVersion,
)
from personal_ai_os.settings import Settings


async def test_list_tools_requires_admin_token() -> None:
    app = create_app()

    async with _client(app) as client:
        response = await client.get("/api/v1/operator/tools")

    assert response.status_code == 401


async def test_list_tools_returns_seeded_native_tools(settings: Settings) -> None:
    app = create_app()

    async with _client(app) as client:
        response = await client.get(
            "/api/v1/operator/tools",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["next_cursor"] is None
    tool_ids = [
        item["tool_id"] for item in sorted(payload["items"], key=lambda item: item["tool_id"])
    ]
    assert tool_ids == [
        "echo",
        "python_script",
    ]
    python_tool = next(item for item in payload["items"] if item["tool_id"] == "python_script")
    assert python_tool["binding"]["job_type"] == "python_script"
    assert python_tool["binding"]["execution_profile"] == "python-safe-offline-v1"
    assert python_tool["required_worker_capabilities"] == ["docker", "python_script_v1"]
    serialized = str(payload)
    assert "handler" not in serialized.lower()
    assert "class_path" not in serialized.lower()


async def test_tool_detail_returns_safe_manifest_data(settings: Settings) -> None:
    app = create_app()

    async with _client(app) as client:
        response = await client.get(
            "/api/v1/operator/tools/echo",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["tool_id"] == "echo"
    assert payload["active_version"] == "1.0.0"
    assert payload["binding"]["binding_type"] == "echo_job"
    assert payload["immutable_manifest_hash"]
    assert "storage_key" not in str(payload)
    assert "credential_hash" not in str(payload)


async def test_tool_versions_returns_history(settings: Settings) -> None:
    app = create_app()

    async with _client(app) as client:
        response = await client.get(
            "/api/v1/operator/tools/python_script/versions",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert response.status_code == 200
    payload = response.json()
    assert len(payload["items"]) >= 1
    assert all(item["tool_id"] == "python_script" for item in payload["items"])
    assert any(item["is_active"] is True for item in payload["items"])
    assert payload["items"][0]["binding"]["binding_type"] == (
        "python_script_draft_artifact_enqueue"
    )


async def test_tool_endpoints_return_404_for_unknown_tool(settings: Settings) -> None:
    app = create_app()

    async with _client(app) as client:
        detail = await client.get(
            "/api/v1/operator/tools/missing",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        versions = await client.get(
            "/api/v1/operator/tools/missing/versions",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert detail.status_code == 404
    assert versions.status_code == 404


async def test_tool_list_pagination_is_stable(settings: Settings) -> None:
    app = create_app()

    async with _client(app) as client:
        first = await client.get(
            "/api/v1/operator/tools?limit=1",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        second = await client.get(
            f"/api/v1/operator/tools?limit=1&cursor={first.json()['next_cursor']}",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert first.status_code == 200
    assert second.status_code == 200
    assert len(first.json()["items"]) == 1
    assert len(second.json()["items"]) == 1
    assert first.json()["items"][0]["tool_id"] != second.json()["items"][0]["tool_id"]


async def test_disable_and_enable_tool_emit_audit_events(settings: Settings) -> None:
    app = create_app()

    async with _client(app) as client:
        await client.post(
            "/api/v1/operator/tools/echo/enable",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        before_events = await _get_tool_audit_events(settings, tool_id="echo")
        disable_response = await client.post(
            "/api/v1/operator/tools/echo/disable",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        enable_response = await client.post(
            "/api/v1/operator/tools/echo/enable",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert disable_response.status_code == 200
    assert disable_response.json()["enabled"] is False
    assert enable_response.status_code == 200
    assert enable_response.json()["enabled"] is True

    audit_events = (await _get_tool_audit_events(settings, tool_id="echo"))[len(before_events) :]
    event_types = [event.event_type for event in audit_events]
    assert "tool_disabled" in event_types
    assert "tool_enabled" in event_types


async def test_disable_tool_is_idempotent_without_duplicate_audit(settings: Settings) -> None:
    app = create_app()

    async with _client(app) as client:
        await client.post(
            "/api/v1/operator/tools/echo/enable",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        before_events = await _get_tool_audit_events(settings, tool_id="echo")
        first = await client.post(
            "/api/v1/operator/tools/echo/disable",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        second = await client.post(
            "/api/v1/operator/tools/echo/disable",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["enabled"] is False

    audit_events = [
        event
        for event in (await _get_tool_audit_events(settings, tool_id="echo"))[len(before_events) :]
        if event.event_type == "tool_disabled"
    ]
    assert len(audit_events) == 1


async def test_activate_existing_tool_version_updates_read_api(settings: Settings) -> None:
    await _insert_tool_version_fixture(
        settings,
        tool_id="python_script",
        version="1.1.0",
        implementation_version="worker-python-script-2026-07-16-v2",
        immutable_manifest_hash="b" * 64,
    )
    before_events = await _get_tool_audit_events(settings, tool_id="python_script")
    before_detail = await _get_tool_detail_payload(settings, tool_id="python_script")
    before_snapshot = await _get_tool_version_snapshot(settings, tool_id="python_script")
    app = create_app()

    async with _client(app) as client:
        response = await client.post(
            "/api/v1/operator/tools/python_script/activate-version",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={"version": "1.1.0"},
        )
        detail = await client.get(
            "/api/v1/operator/tools/python_script",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        versions = await client.get(
            "/api/v1/operator/tools/python_script/versions",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert response.status_code == 200
    assert response.json()["active_version"] == "1.1.0"
    assert detail.status_code == 200
    assert detail.json()["active_version"] == "1.1.0"
    assert versions.status_code == 200
    active_versions = [item["version"] for item in versions.json()["items"] if item["is_active"]]
    assert active_versions == ["1.1.0"]
    after_snapshot = await _get_tool_version_snapshot(settings, tool_id="python_script")
    assert before_snapshot == after_snapshot

    audit_events = (await _get_tool_audit_events(settings, tool_id="python_script"))[
        len(before_events) :
    ]
    activation = [event for event in audit_events if event.event_type == "tool_version_activated"]
    assert len(activation) == 1
    assert activation[0].payload["previous_active_version"] == before_detail["active_version"]
    assert activation[0].payload["new_active_version"] == "1.1.0"


async def test_activate_tool_version_is_idempotent_without_duplicate_audit(
    settings: Settings,
) -> None:
    await _insert_tool_version_fixture(
        settings,
        tool_id="python_script",
        version="1.1.1",
        implementation_version="worker-python-script-2026-07-16-v2",
        immutable_manifest_hash="c" * 64,
    )
    app = create_app()

    async with _client(app) as client:
        before_events = await _get_tool_audit_events(settings, tool_id="python_script")
        first = await client.post(
            "/api/v1/operator/tools/python_script/activate-version",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={"version": "1.1.1"},
        )
        second = await client.post(
            "/api/v1/operator/tools/python_script/activate-version",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={"version": "1.1.1"},
        )

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["active_version"] == "1.1.1"

    activation = [
        event
        for event in (await _get_tool_audit_events(settings, tool_id="python_script"))[
            len(before_events) :
        ]
        if event.event_type == "tool_version_activated"
    ]
    assert len(activation) == 1


async def test_tool_mutations_reject_missing_tool_or_version(settings: Settings) -> None:
    app = create_app()
    before_events = await _get_tool_audit_events(settings, tool_id="python_script")

    async with _client(app) as client:
        missing_tool = await client.post(
            "/api/v1/operator/tools/missing/enable",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        missing_version = await client.post(
            "/api/v1/operator/tools/python_script/activate-version",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={"version": "9.9.9"},
        )

    assert missing_tool.status_code == 404
    assert missing_version.status_code == 404
    activation = [
        event
        for event in (await _get_tool_audit_events(settings, tool_id="python_script"))[
            len(before_events) :
        ]
        if event.event_type == "tool_version_activated"
    ]
    assert activation == []


async def test_cross_tool_activation_is_rejected_without_audit(settings: Settings) -> None:
    await _insert_tool_version_fixture(
        settings,
        tool_id="python_script",
        version="1.1.2",
        implementation_version="worker-python-script-2026-07-16-v2",
        immutable_manifest_hash="d" * 64,
    )
    before_detail = await _get_tool_detail_payload(settings, tool_id="echo")
    before_events = await _get_tool_audit_events(settings, tool_id="echo")
    app = create_app()

    async with _client(app) as client:
        response = await client.post(
            "/api/v1/operator/tools/echo/activate-version",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={"version": "1.1.2"},
        )

    assert response.status_code == 404
    after_detail = await _get_tool_detail_payload(settings, tool_id="echo")
    assert before_detail["active_version"] == after_detail["active_version"]
    assert before_detail["enabled"] == after_detail["enabled"]
    activation = [
        event
        for event in (await _get_tool_audit_events(settings, tool_id="echo"))[len(before_events) :]
        if event.event_type == "tool_version_activated"
    ]
    assert activation == []


def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")


async def _insert_tool_version_fixture(
    settings: Settings,
    *,
    tool_id: str,
    version: str,
    implementation_version: str,
    immutable_manifest_hash: str,
) -> None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        definition = await session.scalar(
            select(ToolDefinition).where(ToolDefinition.tool_id == tool_id).limit(1)
        )
        assert definition is not None
        current_version = await session.scalar(
            select(ToolVersion)
            .where(ToolVersion.tool_definition_id == definition.id)
            .order_by(ToolVersion.created_at.desc(), ToolVersion.id.desc())
            .limit(1)
        )
        assert current_version is not None
        current_binding = await session.scalar(
            select(ToolExecutionBinding)
            .where(ToolExecutionBinding.tool_version_id == current_version.id)
            .limit(1)
        )
        assert current_binding is not None
        existing_version = await session.scalar(
            select(ToolVersion)
            .where(ToolVersion.tool_definition_id == definition.id, ToolVersion.version == version)
            .limit(1)
        )
        if existing_version is not None:
            return

        new_version = ToolVersion(
            id=uuid.uuid4(),
            tool_definition_id=definition.id,
            version=version,
            name=current_version.name,
            description=current_version.description,
            input_schema=current_version.input_schema,
            output_schema=current_version.output_schema,
            execution_location=current_version.execution_location,
            required_worker_capabilities=list(current_version.required_worker_capabilities),
            required_trust_level=current_version.required_trust_level,
            permission_scopes=list(current_version.permission_scopes),
            risk_level=current_version.risk_level,
            approval_policy=current_version.approval_policy,
            timeout_seconds=current_version.timeout_seconds,
            resource_limits=dict(current_version.resource_limits),
            implementation_version=implementation_version,
            provenance={"source": "test-fixture"},
            deprecation_state=ToolDeprecationState.ACTIVE,
            immutable_manifest_hash=immutable_manifest_hash,
        )
        session.add(new_version)
        session.add(
            ToolExecutionBinding(
                id=uuid.uuid4(),
                tool_version_id=new_version.id,
                binding_type=current_binding.binding_type,
                job_type=current_binding.job_type,
                execution_profile=current_binding.execution_profile,
            )
        )
        await session.commit()
    await db_factory.engine.dispose()


async def _get_tool_audit_events(settings: Settings, *, tool_id: str) -> list[AuditEvent]:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        result = await session.execute(
            select(AuditEvent)
            .where(AuditEvent.resource_type == "tool", AuditEvent.resource_id == tool_id)
            .order_by(AuditEvent.created_at.asc(), AuditEvent.id.asc())
        )
    await db_factory.engine.dispose()
    return list(result.scalars())


async def _get_tool_version_snapshot(
    settings: Settings,
    *,
    tool_id: str,
) -> list[tuple[str, str, str]]:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        definition = await session.scalar(
            select(ToolDefinition).where(ToolDefinition.tool_id == tool_id).limit(1)
        )
        assert definition is not None
        result = await session.execute(
            select(ToolVersion)
            .where(ToolVersion.tool_definition_id == definition.id)
            .order_by(ToolVersion.version.asc())
        )
    await db_factory.engine.dispose()
    return [(row.version, str(row.id), row.immutable_manifest_hash) for row in result.scalars()]


async def _get_tool_detail_payload(settings: Settings, *, tool_id: str) -> dict[str, object]:
    app = create_app()
    async with _client(app) as client:
        response = await client.get(
            f"/api/v1/operator/tools/{tool_id}",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
    assert response.status_code == 200
    return response.json()
