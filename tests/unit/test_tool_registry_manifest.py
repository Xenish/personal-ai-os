from __future__ import annotations

import pytest

from personal_ai_os.domain.tools.manifest import ToolManifest, ToolProvenance, hash_tool_manifest
from personal_ai_os.domain.tools.types import (
    ToolApprovalPolicy,
    ToolBindingType,
    ToolDeprecationState,
    ToolExecutionLocation,
    ToolRiskLevel,
)
from personal_ai_os.domain.workers.types import TrustLevel


def _build_manifest() -> ToolManifest:
    return ToolManifest(
        tool_id="echo",
        version="1.0.0",
        name="Echo",
        description="Echo test tool",
        input_schema={
            "type": "object",
            "properties": {"message": {"type": "string"}},
            "required": ["message"],
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "properties": {"message": {"type": "string"}},
            "required": ["message"],
            "additionalProperties": False,
        },
        execution_location=ToolExecutionLocation.WORKER_JOB_SYSTEM,
        required_worker_capabilities=[],
        required_trust_level=TrustLevel.STANDARD,
        permission_scopes=[],
        risk_level=ToolRiskLevel.LOW,
        approval_policy=ToolApprovalPolicy.NONE,
        timeout_seconds=60,
        resource_limits={},
        implementation_version="native-echo-v1",
        provenance=ToolProvenance(source_type="native", source_identifier="core"),
        deprecation_state=ToolDeprecationState.ACTIVE,
        execution_binding={
            "binding_type": ToolBindingType.ECHO_JOB,
            "job_type": "echo",
            "execution_profile": None,
        },
    )


def test_identical_manifests_have_identical_hashes() -> None:
    first = _build_manifest()
    second = _build_manifest()

    assert hash_tool_manifest(first) == hash_tool_manifest(second)


def test_semantic_manifest_change_changes_hash() -> None:
    first = _build_manifest()
    second = _build_manifest().model_copy(update={"description": "Changed"})

    assert hash_tool_manifest(first) != hash_tool_manifest(second)


def test_binding_restrictions_reject_unsupported_job_type() -> None:
    with pytest.raises(ValueError, match="echo_job binding"):
        ToolManifest.model_validate(
            _build_manifest().model_dump(mode="json")
            | {
                "execution_binding": {
                    "binding_type": ToolBindingType.ECHO_JOB,
                    "job_type": "python_script",
                    "execution_profile": None,
                }
            }
        )


def test_remote_json_schema_ref_is_rejected() -> None:
    with pytest.raises(ValueError, match="remote or external JSON Schema references"):
        ToolManifest.model_validate(
            _build_manifest().model_dump(mode="json")
            | {
                "input_schema": {
                    "type": "object",
                    "properties": {"payload": {"$ref": "https://example.com/schema.json"}},
                }
            }
        )


def test_non_json_values_are_rejected() -> None:
    with pytest.raises(ValueError, match="JSON-compatible"):
        ToolManifest.model_validate(
            _build_manifest().model_dump(mode="json")
            | {"resource_limits": {"cpu_limit": float("nan")}}
        )
