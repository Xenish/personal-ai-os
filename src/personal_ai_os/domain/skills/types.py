from enum import StrEnum


class SkillKind(StrEnum):
    INSTRUCTION_ONLY = "instruction_only"
    EXECUTABLE_GUIDANCE = "executable_guidance"
    WORKFLOW = "workflow"


class SkillDeprecationState(StrEnum):
    ACTIVE = "active"
    DEPRECATED = "deprecated"
    REMOVED = "removed"


class ImportedSourceFormat(StrEnum):
    NATIVE_V1 = "native_v1"
    UNKNOWN_EXTERNAL = "unknown_external"


class ResourceKind(StrEnum):
    INSTRUCTION = "instruction"
    REFERENCE = "reference"
    TEMPLATE = "template"
    EXAMPLE = "example"
    SCRIPT = "script"
    TEST_FIXTURE = "test_fixture"
    SCHEMA = "schema"


class RuntimeFamily(StrEnum):
    PYTHON = "python"
    NODE = "node"
    DOCKER = "docker"
    SHELL = "shell"
    HTTP = "http"


class SystemImpactFlag(StrEnum):
    DESTRUCTIVE_OPERATION = "destructive_operation"
    EXTERNAL_COMMUNICATION = "external_communication"
    PRODUCTION_STATE_CHANGE = "production_state_change"
    SENSITIVE_DATA_ACCESS = "sensitive_data_access"


class ValidationSeverity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


class ValidationCategory(StrEnum):
    STRUCTURE = "structure"
    MANIFEST = "manifest"
    PERMISSIONS = "permissions"
    RESOURCE = "resource"
    COMPATIBILITY = "compatibility"
    SECURITY = "security"
    REVIEW = "review"


class ObservedIndicatorType(StrEnum):
    EXECUTABLE_BIT = "executable_bit"
    SHEBANG = "shebang"
    ACTIVE_MARKUP = "active_markup"
    ARCHIVE = "archive"
    UNKNOWN_TOOL_REFERENCE = "unknown_tool_reference"
