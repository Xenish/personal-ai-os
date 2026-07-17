from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from personal_ai_os.application.pagination import DecodedCursor
from personal_ai_os.persistence.models.tools import (
    ToolActiveVersion,
    ToolDefinition,
    ToolExecutionBinding,
    ToolVersion,
)


@dataclass(frozen=True)
class ToolListItemRecord:
    definition: ToolDefinition
    active_version: ToolVersion
    binding: ToolExecutionBinding
    enabled: bool


@dataclass(frozen=True)
class ToolVersionRecord:
    definition: ToolDefinition
    version: ToolVersion
    binding: ToolExecutionBinding
    enabled: bool
    is_active: bool


@dataclass(frozen=True)
class ToolMutationRecord:
    definition: ToolDefinition
    active_pointer: ToolActiveVersion
    active_version: ToolVersion


@dataclass(frozen=True)
class ToolBindingRecord:
    definition: ToolDefinition
    active_pointer: ToolActiveVersion
    active_version: ToolVersion
    binding: ToolExecutionBinding


class ToolRegistryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_tools(
        self,
        *,
        cursor: DecodedCursor | None,
        limit: int,
    ) -> list[ToolListItemRecord]:
        stmt: Select[Any] = (
            select(
                ToolDefinition,
                ToolVersion,
                ToolExecutionBinding,
                ToolActiveVersion.enabled,
            )
            .select_from(ToolDefinition)
            .join(ToolActiveVersion, ToolActiveVersion.tool_definition_id == ToolDefinition.id)
            .join(ToolVersion, ToolVersion.id == ToolActiveVersion.active_tool_version_id)
            .join(ToolExecutionBinding, ToolExecutionBinding.tool_version_id == ToolVersion.id)
            .order_by(ToolDefinition.created_at.desc(), ToolDefinition.id.desc())
            .limit(limit + 1)
        )
        if cursor is not None:
            stmt = stmt.where(
                or_(
                    ToolDefinition.created_at < cursor.created_at,
                    and_(
                        ToolDefinition.created_at == cursor.created_at,
                        ToolDefinition.id < cursor.resource_id,
                    ),
                )
            )
        result = await self._session.execute(stmt)
        return [
            ToolListItemRecord(
                definition=row[0],
                active_version=row[1],
                binding=row[2],
                enabled=bool(row[3]),
            )
            for row in result
        ]

    async def get_tool_by_tool_id(self, tool_id: str) -> ToolListItemRecord | None:
        stmt = (
            select(
                ToolDefinition,
                ToolVersion,
                ToolExecutionBinding,
                ToolActiveVersion.enabled,
            )
            .select_from(ToolDefinition)
            .join(ToolActiveVersion, ToolActiveVersion.tool_definition_id == ToolDefinition.id)
            .join(ToolVersion, ToolVersion.id == ToolActiveVersion.active_tool_version_id)
            .join(ToolExecutionBinding, ToolExecutionBinding.tool_version_id == ToolVersion.id)
            .where(ToolDefinition.tool_id == tool_id)
            .limit(1)
        )
        result = await self._session.execute(stmt)
        row = result.one_or_none()
        if row is None:
            return None
        return ToolListItemRecord(
            definition=row[0],
            active_version=row[1],
            binding=row[2],
            enabled=bool(row[3]),
        )

    async def list_tool_versions(self, tool_id: str) -> list[ToolVersionRecord]:
        stmt = (
            select(
                ToolDefinition,
                ToolVersion,
                ToolExecutionBinding,
                ToolActiveVersion.enabled,
                (ToolActiveVersion.active_tool_version_id == ToolVersion.id).label("is_active"),
            )
            .select_from(ToolDefinition)
            .join(ToolVersion, ToolVersion.tool_definition_id == ToolDefinition.id)
            .join(ToolExecutionBinding, ToolExecutionBinding.tool_version_id == ToolVersion.id)
            .join(ToolActiveVersion, ToolActiveVersion.tool_definition_id == ToolDefinition.id)
            .where(ToolDefinition.tool_id == tool_id)
            .order_by(ToolVersion.created_at.desc(), ToolVersion.id.desc())
        )
        result = await self._session.execute(stmt)
        return [
            ToolVersionRecord(
                definition=row[0],
                version=row[1],
                binding=row[2],
                enabled=bool(row[3]),
                is_active=bool(row[4]),
            )
            for row in result
        ]

    async def get_tool_mutation_record_for_update(
        self,
        tool_id: str,
    ) -> ToolMutationRecord | None:
        stmt = (
            select(
                ToolDefinition,
                ToolActiveVersion,
                ToolVersion,
            )
            .select_from(ToolDefinition)
            .join(ToolActiveVersion, ToolActiveVersion.tool_definition_id == ToolDefinition.id)
            .join(ToolVersion, ToolVersion.id == ToolActiveVersion.active_tool_version_id)
            .where(ToolDefinition.tool_id == tool_id)
            .limit(1)
            .with_for_update(of=ToolActiveVersion)
        )
        result = await self._session.execute(stmt)
        row = result.one_or_none()
        if row is None:
            return None
        return ToolMutationRecord(
            definition=row[0],
            active_pointer=row[1],
            active_version=row[2],
        )

    async def get_tool_binding_record_for_update(
        self,
        tool_id: str,
    ) -> ToolBindingRecord | None:
        stmt = (
            select(
                ToolDefinition,
                ToolActiveVersion,
                ToolVersion,
                ToolExecutionBinding,
            )
            .select_from(ToolDefinition)
            .join(ToolActiveVersion, ToolActiveVersion.tool_definition_id == ToolDefinition.id)
            .join(ToolVersion, ToolVersion.id == ToolActiveVersion.active_tool_version_id)
            .join(ToolExecutionBinding, ToolExecutionBinding.tool_version_id == ToolVersion.id)
            .where(ToolDefinition.tool_id == tool_id)
            .limit(1)
            .with_for_update(of=ToolActiveVersion)
        )
        result = await self._session.execute(stmt)
        row = result.one_or_none()
        if row is None:
            return None
        return ToolBindingRecord(
            definition=row[0],
            active_pointer=row[1],
            active_version=row[2],
            binding=row[3],
        )

    async def get_tool_version_for_definition(
        self,
        *,
        tool_definition_id: Any,
        version: str,
    ) -> ToolVersion | None:
        stmt = (
            select(ToolVersion)
            .where(
                ToolVersion.tool_definition_id == tool_definition_id,
                ToolVersion.version == version,
            )
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()
