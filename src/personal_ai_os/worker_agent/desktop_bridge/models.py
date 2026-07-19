from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from personal_ai_os.worker_agent.diagnostics.models import DiagnosticCheckResult


class DesktopOverallState(StrEnum):
    HEALTHY = "healthy"
    BUSY = "busy"
    DEGRADED = "degraded"
    STOPPED = "stopped"
    MAINTENANCE = "maintenance"
    PAIRING_REQUIRED = "pairing_required"
    PROFILE_SELECTION_REQUIRED = "profile_selection_required"
    UNREACHABLE = "unreachable"


class DesktopMaintenanceReason(StrEnum):
    DRAINING = "draining"
    UPDATING = "updating"
    MIGRATION = "migration"
    REPAIR = "repair"
    UNKNOWN = "unknown"


class DesktopComponentState(StrEnum):
    CONNECTED = "connected"
    DEGRADED = "degraded"
    RUNNING = "running"
    STOPPED = "stopped"
    UNAVAILABLE = "unavailable"
    PAIRING_REQUIRED = "pairing_required"
    PROFILE_SELECTION_REQUIRED = "profile_selection_required"
    ONLINE = "online"
    OFFLINE = "offline"
    BUSY = "busy"
    DRAINING = "draining"


class HeartbeatFreshness(StrEnum):
    FRESH = "fresh"
    STALE = "stale"
    UNKNOWN = "unknown"


class BridgeIssueSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class BridgeIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    component: str
    code: str
    message: str
    severity: BridgeIssueSeverity


class DesktopProfileSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    profile_id: str
    display_name: str | None = None
    core_url: str
    worker_id: str
    credential_store_backend: str
    agent_version: str | None = None
    saved_at: str
    runtime_configuration: dict[str, object] = Field(default_factory=dict)


class DesktopProfileListItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    profile_id: str
    display_name: str | None = None
    worker_id: str
    core_url: str
    is_default: bool
    saved_at: str
    credential_store_backend: str


class DesktopLaunchAgentStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    state: DesktopComponentState
    loaded: bool
    selected_profile_id: str | None = None
    supervisor_pid: int | None = None
    config_version: int | None = None
    validation_errors: list[str] = Field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None


class DesktopSupervisorProcessInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    pid: int | None = None
    started_at: str | None = None
    last_exit_at: str | None = None
    last_exit_code: int | None = None
    agent_version: str | None = None
    restart_count: int = 0
    next_restart_at: str | None = None


class DesktopSupervisorStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    state: DesktopComponentState
    selected_profile_id: str | None = None
    worker_id: str | None = None
    process: DesktopSupervisorProcessInfo = Field(default_factory=DesktopSupervisorProcessInfo)
    last_error_code: str | None = None
    recent_events: list[str] = Field(default_factory=list)
    recent_logs: list[str] = Field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None


class DesktopCoreStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    state: DesktopComponentState
    checked_at: str
    checked_url: str
    error_code: str | None = None
    error_message: str | None = None


class DesktopHeartbeatStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    last_successful_heartbeat_at: str | None = None
    age_seconds: int | None = None
    freshness: HeartbeatFreshness = HeartbeatFreshness.UNKNOWN


class DesktopWorkerStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    state: DesktopComponentState
    worker_id: str | None = None
    display_name: str | None = None
    approved_capabilities: list[str] = Field(default_factory=list)
    effective_capabilities: list[str] = Field(default_factory=list)
    allowed_job_types: list[str] = Field(default_factory=list)
    max_concurrent_jobs: int | None = None
    last_heartbeat_at: str | None = None
    heartbeat: DesktopHeartbeatStatus = Field(default_factory=DesktopHeartbeatStatus)
    error_code: str | None = None
    error_message: str | None = None


class DesktopAggregateStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: int = 1
    bridge_version: str = "1.0.0"
    overall_state: DesktopOverallState
    maintenance_reason: DesktopMaintenanceReason | None = None
    profile: DesktopProfileSummary | None = None
    launch_agent: DesktopLaunchAgentStatus
    supervisor: DesktopSupervisorStatus
    worker: DesktopWorkerStatus
    core: DesktopCoreStatus
    diagnostics: list[DiagnosticCheckResult] = Field(default_factory=list)
    errors: list[BridgeIssue] = Field(default_factory=list)
    warnings: list[BridgeIssue] = Field(default_factory=list)
    generated_at: datetime


class DesktopLifecycleOperation(StrEnum):
    START = "start"
    STOP = "stop"
    RESTART = "restart"
    REFRESH = "refresh"
    RUN_DIAGNOSTICS = "run_diagnostics"


class DesktopLifecycleResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    operation: DesktopLifecycleOperation
    ok: bool
    detail: str
    status: DesktopAggregateStatus | None = None
    errors: list[BridgeIssue] = Field(default_factory=list)
