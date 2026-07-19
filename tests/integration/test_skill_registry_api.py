from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from personal_ai_os.api.app import create_app
from personal_ai_os.domain.skills import (
    ResourceDescriptor,
    ResourceKind,
    SkillManifest,
    hash_skill_package,
)
from personal_ai_os.domain.skills.types import (
    ImportedSourceFormat,
    SkillDeprecationState,
    SkillKind,
)
from personal_ai_os.persistence.db import DatabaseSessionFactory
from personal_ai_os.persistence.models.skills import (
    SkillActiveVersion,
    SkillDefinition,
    SkillResource,
    SkillToolBinding,
    SkillVersion,
)
from personal_ai_os.persistence.models.tools import ToolDefinition
from personal_ai_os.settings import Settings


@pytest_asyncio.fixture(autouse=True)
async def cleanup_test_skill_registry_rows(settings: Settings) -> AsyncIterator[None]:
    await _delete_test_created_skill_rows(settings)
    try:
        yield
    finally:
        await _delete_test_created_skill_rows(settings)


async def test_list_skills_requires_admin_token() -> None:
    app = create_app()

    async with _client(app) as client:
        response = await client.get("/api/v1/operator/skills")

    assert response.status_code == 401


async def test_list_skills_returns_seeded_native_skill(settings: Settings) -> None:
    app = create_app()

    async with _client(app) as client:
        response = await client.get(
            "/api/v1/operator/skills",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["next_cursor"] is None
    assert [item["skill_id"] for item in payload["items"]] == ["code_review_basic"]
    assert payload["items"][0]["allowed_tool_count"] == 0
    assert payload["items"][0]["resource_count"] == 1


async def test_skill_detail_returns_safe_instruction_text_and_metadata(settings: Settings) -> None:
    app = create_app()

    async with _client(app) as client:
        response = await client.get(
            "/api/v1/operator/skills/code_review_basic",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["skill_id"] == "code_review_basic"
    assert payload["skill_kind"] == "instruction_only"
    assert "# Code Review Basic" in payload["instructions_text"]
    assert payload["permission_scopes"]["network_domain_scopes"] == []
    assert payload["worker_environment_requirements"]["required_runtime_families"] == []
    assert payload["resources"][0]["logical_path"] == "SKILL.md"
    serialized = str(payload)
    assert "<h1>" not in serialized
    assert "/Users/" not in serialized


async def test_skill_versions_returns_history(settings: Settings) -> None:
    app = create_app()

    async with _client(app) as client:
        response = await client.get(
            "/api/v1/operator/skills/code_review_basic/versions",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert response.status_code == 200
    payload = response.json()
    assert len(payload["items"]) == 1
    assert payload["items"][0]["is_active"] is True
    assert payload["items"][0]["immutable_package_hash"]


async def test_skill_endpoints_return_404_for_unknown_skill(settings: Settings) -> None:
    app = create_app()

    async with _client(app) as client:
        detail = await client.get(
            "/api/v1/operator/skills/missing",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        versions = await client.get(
            "/api/v1/operator/skills/missing/versions",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert detail.status_code == 404
    assert versions.status_code == 404


async def test_skill_list_pagination_is_stable(settings: Settings) -> None:
    await _insert_skill_fixture(settings, skill_id="review.echo", version="1.0.0")
    app = create_app()

    async with _client(app) as client:
        first = await client.get(
            "/api/v1/operator/skills?limit=1",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        second = await client.get(
            f"/api/v1/operator/skills?limit=1&cursor={first.json()['next_cursor']}",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert first.status_code == 200
    assert second.status_code == 200
    assert len(first.json()["items"]) == 1
    assert len(second.json()["items"]) == 1
    assert first.json()["items"][0]["skill_id"] != second.json()["items"][0]["skill_id"]


async def test_skill_detail_exposes_real_tool_bindings(settings: Settings) -> None:
    await _insert_skill_fixture(
        settings,
        skill_id="review.echo.bound",
        version="1.0.0",
        tool_ids=["echo"],
    )
    app = create_app()

    async with _client(app) as client:
        response = await client.get(
            "/api/v1/operator/skills/review.echo.bound",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["allowed_tools"] == [{"tool_id": "echo", "required": True}]


async def test_skill_operator_routes_do_not_expose_mutations(settings: Settings) -> None:
    app = create_app()

    async with _client(app) as client:
        create_response = await client.post(
            "/api/v1/operator/skills",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        enable_response = await client.post(
            "/api/v1/operator/skills/code_review_basic/enable",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert create_response.status_code == 405
    assert enable_response.status_code == 404


async def _insert_skill_fixture(
    settings: Settings,
    *,
    skill_id: str,
    version: str,
    tool_ids: list[str] | None = None,
) -> None:
    tool_ids = tool_ids or []
    db_factory = DatabaseSessionFactory(settings)
    definition_id = uuid.uuid4()
    version_id = uuid.uuid4()
    instructions_text = f"# {skill_id}\n\nPlain text instructions.\n"
    resources = [
        ResourceDescriptor(
            logical_path="SKILL.md",
            content_type="text/markdown",
            size_bytes=len(instructions_text.encode("utf-8")),
            sha256="a" * 64,
            resource_kind=ResourceKind.INSTRUCTION,
            executable_indicator=False,
            required=True,
            description="Instructions",
        )
    ]
    manifest = SkillManifest(
        skill_id=skill_id,
        version=version,
        name=f"Skill {skill_id}",
        description=f"Description for {skill_id}",
        skill_kind=SkillKind.EXECUTABLE_GUIDANCE if tool_ids else SkillKind.INSTRUCTION_ONLY,
        instructions_path="SKILL.md",
        input_schema={},
        output_schema={},
        allowed_tools=tool_ids,
        required_capabilities=[],
        permission_scopes={"registered_tool_ids": tool_ids},
        bundled_resources=resources,
        compatibility_metadata={},
        provenance={"source_type": "native", "source_identifier": "test"},
        imported_source_format=ImportedSourceFormat.NATIVE_V1,
        deprecation_state=SkillDeprecationState.ACTIVE,
    )
    package_hash = hash_skill_package(manifest)
    async with db_factory.session() as session:
        await _persist_skill_fixture(
            session,
            definition_id=definition_id,
            version_id=version_id,
            manifest=manifest,
            instructions_text=instructions_text,
            package_hash=package_hash,
            tool_ids=tool_ids,
        )
        await session.commit()
    await db_factory.engine.dispose()


async def _persist_skill_fixture(
    session: AsyncSession,
    *,
    definition_id: uuid.UUID,
    version_id: uuid.UUID,
    manifest: SkillManifest,
    instructions_text: str,
    package_hash: str,
    tool_ids: list[str],
) -> None:
    tools: dict[str, uuid.UUID] = {}
    if tool_ids:
        result = await session.execute(
            ToolDefinition.__table__.select().where(ToolDefinition.tool_id.in_(tool_ids))
        )
        tools = {row.tool_id: row.id for row in result}
    session.add(
        SkillDefinition(
            id=definition_id,
            skill_id=manifest.skill_id,
            name=manifest.name,
            description=manifest.description,
        )
    )
    session.add(
        SkillVersion(
            id=version_id,
            skill_definition_id=definition_id,
            version=manifest.version,
            format_version=manifest.format_version,
            skill_kind=manifest.skill_kind,
            instructions_text=instructions_text,
            input_schema_json=manifest.input_schema,
            output_schema_json=manifest.output_schema,
            required_capabilities_json=manifest.required_capabilities,
            permission_scopes_json=manifest.permission_scopes.model_dump(mode="json"),
            model_hints_json=manifest.model_hints.model_dump(mode="json"),
            examples_json=[],
            evaluation_criteria_json=[],
            compatibility_metadata_json=manifest.compatibility_metadata.model_dump(mode="json"),
            provenance_json=manifest.provenance.model_dump(mode="json"),
            imported_source_format=manifest.imported_source_format,
            immutable_package_hash=package_hash,
            deprecation_state=manifest.deprecation_state,
        )
    )
    await session.flush()
    session.add(
        SkillActiveVersion(
            skill_definition_id=definition_id,
            active_skill_version_id=version_id,
            enabled=True,
        )
    )
    session.add(
        SkillResource(
            id=uuid.uuid4(),
            skill_version_id=version_id,
            logical_path="SKILL.md",
            resource_kind=ResourceKind.INSTRUCTION,
            content_type="text/markdown",
            size_bytes=len(instructions_text.encode("utf-8")),
            sha256="a" * 64,
            required=True,
            executable_indicator=False,
            description="Instructions",
            storage_reference=None,
        )
    )
    if tool_ids:
        for tool_id in tool_ids:
            session.add(
                SkillToolBinding(
                    id=uuid.uuid4(),
                    skill_version_id=version_id,
                    tool_definition_id=tools[tool_id],
                    required=True,
                )
            )


def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")


async def _delete_test_created_skill_rows(settings: Settings) -> None:
    db_factory = DatabaseSessionFactory(settings)
    async with db_factory.session() as session:
        definition_ids = list(await _get_test_created_skill_definition_ids(session))
        if definition_ids:
            version_ids = list(await _get_skill_version_ids(session, definition_ids))
            if version_ids:
                await session.execute(
                    delete(SkillToolBinding).where(
                        SkillToolBinding.skill_version_id.in_(version_ids)
                    )
                )
                await session.execute(
                    delete(SkillResource).where(SkillResource.skill_version_id.in_(version_ids))
                )
            await session.execute(
                delete(SkillActiveVersion).where(
                    SkillActiveVersion.skill_definition_id.in_(definition_ids)
                )
            )
            await session.execute(
                delete(SkillVersion).where(SkillVersion.skill_definition_id.in_(definition_ids))
            )
            await session.execute(
                delete(SkillDefinition).where(SkillDefinition.id.in_(definition_ids))
            )
        await session.commit()
    await db_factory.engine.dispose()


async def _get_test_created_skill_definition_ids(session: AsyncSession) -> tuple[uuid.UUID, ...]:
    result = await session.execute(
        select(SkillDefinition.id)
        .where(SkillDefinition.skill_id != "code_review_basic")
        .order_by(SkillDefinition.skill_id.asc())
    )
    return tuple(result.scalars().all())


async def _get_skill_version_ids(
    session: AsyncSession,
    definition_ids: list[uuid.UUID],
) -> tuple[uuid.UUID, ...]:
    result = await session.execute(
        select(SkillVersion.id)
        .where(SkillVersion.skill_definition_id.in_(definition_ids))
        .order_by(SkillVersion.version.asc())
    )
    return tuple(result.scalars().all())
