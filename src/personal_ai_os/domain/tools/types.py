from enum import StrEnum


class ToolExecutionLocation(StrEnum):
    WORKER_JOB_SYSTEM = "worker_job_system"


class ToolBindingType(StrEnum):
    ECHO_JOB = "echo_job"
    PYTHON_SCRIPT_DRAFT_ARTIFACT_ENQUEUE = "python_script_draft_artifact_enqueue"


class ToolRiskLevel(StrEnum):
    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"
    CRITICAL = "critical"


class ToolApprovalPolicy(StrEnum):
    NONE = "none"
    OPERATOR_REVIEW = "operator_review"


class ToolDeprecationState(StrEnum):
    ACTIVE = "active"
    DEPRECATED = "deprecated"
    REMOVED = "removed"
