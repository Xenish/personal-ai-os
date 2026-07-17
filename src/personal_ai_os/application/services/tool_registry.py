from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from personal_ai_os.application.errors import NotFoundError
from personal_ai_os.application.pagination import encode_cursor, normalize_page_size
from personal_ai_os.persistence.models.audit import AuditEvent
from personal_ai_os.persistence.repositories.tool_registry import (
    ToolListItemRecord,
    ToolMutationRecord,
    ToolRegistryRepository,
    ToolVersionRecord,
)
from personal_ai_os.settings import Settings


@dataclass(frozen=True)
class CursorListResult[T]:
    items: list[T]
    next_cursor: str | None


class ToolRegistryService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._repository = ToolRegistryRepository(session)
        self._settings = settings

    async def list_tools(
        self,
        *,
        cursor: str | None,
        limit: int | None,
    ) -> CursorListResult[dict[str, Any]]:
        from personal_ai_os.application.pagination import decode_cursor

        normalized_limit = normalize_page_size(
            requested_limit=limit,
            default_limit=25,
            max_limit=self._settings.operator_max_page_size,
        )
        items = await self._repository.list_tools(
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
            items=[_serialize_tool_list_item(item) for item in sliced],
            next_cursor=next_cursor,
        )

    async def get_tool_detail(self, tool_id: str) -> dict[str, Any]:
        item = await self._repository.get_tool_by_tool_id(tool_id)
        if item is None:
            raise NotFoundError("tool not found")
        return _serialize_tool_detail(item)

    async def list_tool_versions(self, tool_id: str) -> list[dict[str, Any]]:
        items = await self._repository.list_tool_versions(tool_id)
        if not items:
            raise NotFoundError("tool not found")
        return [_serialize_tool_version(item) for item in items]

    async def enable_tool(self, tool_id: str) -> dict[str, Any]:
        return await self._set_tool_enabled(tool_id, enabled=True)

    async def disable_tool(self, tool_id: str) -> dict[str, Any]:
        return await self._set_tool_enabled(tool_id, enabled=False)

    async def activate_tool_version(self, tool_id: str, *, version: str) -> dict[str, Any]:
        record = await self._get_mutation_record(tool_id)
        target_version = await self._repository.get_tool_version_for_definition(
            tool_definition_id=record.definition.id,
            version=version,
        )
        if target_version is None:
            raise NotFoundError("tool version not found")
        if target_version.id == record.active_pointer.active_tool_version_id:
            return await self.get_tool_detail(tool_id)

        previous_active_version = record.active_version.version
        record.active_pointer.active_tool_version_id = target_version.id
        self._session.add(
            _tool_audit(
                "tool_version_activated",
                tool_id=tool_id,
                payload={
                    "tool_id": tool_id,
                    "previous_active_version": previous_active_version,
                    "new_active_version": target_version.version,
                },
            )
        )
        await self._session.commit()
        return await self.get_tool_detail(tool_id)

    async def _set_tool_enabled(self, tool_id: str, *, enabled: bool) -> dict[str, Any]:
        record = await self._get_mutation_record(tool_id)
        if record.active_pointer.enabled is enabled:
            return await self.get_tool_detail(tool_id)

        previous_enabled = bool(record.active_pointer.enabled)
        record.active_pointer.enabled = enabled
        self._session.add(
            _tool_audit(
                "tool_enabled" if enabled else "tool_disabled",
                tool_id=tool_id,
                payload={
                    "tool_id": tool_id,
                    "previous_enabled": previous_enabled,
                    "new_enabled": enabled,
                },
            )
        )
        await self._session.commit()
        return await self.get_tool_detail(tool_id)

    async def _get_mutation_record(self, tool_id: str) -> ToolMutationRecord:
        record = await self._repository.get_tool_mutation_record_for_update(tool_id)
        if record is None:
            raise NotFoundError("tool not found")
        return record


def _serialize_tool_list_item(item: ToolListItemRecord) -> dict[str, Any]:
    return {
        "tool_id": item.definition.tool_id,
        "name": item.active_version.name,
        "description": item.active_version.description,
        "active_version": item.active_version.version,
        "enabled": item.enabled,
        "risk_level": item.active_version.risk_level,
        "execution_location": item.active_version.execution_location,
        "required_worker_capabilities": list(item.active_version.required_worker_capabilities),
        "required_trust_level": item.active_version.required_trust_level,
        "binding": _binding_summary(item.binding),
        "created_at": item.definition.created_at,
    }


def _serialize_tool_detail(item: ToolListItemRecord) -> dict[str, Any]:
    payload = _serialize_tool_list_item(item)
    payload.update(
        {
            "input_schema": item.active_version.input_schema,
            "output_schema": item.active_version.output_schema,
            "permission_scopes": list(item.active_version.permission_scopes),
            "approval_policy": item.active_version.approval_policy,
            "timeout_seconds": item.active_version.timeout_seconds,
            "resource_limits": item.active_version.resource_limits,
            "implementation_version": item.active_version.implementation_version,
            "provenance": item.active_version.provenance,
            "deprecation_state": item.active_version.deprecation_state,
            "immutable_manifest_hash": item.active_version.immutable_manifest_hash,
        }
    )
    return payload


def _serialize_tool_version(item: ToolVersionRecord) -> dict[str, Any]:
    return {
        "tool_id": item.definition.tool_id,
        "version": item.version.version,
        "name": item.version.name,
        "description": item.version.description,
        "is_active": item.is_active,
        "enabled": item.enabled,
        "input_schema": item.version.input_schema,
        "output_schema": item.version.output_schema,
        "execution_location": item.version.execution_location,
        "required_worker_capabilities": list(item.version.required_worker_capabilities),
        "required_trust_level": item.version.required_trust_level,
        "permission_scopes": list(item.version.permission_scopes),
        "risk_level": item.version.risk_level,
        "approval_policy": item.version.approval_policy,
        "timeout_seconds": item.version.timeout_seconds,
        "resource_limits": item.version.resource_limits,
        "implementation_version": item.version.implementation_version,
        "provenance": item.version.provenance,
        "deprecation_state": item.version.deprecation_state,
        "immutable_manifest_hash": item.version.immutable_manifest_hash,
        "binding": _binding_summary(item.binding),
        "created_at": item.version.created_at,
    }


def _binding_summary(binding: Any) -> dict[str, Any]:
    return {
        "binding_type": binding.binding_type,
        "job_type": binding.job_type,
        "execution_profile": binding.execution_profile,
    }


def _tool_audit(
    event_type: str,
    *,
    tool_id: str,
    payload: dict[str, Any],
) -> AuditEvent:
    return AuditEvent(
        event_type=event_type,
        actor_type="admin",
        actor_id="admin",
        resource_type="tool",
        resource_id=tool_id,
        payload=payload,
    )
