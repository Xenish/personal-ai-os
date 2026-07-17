from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from personal_ai_os.domain.jobs.types import ArtifactRole, JobAttemptState, JobState
from personal_ai_os.domain.workers.types import TrustLevel, WorkerPairingState, WorkerState


class CursorPageResponse(BaseModel):
    next_cursor: str | None = None


class ToolBindingSummaryResponse(BaseModel):
    binding_type: str
    job_type: str
    execution_profile: str | None = None


class ToolSummaryResponse(BaseModel):
    tool_id: str
    name: str
    description: str
    active_version: str
    enabled: bool
    risk_level: str
    execution_location: str
    required_worker_capabilities: list[str]
    required_trust_level: TrustLevel
    binding: ToolBindingSummaryResponse
    created_at: datetime


class ToolListResponse(CursorPageResponse):
    items: list[ToolSummaryResponse]


class ToolDetailResponse(ToolSummaryResponse):
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    permission_scopes: list[str]
    approval_policy: str
    timeout_seconds: int
    resource_limits: dict[str, Any]
    implementation_version: str
    provenance: dict[str, Any]
    deprecation_state: str
    immutable_manifest_hash: str


class ToolVersionResponse(BaseModel):
    tool_id: str
    version: str
    name: str
    description: str
    is_active: bool
    enabled: bool
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    execution_location: str
    required_worker_capabilities: list[str]
    required_trust_level: TrustLevel
    permission_scopes: list[str]
    risk_level: str
    approval_policy: str
    timeout_seconds: int
    resource_limits: dict[str, Any]
    implementation_version: str
    provenance: dict[str, Any]
    deprecation_state: str
    immutable_manifest_hash: str
    binding: ToolBindingSummaryResponse
    created_at: datetime


class ToolVersionListResponse(BaseModel):
    items: list[ToolVersionResponse]


class ToolActivateVersionRequest(BaseModel):
    version: str = Field(min_length=1, max_length=50)


class SkillAllowedToolResponse(BaseModel):
    tool_id: str
    required: bool


class SkillResourceResponse(BaseModel):
    logical_path: str
    resource_kind: str
    content_type: str
    size_bytes: int
    sha256: str
    required: bool
    executable_indicator: bool
    description: str | None = None


class SkillSummaryResponse(BaseModel):
    skill_id: str
    name: str
    description: str
    skill_kind: str
    active_version: str
    enabled: bool
    imported_source_format: str
    deprecation_state: str
    allowed_tool_count: int
    resource_count: int
    created_at: datetime


class SkillListResponse(CursorPageResponse):
    items: list[SkillSummaryResponse]


class SkillDetailResponse(SkillSummaryResponse):
    instructions_text: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    required_capabilities: list[str]
    permission_scopes: dict[str, Any]
    model_hints: dict[str, Any]
    examples: list[dict[str, Any]]
    evaluation_criteria: list[dict[str, Any]]
    compatibility_metadata: dict[str, Any]
    worker_environment_requirements: dict[str, Any]
    provenance: dict[str, Any]
    immutable_package_hash: str
    format_version: str
    allowed_tools: list[SkillAllowedToolResponse]
    resources: list[SkillResourceResponse]


class SkillVersionResponse(BaseModel):
    skill_id: str
    name: str
    description: str
    version: str
    is_active: bool
    enabled: bool
    format_version: str
    skill_kind: str
    instructions_text: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    required_capabilities: list[str]
    permission_scopes: dict[str, Any]
    model_hints: dict[str, Any]
    examples: list[dict[str, Any]]
    evaluation_criteria: list[dict[str, Any]]
    compatibility_metadata: dict[str, Any]
    worker_environment_requirements: dict[str, Any]
    provenance: dict[str, Any]
    imported_source_format: str
    deprecation_state: str
    immutable_package_hash: str
    allowed_tools: list[SkillAllowedToolResponse]
    resources: list[SkillResourceResponse]
    created_at: datetime


class SkillVersionListResponse(BaseModel):
    items: list[SkillVersionResponse]


class WorkerStateSummary(BaseModel):
    pending_approval: int = 0
    online: int = 0
    busy: int = 0
    degraded: int = 0
    offline: int = 0
    draining: int = 0
    disabled: int = 0
    revoked: int = 0


class JobStateSummary(BaseModel):
    created: int = 0
    queued: int = 0
    running: int = 0
    completed_last_24h: int = 0
    failed_last_24h: int = 0


class ArtifactAggregateSummary(BaseModel):
    count: int = 0
    total_size_bytes: int = 0


class RecentFailureResponse(BaseModel):
    job_id: uuid.UUID
    job_type: str
    error_code: str | None = None
    completed_at: datetime


class OperatorSummaryResponse(BaseModel):
    workers: WorkerStateSummary
    jobs: JobStateSummary
    artifacts: ArtifactAggregateSummary
    recent_failures: list[RecentFailureResponse]
    generated_at: datetime


