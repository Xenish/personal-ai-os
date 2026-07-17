from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import NewType

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

WorkerProfileId = NewType("WorkerProfileId", str)

_DIGEST_PREFIX = "@sha256:"


class LegacyConfigFileType(StrEnum):
    MISSING = "missing"
    FILE = "file"
    SYMLINK = "symlink"
    DIRECTORY = "directory"
    OTHER = "other"


class WorkerRuntimeConfiguration(BaseModel):
    model_config = ConfigDict(frozen=True)

    sandbox_image_reference: str | None = None
    sandbox_workspace_root: str | None = None
    worker_heartbeat_interval_seconds: int | None = Field(default=None, ge=1)
    worker_claim_min_interval_seconds: float | None = Field(default=None, ge=0)
    worker_claim_max_interval_seconds: float | None = Field(default=None, ge=0)
    job_lease_seconds: int | None = Field(default=None, ge=1)
    job_lease_renew_interval_seconds: int | None = Field(default=None, ge=0)

    @field_validator("sandbox_image_reference")
    @classmethod
    def validate_sandbox_image_reference(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped or _DIGEST_PREFIX not in stripped:
            raise ValueError("sandbox image reference must be digest pinned")
        name_part, _, digest_part = stripped.partition(_DIGEST_PREFIX)
        if not name_part or len(digest_part) != 64:
            raise ValueError("sandbox image reference must be digest pinned")
        if any(character not in "0123456789abcdef" for character in digest_part):
            raise ValueError("sandbox image reference digest must be lowercase hex")
        last_path_segment = name_part.rsplit("/", maxsplit=1)[-1]
        if ":" in last_path_segment:
            raise ValueError("sandbox image reference must not use mutable tags")
        return stripped

    @field_validator("sandbox_workspace_root")
    @classmethod
    def normalize_workspace_root(cls, value: str | None) -> str | None:
        if value is None:
            return None
        path = Path(value).expanduser()
        if any(part == ".." for part in path.parts):
            raise ValueError("workspace path must not contain traversal segments")
        return str(path.resolve(strict=False))

    @model_validator(mode="after")
    def validate_intervals(self) -> WorkerRuntimeConfiguration:
        if (
            self.worker_claim_min_interval_seconds is not None
            and self.worker_claim_max_interval_seconds is not None
            and self.worker_claim_min_interval_seconds > self.worker_claim_max_interval_seconds
        ):
            raise ValueError("worker claim minimum interval must be <= maximum interval")
        if (
            self.job_lease_seconds is not None
            and self.job_lease_renew_interval_seconds is not None
            and self.job_lease_renew_interval_seconds >= self.job_lease_seconds
        ):
            raise ValueError("job lease renew interval must be less than job lease seconds")
        return self


class WorkerProfileSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    profile_id: str
    core_url: str
    worker_id: str
    display_name: str | None = None
    agent_version: str | None = None
    saved_at: str
    credential_store_backend: str
    legacy_configuration_detected: bool
    is_default: bool


class StoredWorkerProfile(BaseModel):
    model_config = ConfigDict(frozen=True)

    profile_id: str
    core_url: str
    worker_id: str
    display_name: str | None = None
    agent_version: str | None = None
    saved_at: str
    credential_store_backend: str
    legacy_configuration_detected: bool
    is_default: bool
    runtime_configuration: WorkerRuntimeConfiguration | None = None


class ProfileStoreHealth(BaseModel):
    model_config = ConfigDict(frozen=True)

    credential_store_backend: str
    credential_store_status: str
    default_profile_id: str | None = None
    metadata_store_present: bool


class ProfileResetResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    deleted_profile_id: str | None = None
    cleared_default_profile: bool
    core_worker_revoke_required: bool
    short_summary: str


class LegacyEnvConfigurationStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    detected: bool
    file_type: LegacyConfigFileType
    migration_available: bool
    security_warning: str | None = None
    location_hint: str = "~/.config/personal-ai-os/m5-staging-worker.env"


@dataclass(frozen=True, slots=True)
class RuntimeLaunchConfiguration:
    selected_profile_id: str
    command: tuple[str, ...]
    cwd: str
    redacted_environment: dict[str, str]
    graceful_shutdown_timeout_seconds: int
    restart_eligible: bool
    restart_reason: str
    _private_subprocess_environment: dict[str, str] = field(repr=False)

    @property
    def private_subprocess_environment(self) -> dict[str, str]:
        return dict(self._private_subprocess_environment)

    def to_redacted_dict(self) -> dict[str, object]:
        return {
            "selected_profile_id": self.selected_profile_id,
            "command": list(self.command),
            "cwd": self.cwd,
            "redacted_environment": dict(self.redacted_environment),
            "graceful_shutdown_timeout_seconds": self.graceful_shutdown_timeout_seconds,
            "restart_eligible": self.restart_eligible,
            "restart_reason": self.restart_reason,
        }
