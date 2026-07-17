from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field

from personal_ai_os.worker.sandbox import SANDBOX_PROFILE_PYTHON_SAFE_OFFLINE_V1

PYTHON_SCRIPT_JOB_TYPE = "python_script"
PYTHON_SCRIPT_SCHEMA_VERSION = 1
PYTHON_SCRIPT_EXECUTION_PROFILE = SANDBOX_PROFILE_PYTHON_SAFE_OFFLINE_V1
PYTHON_SCRIPT_REQUIRED_CAPABILITIES = ["docker", "python_script_v1"]
PYTHON_SCRIPT_REQUIRED_TRUST_LEVEL = "standard"
PYTHON_SCRIPT_NORMALIZED_LOGICAL_PATH = "main.py"
PYTHON_SCRIPT_CONTAINER_PATH = "/job/input/main.py"
PYTHON_SCRIPT_INTERPRETER_PATH = "/usr/local/bin/python3"

PythonScriptTerminationReason = Literal[
    "completed",
    "non_zero_exit",
    "timeout",
    "cancelled",
    "docker_unavailable",
    "image_unavailable",
    "resource_limit",
    "internal_error",
]


class PythonScriptJobPayload(BaseModel):
    schema_version: int = Field(default=PYTHON_SCRIPT_SCHEMA_VERSION)
    script_artifact_id: uuid.UUID
    arguments: list[str] = Field(default_factory=list)


class PythonScriptExecutionResult(BaseModel):
    schema_version: int = Field(default=PYTHON_SCRIPT_SCHEMA_VERSION)
    execution_profile: str = Field(default=SANDBOX_PROFILE_PYTHON_SAFE_OFFLINE_V1)
    exit_code: int | None
    termination_reason: PythonScriptTerminationReason
    duration_ms: int = Field(ge=0)
    stdout_preview: str
    stderr_preview: str
    stdout_truncated: bool
    stderr_truncated: bool
    artifact_ids: list[uuid.UUID] = Field(default_factory=list)
