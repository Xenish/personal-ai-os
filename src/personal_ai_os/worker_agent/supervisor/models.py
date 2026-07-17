from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field


class SupervisorState(StrEnum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    RESTARTING = "restarting"
    BACKOFF = "backoff"
    CRASHED = "crashed"
    FAILED = "failed"
    DISABLED = "disabled"


class SupervisorProcessInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    pid: int | None = None
    started_at: str | None = None
    last_exit_at: str | None = None
    last_exit_code: int | None = None
    agent_version: str | None = None
    redacted_command_summary: list[str] = Field(default_factory=list)


class RestartPolicy(BaseModel):
    model_config = ConfigDict(frozen=True)

    initial_delay_seconds: float = Field(default=1.0, ge=0)
    multiplier: float = Field(default=2.0, ge=1)
    maximum_delay_seconds: float = Field(default=60.0, ge=0)
    maximum_consecutive_attempts: int = Field(default=5, ge=0)
    stable_running_reset_window_seconds: float = Field(default=300.0, ge=0)


class RestartAttempt(BaseModel):
    model_config = ConfigDict(frozen=True)

    attempt_number: int
    scheduled_at: str
    delay_seconds: float
    reason: str


class SupervisorConfiguration(BaseModel):
    model_config = ConfigDict(frozen=True)

    profile_id: str | None = None
    startup_grace_period_seconds: float = Field(default=1.0, ge=0)
    graceful_shutdown_timeout_seconds: float = Field(default=15.0, ge=0)
    log_tail_line_limit: int = Field(default=100, ge=1)
    child_log_line_limit: int = Field(default=400, ge=1)
    runtime_directory: str
    socket_path: str
    lock_path: str
    ipc_schema_version: int = Field(default=1, ge=1)
    ipc_max_request_bytes: int = Field(default=8192, ge=1)
    ipc_max_response_bytes: int = Field(default=65536, ge=1)
    restart_policy: RestartPolicy = Field(default_factory=RestartPolicy)


class SupervisorStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    state: SupervisorState
    selected_profile_id: str | None = None
    worker_id: str | None = None
    process: SupervisorProcessInfo = Field(default_factory=SupervisorProcessInfo)
    restart_count: int = 0
    next_restart_at: str | None = None
    last_error_code: str | None = None
    restarts_enabled: bool = True
    recent_events: list[str] = Field(default_factory=list)
    recent_logs: list[str] = Field(default_factory=list)


class SupervisorCommandResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    ok: bool
    state: SupervisorState
    detail: str
    status: SupervisorStatus


class SupervisorHealth(BaseModel):
    model_config = ConfigDict(frozen=True)

    socket_path: str
    lock_path: str
    ipc_schema_version: int
    restarts_enabled: bool
    state: SupervisorState


class SupervisorEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    event_type: str
    observed_at: str
    state: SupervisorState
    detail: str


class IpcCommand(StrEnum):
    STATUS = "status"
    START = "start"
    STOP = "stop"
    RESTART = "restart"
    DISABLE_RESTARTS = "disable_restarts"
    ENABLE_RESTARTS = "enable_restarts"
    SHUTDOWN = "shutdown"


class IpcRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: int
    command: IpcCommand
    profile_id: str | None = None


class IpcResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    ok: bool
    result: dict[str, object] | None = None
    error: dict[str, str] | None = None


class IpcPostResponseHook(Protocol):
    async def __call__(self) -> object: ...


@dataclass(frozen=True, slots=True)
class IpcHandlerResult:
    response: IpcResponse
    after_response: IpcPostResponseHook | None = None


@dataclass(frozen=True, slots=True)
class ChildOutputLine:
    stream_name: str
    line: str


@dataclass(frozen=True, slots=True)
class ChildExitSnapshot:
    return_code: int | None
    exited_at: datetime


@dataclass(slots=True)
class RuntimeState:
    state: SupervisorState = SupervisorState.STOPPED
    selected_profile_id: str | None = None
    worker_id: str | None = None
    pid: int | None = None
    started_at: datetime | None = None
    last_exit_at: datetime | None = None
    last_exit_code: int | None = None
    agent_version: str | None = None
    redacted_command_summary: list[str] = field(default_factory=list)
    restart_count: int = 0
    consecutive_restart_count: int = 0
    next_restart_at: datetime | None = None
    last_error_code: str | None = None
    restarts_enabled: bool = True
