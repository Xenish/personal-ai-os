from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class SupervisorErrorCode(StrEnum):
    SUPERVISOR_ALREADY_RUNNING = "SUPERVISOR_ALREADY_RUNNING"
    SUPERVISOR_NOT_RUNNING = "SUPERVISOR_NOT_RUNNING"
    SUPERVISOR_DISABLED = "SUPERVISOR_DISABLED"
    PROFILE_NOT_FOUND = "PROFILE_NOT_FOUND"
    CREDENTIAL_NOT_FOUND = "CREDENTIAL_NOT_FOUND"
    LAUNCH_CONFIGURATION_INVALID = "LAUNCH_CONFIGURATION_INVALID"
    PROCESS_SPAWN_FAILED = "PROCESS_SPAWN_FAILED"
    PROCESS_START_TIMEOUT = "PROCESS_START_TIMEOUT"
    PROCESS_STOP_TIMEOUT = "PROCESS_STOP_TIMEOUT"
    PROCESS_EXITED_EARLY = "PROCESS_EXITED_EARLY"
    RESTART_LIMIT_REACHED = "RESTART_LIMIT_REACHED"
    IPC_BIND_FAILED = "IPC_BIND_FAILED"
    IPC_PERMISSION_ERROR = "IPC_PERMISSION_ERROR"
    IPC_PROTOCOL_ERROR = "IPC_PROTOCOL_ERROR"
    IPC_REQUEST_TOO_LARGE = "IPC_REQUEST_TOO_LARGE"
    IPC_SOCKET_MISSING = "IPC_SOCKET_MISSING"
    IPC_CONNECTION_REFUSED = "IPC_CONNECTION_REFUSED"
    IPC_CONNECTION_RESET = "IPC_CONNECTION_RESET"
    IPC_TIMEOUT = "IPC_TIMEOUT"
    IPC_UNAVAILABLE = "IPC_UNAVAILABLE"
    SUPERVISOR_LOCKED = "SUPERVISOR_LOCKED"
    STALE_LOCK_ERROR = "STALE_LOCK_ERROR"
    SUPERVISOR_SHUTDOWN = "SUPERVISOR_SHUTDOWN"


class SupervisorError(Exception):
    def __init__(self, *, code: SupervisorErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"

    def to_public_model(self) -> SupervisorErrorPublicModel:
        return SupervisorErrorPublicModel(code=self.code, message=self.message)


class SupervisorErrorPublicModel(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: SupervisorErrorCode
    message: str
