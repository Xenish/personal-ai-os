from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class WorkerProfileErrorCode(StrEnum):
    PROFILE_NOT_FOUND = "PROFILE_NOT_FOUND"
    DEFAULT_PROFILE_NOT_SET = "DEFAULT_PROFILE_NOT_SET"
    PROFILE_STORE_UNAVAILABLE = "PROFILE_STORE_UNAVAILABLE"
    CREDENTIAL_NOT_FOUND = "CREDENTIAL_NOT_FOUND"
    CREDENTIAL_INVALID = "CREDENTIAL_INVALID"
    INVALID_CORE_URL = "INVALID_CORE_URL"
    INVALID_WORKER_ID = "INVALID_WORKER_ID"
    INVALID_SANDBOX_IMAGE_REFERENCE = "INVALID_SANDBOX_IMAGE_REFERENCE"
    INVALID_WORKSPACE_PATH = "INVALID_WORKSPACE_PATH"
    RUNTIME_ENV_CONFLICT = "RUNTIME_ENV_CONFLICT"
    PROFILE_DELETE_FAILED = "PROFILE_DELETE_FAILED"
    RESET_CONFIRMATION_REQUIRED = "RESET_CONFIRMATION_REQUIRED"
    LEGACY_CONFIG_DETECTED = "LEGACY_CONFIG_DETECTED"


class WorkerProfileError(Exception):
    def __init__(
        self,
        *,
        code: WorkerProfileErrorCode,
        message: str,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"

    def to_public_model(self) -> WorkerProfileErrorPublicModel:
        return WorkerProfileErrorPublicModel(code=self.code, message=self.message)


class WorkerProfileErrorPublicModel(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: WorkerProfileErrorCode
    message: str
