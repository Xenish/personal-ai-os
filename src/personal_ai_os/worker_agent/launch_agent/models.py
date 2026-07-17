from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class LaunchAgentRuntimeState(StrEnum):
    NOT_INSTALLED = "not_installed"
    INSTALLED_NOT_LOADED = "installed_not_loaded"
    LOADED_STOPPED = "loaded_stopped"
    RUNNING = "running"
    DEGRADED = "degraded"
    INVALID_CONFIGURATION = "invalid_configuration"
    PERMISSION_ERROR = "permission_error"
    UNAVAILABLE = "unavailable"


class LaunchctlResultCategory(StrEnum):
    SUCCESS = "success"
    ALREADY_LOADED = "already_loaded"
    NOT_LOADED = "not_loaded"
    SERVICE_NOT_FOUND = "service_not_found"
    SERVICE_DISABLED = "service_disabled"
    IO_ERROR = "io_error"
    PERMISSION_ERROR = "permission_error"
    TIMEOUT = "timeout"
    GENERIC_FAILURE = "generic_failure"


class LaunchAgentConfiguration(BaseModel):
    model_config = ConfigDict(frozen=True)

    label: str
    plist_path: str
    profile_id: str
    working_directory: str
    stdout_log_path: str
    stderr_log_path: str
    runtime_directory: str
    socket_path: str
    lock_path: str
    program_arguments: list[str]
    environment_variables: dict[str, str] = Field(default_factory=dict)
    graceful_shutdown_timeout_seconds: int = Field(default=15, ge=0)
    launch_at_login: bool
    keep_alive_successful_exit: bool
    throttle_interval_seconds: int = Field(ge=0)
    schema_version: int = Field(default=1, ge=1)


class LaunchAgentInstallation(BaseModel):
    model_config = ConfigDict(frozen=True)

    installed: bool
    loaded: bool
    started: bool
    configuration: LaunchAgentConfiguration


class LaunchAgentValidationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    ok: bool
    errors: list[str] = Field(default_factory=list)
    configuration: LaunchAgentConfiguration | None = None


class LaunchctlCommandResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    ok: bool
    command: list[str]
    operation: str = ""
    target: str = ""
    category: LaunchctlResultCategory = LaunchctlResultCategory.SUCCESS
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False


class LaunchAgentStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    runtime_state: LaunchAgentRuntimeState
    label: str
    plist_present: bool
    loaded: bool
    supervisor_pid: int | None = None
    selected_profile_id: str | None = None
    config_version: int | None = None
    last_validation_errors: list[str] = Field(default_factory=list)


class LaunchAgentOperationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    ok: bool
    detail: str
    status: LaunchAgentStatus


class LaunchctlServiceState(BaseModel):
    model_config = ConfigDict(frozen=True)

    loaded: bool
    pid: int | None = None
    last_exit_code: int | None = None
    raw_state: str | None = None
