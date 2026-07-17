from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from personal_ai_os.domain.skills.types import (
    ImportedSourceFormat,
    ResourceKind,
    RuntimeFamily,
    SkillDeprecationState,
    SkillKind,
    SystemImpactFlag,
)
from personal_ai_os.domain.tools.manifest import validate_json_schema_metadata

SKILL_PACKAGE_FORMAT_VERSION = "skill-package-spec-v1"
_TOOL_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,99}$")
_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/ -]{0,254}$")
_SECRET_CAPABILITY_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,99}$")
_DOMAIN_PATTERN = re.compile(r"^(?=.{1,253}$)(?!-)(?:[A-Za-z0-9-]{1,63}\.)+[A-Za-z]{2,63}$")
_PATH_SCOPE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9/_-]*(?:/\*\*)?$")


class SkillProvenance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_type: str = Field(min_length=1, max_length=100)
    source_identifier: str = Field(min_length=1, max_length=255)
    source_uri: str | None = Field(default=None, max_length=2048)


class ModelHints(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preferred_model_families: list[str] = Field(default_factory=list)
    reasoning_style: str | None = Field(default=None, max_length=100)
    context_tier: str | None = Field(default=None, max_length=100)

    @field_validator("preferred_model_families")
    @classmethod
    def validate_model_families(cls, value: list[str]) -> list[str]:
        return _validate_string_list(value, field_name="preferred_model_families", max_length=100)


class SkillExample(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1)
    input_payload: dict[str, Any] = Field(default_factory=dict)
    expected_output: dict[str, Any] = Field(default_factory=dict)

    @field_validator("input_payload", "expected_output")
    @classmethod
    def validate_payloads(cls, value: dict[str, Any]) -> dict[str, Any]:
        _assert_json_compatible(value)
        return value


class EvaluationCriterion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    criterion_id: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1)
    required: bool = True


class WorkerEnvironmentRequirements(BaseModel):
    model_config = ConfigDict(extra="forbid")

    required_runtime_families: list[RuntimeFamily] = Field(default_factory=list)
    minimum_python_version: str | None = Field(default=None, max_length=20)
    docker_required: bool = False
    required_registered_worker_capabilities: list[str] = Field(default_factory=list)
    optional_system_packages: list[str] = Field(default_factory=list)
    minimum_memory_mb: int | None = Field(default=None, ge=1)
    minimum_disk_mb: int | None = Field(default=None, ge=1)
    supported_operating_systems: list[str] = Field(default_factory=list)
    architecture_constraints: list[str] = Field(default_factory=list)
    gpu_requirements: str | None = Field(default=None, max_length=255)

    @field_validator(
        "required_registered_worker_capabilities",
        "optional_system_packages",
        "supported_operating_systems",
        "architecture_constraints",
    )
    @classmethod
    def validate_string_lists(cls, value: list[str], info: Any) -> list[str]:
        return _validate_string_list(value, field_name=info.field_name, max_length=100)


class CompatibilityMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    supported_model_families: list[str] = Field(default_factory=list)
    minimum_core_version: str | None = Field(default=None, max_length=50)
    worker_environment: WorkerEnvironmentRequirements = Field(
        default_factory=WorkerEnvironmentRequirements
    )

    @field_validator("supported_model_families")
    @classmethod
    def validate_supported_model_families(cls, value: list[str]) -> list[str]:
        return _validate_string_list(value, field_name="supported_model_families", max_length=100)


class FilesystemScopeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: str = Field(min_length=1, max_length=255)

    @field_validator("scope")
    @classmethod
    def validate_scope(cls, value: str) -> str:
        normalized = _normalize_relative_scope(value)
        if normalized.startswith("home/") and normalized.endswith("/**"):
            raise ValueError("wildcard home directory access is unsupported")
        return normalized


class ArtifactAccessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    read: bool = False
    write: bool = False


