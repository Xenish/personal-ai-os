from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class DiagnosticStatus(StrEnum):
    INSTALLED = "installed"
    MISSING = "missing"
    INCOMPATIBLE = "incompatible"
    UNAVAILABLE = "unavailable"
    OPTIONAL = "optional"
    APPROVAL_REQUIRED = "approval_required"
    UNKNOWN = "unknown"
    ERROR = "error"


class DiagnosticSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    BLOCKING = "blocking"


class DiagnosticCheckResult(BaseModel):
    check_id: str
    category: str
    display_name: str
    status: DiagnosticStatus
    severity: DiagnosticSeverity
    required: bool
    user_facing_status: str
    short_summary: str
    observed_value: Any | None = None
    expected_value: Any | None = None
    version: str | None = None
    detector_version: str
    checked_at: datetime
    remediation_code: str | None = None
    remediation_hint: str | None = None
    capability_ids: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class DiagnosticSnapshot(BaseModel):
    schema_version: int
    generated_at: datetime
    worker_agent_version: str
    operating_system: str
    architecture: str
    diagnostics: list[DiagnosticCheckResult]
    detected_capabilities: list[str]
    blocking_check_ids: list[str]
    warnings: list[str]
    redaction_applied: bool
