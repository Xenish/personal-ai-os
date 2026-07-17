from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from personal_ai_os.application.pagination import DecodedCursor
from personal_ai_os.persistence.models.skills import (
    SkillActiveVersion,
    SkillDefinition,
    SkillResource,
    SkillToolBinding,
    SkillVersion,
)
from personal_ai_os.persistence.models.tools import ToolDefinition


@dataclass(frozen=True)
class SkillToolBindingRecord:
    binding: SkillToolBinding
    tool_definition: ToolDefinition


@dataclass(frozen=True)
class SkillListItemRecord:
    definition: SkillDefinition
    active_version: SkillVersion
    enabled: bool
    allowed_tool_count: int
    resource_count: int


@dataclass(frozen=True)
class SkillDetailRecord:
    definition: SkillDefinition
    active_version: SkillVersion
    enabled: bool
    allowed_tool_count: int
    resource_count: int
    resources: tuple[SkillResource, ...]
    tool_bindings: tuple[SkillToolBindingRecord, ...]


@dataclass(frozen=True)
class SkillVersionRecord:
    definition: SkillDefinition
    version: SkillVersion
    enabled: bool
    is_active: bool
    resources: tuple[SkillResource, ...]
    tool_bindings: tuple[SkillToolBindingRecord, ...]


class SkillRegistryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_skills(
        self,
        *,
        cursor: DecodedCursor | None,
        limit: int,
    ) -> list[SkillListItemRecord]:
        allowed_tool_count = (
            select(func.count(SkillToolBinding.id))
            .where(SkillToolBinding.skill_version_id == SkillVersion.id)
            .scalar_subquery()
        )
        resource_count = (
            select(func.count(SkillResource.id))
            .where(SkillResource.skill_version_id == SkillVersion.id)
            .scalar_subquery()
        )
        stmt: Select[Any] = (
            select(
                SkillDefinition,
                SkillVersion,
                SkillActiveVersion.enabled,
                allowed_tool_count.label("allowed_tool_count"),
                resource_count.label("resource_count"),
            )
            .select_from(SkillDefinition)
            .join(SkillActiveVersion, SkillActiveVersion.skill_definition_id == SkillDefinition.id)
            .join(SkillVersion, SkillVersion.id == SkillActiveVersion.active_skill_version_id)
            .order_by(SkillDefinition.created_at.desc(), SkillDefinition.id.desc())
            .limit(limit + 1)
        )
        if cursor is not None:
            stmt = stmt.where(
                or_(
                    SkillDefinition.created_at < cursor.created_at,
                    and_(
                        SkillDefinition.created_at == cursor.created_at,
                        SkillDefinition.id < cursor.resource_id,
                    ),
                )
            )
        result = await self._session.execute(stmt)
        return [
            SkillListItemRecord(
                definition=row[0],
                active_version=row[1],
                enabled=bool(row[2]),
                allowed_tool_count=int(row[3]),
                resource_count=int(row[4]),
            )
            for row in result
        ]

    async def get_skill_by_skill_id(self, skill_id: str) -> SkillDetailRecord | None:
        list_item = await self._get_skill_summary(skill_id)
        if list_item is None:
            return None
        resources_map = await self._list_resources_by_version_ids([list_item.active_version.id])
        bindings_map = await self._list_bindings_by_version_ids([list_item.active_version.id])
        return SkillDetailRecord(
            definition=list_item.definition,
            active_version=list_item.active_version,
            enabled=list_item.enabled,
            allowed_tool_count=list_item.allowed_tool_count,
            resource_count=list_item.resource_count,
            resources=resources_map.get(list_item.active_version.id, ()),
            tool_bindings=bindings_map.get(list_item.active_version.id, ()),
        )

    async def list_skill_versions(self, skill_id: str) -> list[SkillVersionRecord]:
        stmt = (
            select(
                SkillDefinition,
                SkillVersion,
                SkillActiveVersion.enabled,
                (SkillActiveVersion.active_skill_version_id == SkillVersion.id).label("is_active"),
            )
            .select_from(SkillDefinition)
            .join(SkillVersion, SkillVersion.skill_definition_id == SkillDefinition.id)
            .join(SkillActiveVersion, SkillActiveVersion.skill_definition_id == SkillDefinition.id)
            .where(SkillDefinition.skill_id == skill_id)
            .order_by(SkillVersion.created_at.desc(), SkillVersion.id.desc())
        )
        result = await self._session.execute(stmt)
        rows = list(result)
        version_ids = [row[1].id for row in rows]
        resources_map = await self._list_resources_by_version_ids(version_ids)
        bindings_map = await self._list_bindings_by_version_ids(version_ids)
        return [
            SkillVersionRecord(
                definition=row[0],
                version=row[1],
                enabled=bool(row[2]),
                is_active=bool(row[3]),
                resources=resources_map.get(row[1].id, ()),
                tool_bindings=bindings_map.get(row[1].id, ()),
            )
            for row in rows
        ]

    async def _get_skill_summary(self, skill_id: str) -> SkillListItemRecord | None:
        allowed_tool_count = (
            select(func.count(SkillToolBinding.id))
            .where(SkillToolBinding.skill_version_id == SkillVersion.id)
            .scalar_subquery()
        )
        resource_count = (
            select(func.count(SkillResource.id))
            .where(SkillResource.skill_version_id == SkillVersion.id)
            .scalar_subquery()
        )
        stmt = (
            select(
                SkillDefinition,
                SkillVersion,
                SkillActiveVersion.enabled,
                allowed_tool_count.label("allowed_tool_count"),
                resource_count.label("resource_count"),
            )
            .select_from(SkillDefinition)
            .join(SkillActiveVersion, SkillActiveVersion.skill_definition_id == SkillDefinition.id)
            .join(SkillVersion, SkillVersion.id == SkillActiveVersion.active_skill_version_id)
            .where(SkillDefinition.skill_id == skill_id)
            .limit(1)
        )
        result = await self._session.execute(stmt)
        row = result.one_or_none()
        if row is None:
            return None
        return SkillListItemRecord(
            definition=row[0],
            active_version=row[1],
            enabled=bool(row[2]),
            allowed_tool_count=int(row[3]),
            resource_count=int(row[4]),
        )

    async def _list_resources_by_version_ids(
        self,
        version_ids: list[uuid.UUID],
    ) -> dict[uuid.UUID, tuple[SkillResource, ...]]:
        if not version_ids:
            return {}
        stmt = (
            select(SkillResource)
            .where(SkillResource.skill_version_id.in_(version_ids))
            .order_by(SkillResource.logical_path.asc(), SkillResource.id.asc())
        )
        result = await self._session.execute(stmt)
        grouped: dict[uuid.UUID, list[SkillResource]] = defaultdict(list)
        for resource in result.scalars():
            grouped[resource.skill_version_id].append(resource)
        return {key: tuple(value) for key, value in grouped.items()}

    async def _list_bindings_by_version_ids(
        self,
        version_ids: list[uuid.UUID],
    ) -> dict[uuid.UUID, tuple[SkillToolBindingRecord, ...]]:
        if not version_ids:
            return {}
        stmt = (
            select(SkillToolBinding, ToolDefinition)
            .select_from(SkillToolBinding)
            .join(ToolDefinition, ToolDefinition.id == SkillToolBinding.tool_definition_id)
            .where(SkillToolBinding.skill_version_id.in_(version_ids))
            .order_by(ToolDefinition.tool_id.asc(), SkillToolBinding.id.asc())
        )
        result = await self._session.execute(stmt)
        grouped: dict[uuid.UUID, list[SkillToolBindingRecord]] = defaultdict(list)
        for binding, tool_definition in result:
            grouped[binding.skill_version_id].append(
                SkillToolBindingRecord(
                    binding=binding,
                    tool_definition=tool_definition,
                )
            )
        return {key: tuple(value) for key, value in grouped.items()}