class PermissionScopes(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filesystem_read_scopes: list[FilesystemScopeRequest] = Field(default_factory=list)
    filesystem_write_scopes: list[FilesystemScopeRequest] = Field(default_factory=list)
    network_domain_scopes: list[str] = Field(default_factory=list)
    registered_tool_ids: list[str] = Field(default_factory=list)
    artifact_access: ArtifactAccessRequest = Field(default_factory=ArtifactAccessRequest)
    secret_references: list[str] = Field(default_factory=list)
    worker_capability_requirements: list[str] = Field(default_factory=list)
    system_impact_flags: list[SystemImpactFlag] = Field(default_factory=list)

    @field_validator("network_domain_scopes")
    @classmethod
    def validate_network_domains(cls, value: list[str]) -> list[str]:
        normalized_domains: list[str] = []
        for item in value:
            domain = item.strip().lower()
            if domain in {"*", "all", "any"}:
                raise ValueError("unrestricted network access is unsupported in V1")
            if not _DOMAIN_PATTERN.fullmatch(domain):
                raise ValueError("network domains must be explicit hostnames")
            normalized_domains.append(domain)
        return normalized_domains

    @field_validator("registered_tool_ids")
    @classmethod
    def validate_registered_tools(cls, value: list[str]) -> list[str]:
        return _validate_tool_ids(value)

    @field_validator("secret_references", "worker_capability_requirements")
    @classmethod
    def validate_security_identifiers(cls, value: list[str], info: Any) -> list[str]:
        normalized: list[str] = []
        for item in value:
            stripped = item.strip()
            if not stripped:
                raise ValueError(f"{info.field_name} values must be non-empty strings")
            if not _SECRET_CAPABILITY_PATTERN.fullmatch(stripped):
                raise ValueError(f"{info.field_name} values must use named capabilities only")
            normalized.append(stripped)
        return normalized


class ResourceDescriptor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    logical_path: str = Field(min_length=1, max_length=1024)
    content_type: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    resource_kind: ResourceKind
    executable_indicator: bool = False
    required: bool = True
    description: str | None = Field(default=None, max_length=500)

    @field_validator("logical_path")
    @classmethod
    def validate_logical_path(cls, value: str) -> str:
        return normalize_logical_path(value)


class SkillManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    skill_id: str = Field(min_length=1, max_length=100)
    version: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=255)
    description: str = Field(min_length=1)
    skill_kind: SkillKind
    instructions_path: str = Field(min_length=1, max_length=255)
    input_schema: dict[str, Any] = Field(default_factory=dict)
    output_schema: dict[str, Any] = Field(default_factory=dict)
    allowed_tools: list[str] = Field(default_factory=list)
    required_capabilities: list[str] = Field(default_factory=list)
    permission_scopes: PermissionScopes = Field(default_factory=PermissionScopes)
    model_hints: ModelHints = Field(default_factory=ModelHints)
    examples: list[SkillExample] = Field(default_factory=list)
    bundled_resources: list[ResourceDescriptor] = Field(default_factory=list)
    evaluation_criteria: list[EvaluationCriterion] = Field(default_factory=list)
    compatibility_metadata: CompatibilityMetadata = Field(default_factory=CompatibilityMetadata)
    provenance: SkillProvenance
    imported_source_format: ImportedSourceFormat = ImportedSourceFormat.NATIVE_V1
    deprecation_state: SkillDeprecationState = SkillDeprecationState.ACTIVE
    immutable_package_hash: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    format_version: str = Field(default=SKILL_PACKAGE_FORMAT_VERSION)

    @field_validator("skill_id")
    @classmethod
    def validate_skill_id(cls, value: str) -> str:
        if not _TOOL_ID_PATTERN.fullmatch(value):
            raise ValueError("skill_id must use lowercase stable identifiers")
        return value

    @field_validator("instructions_path")
    @classmethod
    def validate_instructions_path(cls, value: str) -> str:
        normalized = normalize_logical_path(value)
        if normalized != "SKILL.md":
            raise ValueError("instructions_path must be the canonical root SKILL.md")
        return normalized

    @field_validator("input_schema", "output_schema")
    @classmethod
    def validate_schema_fields(cls, value: dict[str, Any]) -> dict[str, Any]:
        validate_json_schema_metadata(value)
        return value

    @field_validator("allowed_tools")
    @classmethod
    def validate_allowed_tools(cls, value: list[str]) -> list[str]:
        return _validate_tool_ids(value)

    @field_validator("required_capabilities")
    @classmethod
    def validate_required_capabilities(cls, value: list[str]) -> list[str]:
        return _validate_string_list(value, field_name="required_capabilities", max_length=100)

    @field_validator("format_version")
    @classmethod
    def validate_format_version(cls, value: str) -> str:
        if value != SKILL_PACKAGE_FORMAT_VERSION:
            raise ValueError(f"format_version must be {SKILL_PACKAGE_FORMAT_VERSION}")
        return value

    @model_validator(mode="after")
    def validate_permission_alignment(self) -> SkillManifest:
        if self.skill_kind is SkillKind.INSTRUCTION_ONLY and self.allowed_tools:
            raise ValueError("instruction_only skills cannot declare allowed tools")
        if (
            self.skill_kind is SkillKind.INSTRUCTION_ONLY
            and self.permission_scopes.registered_tool_ids
        ):
            raise ValueError("instruction_only skills cannot request registered tools")
        if (
            self.skill_kind is SkillKind.WORKFLOW
            and self.input_schema == {}
            and self.output_schema == {}
        ):
            return self
        if set(self.allowed_tools) != set(self.permission_scopes.registered_tool_ids):
            raise ValueError("allowed_tools must match permission_scopes.registered_tool_ids")
        return self