class WorkerPairingCreateResponse(BaseModel):
    pairing_id: uuid.UUID
    pairing_code: str
    expires_at: datetime


class WorkerPairingClaimRequest(BaseModel):
    pairing_code: str = Field(min_length=1, max_length=255)
    display_name: str = Field(min_length=1, max_length=255)
    public_key: str | None = None
    reported_capabilities: list[str] = Field(default_factory=list)
    agent_version: str | None = Field(default=None, max_length=100)


class WorkerPairingClaimResponse(BaseModel):
    pairing_id: uuid.UUID
    bootstrap_secret: str
    status: WorkerPairingState


class WorkerPairingApproveRequest(BaseModel):
    trust_level: TrustLevel
    allowed_job_types: list[str] = Field(default_factory=list)
    approved_capabilities: list[str] = Field(default_factory=list)
    max_concurrent_jobs: int = Field(ge=1, le=32)
    display_name_override: str | None = Field(default=None, min_length=1, max_length=255)


class WorkerPolicyUpdateRequest(BaseModel):
    trust_level: TrustLevel
    allowed_job_types: list[str] = Field(default_factory=list)
    approved_capabilities: list[str] = Field(default_factory=list)
    max_concurrent_jobs: int = Field(ge=1, le=32)


class WorkerPairingStatusResponse(BaseModel):
    pairing_id: uuid.UUID
    status: WorkerPairingState
    worker_id: uuid.UUID | None = None
    worker_credential: str | None = None


class WorkerPairingItemResponse(BaseModel):
    pairing_id: uuid.UUID
    worker_id: uuid.UUID | None = None
    state: WorkerPairingState
    display_name_requested: str | None = None
    display_name_effective: str | None = None
    reported_capabilities: list[str]
    approved_capabilities: list[str]
    allowed_job_types: list[str]
    trust_level: TrustLevel | None = None
    max_concurrent_jobs: int | None = None
    agent_version: str | None = None
    created_at: datetime
    pairing_code_expires_at: datetime
    claimed_at: datetime | None = None
    approved_at: datetime | None = None
    rejected_at: datetime | None = None
    credential_delivered_at: datetime | None = None


class WorkerPairingListResponse(CursorPageResponse):
    items: list[WorkerPairingItemResponse]


class WorkerSummaryResponse(BaseModel):
    worker_id: uuid.UUID
    display_name: str
    state: WorkerState
    trust_level: TrustLevel
    reported_capabilities: list[str]
    approved_capabilities: list[str]
    effective_capabilities: list[str]
    allowed_job_types: list[str]
    max_concurrent_jobs: int
    active_attempt_count: int
    available_execution_slots: int
    last_heartbeat_at: datetime | None = None
    created_at: datetime
    approved_at: datetime | None = None
    agent_version: str | None = None


class WorkerListResponse(CursorPageResponse):
    items: list[WorkerSummaryResponse]


class AttemptSummaryResponse(BaseModel):
    attempt_id: uuid.UUID
    attempt_number: int
    worker_id: uuid.UUID | None = None
    worker_display_name: str | None = None
    state: JobAttemptState
    lease_expires_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    termination_reason: str | None = None
    error_code: str | None = None
    error_message: str | None = None


class ArtifactSummaryResponse(BaseModel):
    artifact_id: uuid.UUID
    job_id: uuid.UUID
    attempt_id: uuid.UUID | None = None
    role: ArtifactRole
    logical_path: str
    content_type: str
    size_bytes: int
    sha256: str
    created_at: datetime


class JobSummaryResponse(BaseModel):
    job_id: uuid.UUID
    job_type: str
    state: JobState
    priority: int
    attempt_count: int
    current_or_last_worker_id: uuid.UUID | None = None
    current_or_last_worker_display_name: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    execution_profile: str | None = None
    failure_summary: dict[str, Any] | None = None


class JobListResponse(CursorPageResponse):
    items: list[JobSummaryResponse]


class JobDetailResponse(BaseModel):
    job_id: uuid.UUID
    job_type: str
    state: JobState
    priority: int
    payload_summary: dict[str, Any]
    result: dict[str, Any] | None = None
    execution_profile: str | None = None
    required_capabilities: list[str]
    required_trust_level: TrustLevel
    max_attempts: int
    available_at: datetime
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    artifacts: list[ArtifactSummaryResponse]
    attempts: list[AttemptSummaryResponse]
    audit_event_ids: list[uuid.UUID]


class AttemptListResponse(CursorPageResponse):
    items: list[AttemptSummaryResponse]


class AuditEventResponse(BaseModel):
    event_id: uuid.UUID
    event_type: str
    actor_type: str | None = None
    actor_id: str | None = None
    resource_type: str | None = None
    resource_id: str | None = None
    metadata: dict[str, Any]
    created_at: datetime


class AuditEventListResponse(CursorPageResponse):
    items: list[AuditEventResponse]
