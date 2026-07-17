from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from personal_ai_os.application.errors import NotFoundError
from personal_ai_os.application.pagination import decode_cursor, encode_cursor, normalize_page_size
from personal_ai_os.persistence.repositories.skill_registry import (
    SkillDetailRecord,
    SkillListItemRecord,
    SkillRegistryRepository,
    SkillToolBindingRecord,
    SkillVersionRecord,
)
from personal_ai_os.settings import Settings


@dataclass(frozen=True)
class CursorListResult[T]:
    items: list[T]
    next_cursor: str | None


class SkillRegistryService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._repository = SkillRegistryRepository(session)
        self._settings = settings

    async def list_skills(
        self,
        *,
        cursor: str | None,
        limit: int | None,
    ) -> CursorListResult[dict[str, Any]]:
        normalized_limit = normalize_page_size(
            requested_limit=limit,
            default_limit=25,
            max_limit=self._settings.operator_max_page_size,
        )
        items = await self._repository.list_skills(
            cursor=decode_cursor(cursor),
            limit=normalized_limit,
        )
        sliced = items[:normalized_limit]
        next_cursor = None
        if len(items) > normalized_limit:
            last = sliced[-1]
            next_cursor = encode_cursor(
                created_at=last.definition.created_at,
                resource_id=last.definition.id,
            )
        return CursorListResult(
            items=[_serialize_skill_list_item(item) for item in sliced],
            next_cursor=next_cursor,
        )

    async def get_skill(self, skill_id: str) -> dict[str, Any]:
        item = await self._repository.get_skill_by_skill_id(skill_id)
        if item is None:
            raise NotFoundError("skill not found")
        return _serialize_skill_detail(item)

    async def list_skill_versions(self, skill_id: str) -> list[dict[str, Any]]:
        items = await self._repository.list_skill_versions(skill_id)
        if not items:
            raise NotFoundError("skill not found")
        return [_serialize_skill_version(item) for item in items]


def _serialize_skill_list_item(item: SkillListItemRecord) -> dict[str, Any]:
    return {
        "skill_id": item.definition.skill_id,
        "name": item.definition.name,
        "description": item.definition.description,
        "skill_kind": item.active_version.skill_kind,
        "active_version": item.active_version.version,
        "enabled": item.enabled,
        "imported_source_format": item.active_version.imported_source_format,
        "deprecation_state": item.active_version.deprecation_state,
        "allowed_tool_count": item.allowed_tool_count,
        "resource_count": item.resource_count,
        "created_at": item.definition.created_at,
    }


def _serialize_skill_detail(item: SkillDetailRecord) -> dict[str, Any]:
    return {
        **_skill_summary_payload(
            skill_id=item.definition.skill_id,
            name=item.definition.name,
            description=item.definition.description,
            skill_kind=item.active_version.skill_kind,
            active_version=item.active_version.version,
            enabled=item.enabled,
            imported_source_format=item.active_version.imported_source_format,
            deprecation_state=item.active_version.deprecation_state,
            allowed_tool_count=item.allowed_tool_count,
            resource_count=item.resource_count,
            created_at=item.definition.created_at,
        ),
        "instructions_text": item.active_version.instructions_text,
        "input_schema": item.active_version.input_schema_json,
        "output_schema": item.active_version.output_schema_json,
        "required_capabilities": list(item.active_version.required_capabilities_json),
        "permission_scopes": item.active_version.permission_scopes_json,
        "model_hints": item.active_version.model_hints_json,
        "examples": item.active_version.examples_json,
        "evaluation_criteria": item.active_version.evaluation_criteria_json,
        "compatibility_metadata": item.active_version.compatibility_metadata_json,
        "provenance": item.active_version.provenance_json,
        "immutable_package_hash": item.active_version.immutable_package_hash,
        "format_version": item.active_version.format_version,
        "allowed_tools": [_serialize_tool_binding(binding) for binding in item.tool_bindings],
        "resources": [_serialize_resource(resource) for resource in item.resources],
        "worker_environment_requirements": item.active_version.compatibility_metadata_json.get(
            "worker_environment",
            {},
        ),
    }


def _serialize_skill_version(item: SkillVersionRecord) -> dict[str, Any]:
    return {
        "skill_id": item.definition.skill_id,
        "name": item.definition.name,
        "description": item.definition.description,
        "version": item.version.version,
        "is_active": item.is_active,
        "enabled": item.enabled,
        "format_version": item.version.format_version,
        "skill_kind": item.version.skill_kind,
        "instructions_text": item.version.instructions_text,
        "input_schema": item.version.input_schema_json,
        "output_schema": item.version.output_schema_json,
        "required_capabilities": list(item.version.required_capabilities_json),
        "permission_scopes": item.version.permission_scopes_json,
        "model_hints": item.version.model_hints_json,
        "examples": item.version.examples_json,
        "evaluation_criteria": item.version.evaluation_criteria_json,
        "compatibility_metadata": item.version.compatibility_metadata_json,
        "worker_environment_requirements": item.version.compatibility_metadata_json.get(
            "worker_environment",
            {},
        ),
        "provenance": item.version.provenance_json,
        "imported_source_format": item.version.imported_source_format,
        "deprecation_state": item.version.deprecation_state,
        "immutable_package_hash": item.version.immutable_package_hash,
        "allowed_tools": [_serialize_tool_binding(binding) for binding in item.tool_bindings],
        "resources": [_serialize_resource(resource) for resource in item.resources],
        "created_at": item.version.created_at,
    }


def _skill_summary_payload(
    *,
    skill_id: str,
    name: str,
    description: str,
    skill_kind: Any,
    active_version: str,
    enabled: bool,
    imported_source_format: Any,
    deprecation_state: Any,
    allowed_tool_count: int,
    resource_count: int,
    created_at: Any,
) -> dict[str, Any]:
    return {
        "skill_id": skill_id,
        "name": name,
        "description": description,
        "skill_kind": skill_kind,
        "active_version": active_version,
        "enabled": enabled,
        "imported_source_format": imported_source_format,
        "deprecation_state": deprecation_state,
        "allowed_tool_count": allowed_tool_count,
        "resource_count": resource_count,
        "created_at": created_at,
    }


def _serialize_tool_binding(binding: SkillToolBindingRecord) -> dict[str, Any]:
    return {
        "tool_id": binding.tool_definition.tool_id,
        "required": binding.binding.required,
    }


def _serialize_resource(resource: Any) -> dict[str, Any]:
    return {
        "logical_path": resource.logical_path,
        "resource_kind": resource.resource_kind,
        "content_type": resource.content_type,
        "size_bytes": resource.size_bytes,
        "sha256": resource.sha256,
        "required": resource.required,
        "executable_indicator": resource.executable_indicator,
        "description": resource.description,
    }