def canonicalize_skill_manifest(manifest: SkillManifest) -> str:
    payload = _manifest_payload(manifest)
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )


def hash_skill_manifest(manifest: SkillManifest) -> str:
    canonical = canonicalize_skill_manifest(manifest)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def normalize_logical_path(value: str) -> str:
    normalized = value.replace("\\", "/").strip("/")
    if not normalized:
        raise ValueError("logical paths must be non-empty")
    parts = normalized.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError("logical paths must be normalized relative paths")
    if any(part.startswith(".") for part in parts):
        raise ValueError("hidden paths are not allowed")
    return "/".join(parts)


def _manifest_payload(manifest: SkillManifest) -> dict[str, Any]:
    return manifest.model_dump(mode="json", exclude={"immutable_package_hash"})


def _assert_json_compatible(value: Any) -> None:
    try:
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("value must be JSON-compatible") from exc


def _normalize_relative_scope(value: str) -> str:
    normalized = value.replace("\\", "/").strip()
    if normalized.startswith("/") or normalized.startswith("~"):
        raise ValueError("filesystem scopes must be relative logical scopes")
    if ".." in normalized.split("/"):
        raise ValueError("filesystem scopes cannot traverse parent directories")
    if normalized in {"*", "**"}:
        raise ValueError("broad wildcard filesystem scopes are unsupported")
    if not _PATH_SCOPE_PATTERN.fullmatch(normalized):
        raise ValueError("filesystem scopes must be normalized relative scopes")
    return normalized.rstrip("/")


def _validate_tool_ids(value: list[str]) -> list[str]:
    normalized: list[str] = []
    for item in value:
        stripped = item.strip()
        if not _TOOL_ID_PATTERN.fullmatch(stripped):
            raise ValueError("tool references must use stable internal tool_id values only")
        normalized.append(stripped)
    return normalized


def _validate_string_list(value: list[str], *, field_name: str, max_length: int) -> list[str]:
    normalized: list[str] = []
    for item in value:
        stripped = item.strip()
        if not stripped:
            raise ValueError(f"{field_name} values must be non-empty strings")
        if len(stripped) > max_length:
            raise ValueError(f"{field_name} values must be at most {max_length} characters")
        if not _IDENTIFIER_PATTERN.fullmatch(stripped):
            raise ValueError(f"{field_name} contains unsupported characters")
        normalized.append(stripped)
    return normalized
