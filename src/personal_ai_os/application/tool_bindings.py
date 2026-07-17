from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from personal_ai_os.application.errors import CodedConflictError
from personal_ai_os.application.python_jobs import PYTHON_SCRIPT_EXECUTION_PROFILE
from personal_ai_os.domain.tools.types import ToolBindingType, ToolExecutionLocation
from personal_ai_os.persistence.repositories.tool_registry import (
    ToolBindingRecord,
    ToolRegistryRepository,
)

TOOL_DISABLED_ERROR_CODE = "TOOL_DISABLED"
TOOL_BINDING_UNAVAILABLE_ERROR_CODE = "TOOL_BINDING_UNAVAILABLE"
TOOL_BINDING_MISMATCH_ERROR_CODE = "TOOL_BINDING_MISMATCH"


@dataclass(frozen=True)
class NativeToolBinding:
    tool_id: str
    active_version: str
    immutable_manifest_hash: str
    binding_type: ToolBindingType
    job_type: str
    execution_profile: str | None
    execution_location: ToolExecutionLocation


class NativeToolBindingResolver:
    def __init__(self, session: AsyncSession) -> None:
        self._repository = ToolRegistryRepository(session)

    async def require_echo_create_binding(self) -> NativeToolBinding:
        return await self._require_binding(
            tool_id="echo",
            expected_binding_type=ToolBindingType.ECHO_JOB,
            expected_job_type="echo",
            expected_execution_profile=None,
        )

    async def require_python_script_binding(self) -> NativeToolBinding:
        return await self._require_binding(
            tool_id="python_script",
            expected_binding_type=ToolBindingType.PYTHON_SCRIPT_DRAFT_ARTIFACT_ENQUEUE,
            expected_job_type="python_script",
            expected_execution_profile=PYTHON_SCRIPT_EXECUTION_PROFILE,
        )

    async def _require_binding(
        self,
        *,
        tool_id: str,
        expected_binding_type: ToolBindingType,
        expected_job_type: str,
        expected_execution_profile: str | None,
    ) -> NativeToolBinding:
        record = await self._repository.get_tool_binding_record_for_update(tool_id)
        if record is None:
            raise CodedConflictError(
                TOOL_BINDING_UNAVAILABLE_ERROR_CODE,
                f"{tool_id} tool binding is unavailable",
            )
        if not record.active_pointer.enabled:
            raise CodedConflictError(
                TOOL_DISABLED_ERROR_CODE,
                f"{tool_id} tool is disabled",
            )
        self._ensure_binding_matches(
            record=record,
            expected_binding_type=expected_binding_type,
            expected_job_type=expected_job_type,
            expected_execution_profile=expected_execution_profile,
        )
        return NativeToolBinding(
            tool_id=record.definition.tool_id,
            active_version=record.active_version.version,
            immutable_manifest_hash=record.active_version.immutable_manifest_hash,
            binding_type=record.binding.binding_type,
            job_type=record.binding.job_type,
            execution_profile=record.binding.execution_profile,
            execution_location=record.active_version.execution_location,
        )

    @staticmethod
    def _ensure_binding_matches(
        *,
        record: ToolBindingRecord,
        expected_binding_type: ToolBindingType,
        expected_job_type: str,
        expected_execution_profile: str | None,
    ) -> None:
        if (
            record.active_version.execution_location is not ToolExecutionLocation.WORKER_JOB_SYSTEM
            or record.binding.binding_type is not expected_binding_type
            or record.binding.job_type != expected_job_type
            or record.binding.execution_profile != expected_execution_profile
        ):
            raise CodedConflictError(
                TOOL_BINDING_MISMATCH_ERROR_CODE,
                f"{record.definition.tool_id} tool binding does not match the native contract",
            )
