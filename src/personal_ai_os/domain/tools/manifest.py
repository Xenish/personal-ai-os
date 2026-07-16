from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from personal_ai_os.domain.tools.types import (
    ToolApprovalPolicy,
    ToolBindingType,
    ToolDeprecationState,
    ToolExecutionLocation,
    ToolRiskLevel,
)
from personal_ai_os.domain.workers.types import TrustLevel

MAX_SCHEMA_SERIALIZED_BYTES = 64 * 1024
MAX_SCHEMA_NESTING_DEPTH = 8


class ToolProvenance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_type: str = Field(min_length=1, max_length=100)
    source_identifier: str = Field(min_length=1, max_length=255)


class ImmutableExecutionBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    binding_type: ToolBindingType
    job_type: str = Field(min_length=1, max_length=100)
    execution_profile: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def validate_binding_contract(self) -> ImmutableExecutionBinding:
        if self.binding_type is ToolBindingType.ECHO_JOB:
            if self.job_type != "echo" or self.execution_profile is not None:
                raise ValueError(
                    "echo_job binding must target job_type echo without execution_profile"
                )
        elif self.binding_type is ToolBindingType.PYTHON_SCRIPT_DRAFT_ARTIFACT_ENQUEUE:
            if self.job_type != "python_script":
                raise ValueError("python_script binding must target job_type python_script")
            if self.execution_profile != "python-safe-offline-v1":
                raise ValueError(
                    "python_script binding must target execution_profile python-safe-offline-v1"
                )
        return self


class ToolManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool_id: str = Field(min_length=1, max_length=100)
    version: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=255)
    description: str = Field(min_length=1)
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    execution_location: ToolExecutionLocation
    required_worker_capabilities: list[str] = Field(default_factory=list)
    required_trust_level: TrustLevel
    permission_scopes: list[str] = Field(default_factory=list)
    risk_level: ToolRiskLevel
    approval_policy: ToolApprovalPolicy
    timeout_seconds: int = Field(ge=1, le=3600)
    resource_limits: dict[str, Any] = Field(default_factory=dict)
    implementation_version: str = Field(min_length=1, max_length=100)
    provenance: ToolProvenance
    deprecation_state: ToolDeprecationState
    execution_binding: ImmutableExecutionBinding

    @field_validator("input_schema", "output_schema")
    @classmethod
    def validate_schema_field(cls, value: dict[str, Any]) -> dict[str, Any]:
        validate_json_schema_metadata(value)
        return value

    @field_validator("required_worker_capabilities", "permission_scopes")
    @classmethod
    def validate_string_list(cls, value: list[str]) -> list[str]:
        if any(not item.strip() for item in value):
            raise ValueError("list values must be non-empty strings")
        return value

    @field_validator("resource_limits")
    @classmethod
    def validate_resource_limits(cls, value: dict[str, Any]) -> dict[str, Any]:
        _assert_json_compatible(value)
        return value


@dataclass(frozen=True)
class ToolIdentity:
    tool_id: str


@dataclass(frozen=True)
class ImmutableToolVersion:
    manifest: ToolManifest
    immutable_manifest_hash: str


@dataclass(frozen=True)
class ActiveToolVersionPointer:
    tool_id: str
    active_version: str
    enabled: bool


def validate_json_schema_metadata(schema: dict[str, Any]) -> None:
    if not isinstance(schema, dict):
        raise ValueError("JSON Schema metadata must be an object")
    _assert_json_compatible(schema)
    serialized = json.dumps(schema, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if len(serialized.encode("utf-8")) > MAX_SCHEMA_SERIALIZED_BYTES:
        raise ValueError("JSON Schema metadata exceeds the supported size limit")
    if _schema_depth(schema) > MAX_SCHEMA_NESTING_DEPTH:
        raise ValueError("JSON Schema metadata exceeds the supported nesting depth")
    if schema.get("type") is not None and not isinstance(schema["type"], (str, list)):
        raise ValueError("JSON Schema type must be a string or string array")
    _reject_external_schema_references(schema)


def canonicalize_tool_manifest(manifest: ToolManifest) -> str:
    payload = manifest.model_dump(mode="json")
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )


def hash_tool_manifest(manifest: ToolManifest) -> str:
    canonical = canonicalize_tool_manifest(manifest)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _assert_json_compatible(value: Any) -> None:
    try:
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("value must be JSON-compatible") from exc


def _schema_depth(value: Any, *, current_depth: int = 1) -> int:
    if isinstance(value, dict):
        if not value:
            return current_depth
        return max(_schema_depth(item, current_depth=current_depth + 1) for item in value.values())
    if isinstance(value, list):
        if not value:
            return current_depth
        return max(_schema_depth(item, current_depth=current_depth + 1) for item in value)
    return current_depth


def _reject_external_schema_references(value: Any) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "$ref" and isinstance(item, str):
                if not item.startswith("#"):
                    raise ValueError("remote or external JSON Schema references are not supported")
            _reject_external_schema_references(item)
        return
    if isinstance(value, list):
        for item in value:
            _reject_external_schema_references(item)
