from __future__ import annotations

import json
from pathlib import Path

from personal_ai_os.domain.skills import (
    CANONICAL_MANIFEST_FILENAME,
    SKILL_PACKAGE_FORMAT_VERSION,
    SkillKind,
    hash_skill_package,
    inspect_skill_package,
    validate_skill_package,
)


def test_valid_skill_package_is_parsed_and_hashed(tmp_path: Path) -> None:
    package_dir = _create_valid_package(tmp_path)

    package = inspect_skill_package(package_dir, known_tool_ids={"echo"})

    assert package is not None
    assert package.manifest.skill_id == "coach.echo"
    assert package.manifest.skill_kind is SkillKind.EXECUTABLE_GUIDANCE
    assert package.manifest.immutable_package_hash == package.immutable_package_hash
    assert package.resources[0].logical_path == "SKILL.md"
    assert package.validation_report.is_valid is True
    assert hash_skill_package(package.manifest) == package.immutable_package_hash


def test_instruction_only_skill_cannot_declare_tools(tmp_path: Path) -> None:
    package_dir = _create_valid_package(tmp_path)
    manifest = json.loads((package_dir / CANONICAL_MANIFEST_FILENAME).read_text(encoding="utf-8"))
    manifest["skill_kind"] = "instruction_only"
    (package_dir / CANONICAL_MANIFEST_FILENAME).write_text(
        json.dumps(manifest),
        encoding="utf-8",
    )

    report = validate_skill_package(package_dir, known_tool_ids={"echo"})

    assert any(finding.code == "manifest_validation_failed" for finding in report.errors)


def test_hidden_files_are_rejected(tmp_path: Path) -> None:
    package_dir = _create_valid_package(tmp_path)
    (package_dir / ".env").write_text("SECRET=1\n", encoding="utf-8")

    report = validate_skill_package(package_dir, known_tool_ids={"echo"})

    assert any(finding.code == "hidden_path_not_allowed" for finding in report.errors)


def test_unknown_tool_reference_is_error_when_registry_context_available(tmp_path: Path) -> None:
    package_dir = _create_valid_package(tmp_path)
    manifest = json.loads((package_dir / CANONICAL_MANIFEST_FILENAME).read_text(encoding="utf-8"))
    manifest["allowed_tools"] = ["missing-tool"]
    manifest["permission_scopes"]["registered_tool_ids"] = ["missing-tool"]
    (package_dir / CANONICAL_MANIFEST_FILENAME).write_text(
        json.dumps(manifest),
        encoding="utf-8",
    )

    report = validate_skill_package(package_dir, known_tool_ids={"echo"})

    assert any(finding.code == "unknown_tool_reference" for finding in report.errors)


def test_missing_registry_context_downgrades_tool_reference_to_warning(tmp_path: Path) -> None:
    package_dir = _create_valid_package(tmp_path)

    report = validate_skill_package(package_dir)

    assert any(finding.code == "tool_registry_context_missing" for finding in report.warnings)
    assert report.review_required is True


def test_nested_archive_is_rejected(tmp_path: Path) -> None:
    package_dir = _create_valid_package(tmp_path)
    (package_dir / "resources").mkdir(exist_ok=True)
    (package_dir / "resources" / "bundle.zip").write_bytes(b"PK\x03\x04placeholder")

    report = validate_skill_package(package_dir, known_tool_ids={"echo"})

    assert any(finding.code == "archive_not_allowed" for finding in report.errors)
    assert report.unsupported_content[0].logical_path == "resources/bundle.zip"


def test_home_wildcard_permissions_are_rejected(tmp_path: Path) -> None:
    package_dir = _create_valid_package(tmp_path)
    manifest = json.loads((package_dir / CANONICAL_MANIFEST_FILENAME).read_text(encoding="utf-8"))
    manifest["permission_scopes"]["filesystem_read_scopes"] = [{"scope": "home/**"}]
    (package_dir / CANONICAL_MANIFEST_FILENAME).write_text(
        json.dumps(manifest),
        encoding="utf-8",
    )

    report = validate_skill_package(package_dir, known_tool_ids={"echo"})

    assert any(finding.code == "manifest_validation_failed" for finding in report.errors)


def _create_valid_package(tmp_path: Path) -> Path:
    package_dir = tmp_path / "skill-package"
    package_dir.mkdir()
    (package_dir / "SKILL.md").write_text(
        "# Echo Coach\n\nFollow the instructions.\n",
        encoding="utf-8",
    )
    (package_dir / "references").mkdir()
    (package_dir / "references" / "notes.md").write_text("Reference text\n", encoding="utf-8")
    manifest = {
        "format_version": SKILL_PACKAGE_FORMAT_VERSION,
        "skill_id": "coach.echo",
        "version": "1.0.0",
        "name": "Echo Coach",
        "description": "Guides the operator through an echo task.",
        "skill_kind": "executable_guidance",
        "instructions_path": "SKILL.md",
        "input_schema": {
            "type": "object",
            "properties": {"message": {"type": "string"}},
            "required": ["message"],
            "additionalProperties": False,
        },
        "output_schema": {
            "type": "object",
            "properties": {"summary": {"type": "string"}},
            "required": ["summary"],
            "additionalProperties": False,
        },
        "allowed_tools": ["echo"],
        "required_capabilities": ["review.procedural"],
        "permission_scopes": {
            "filesystem_read_scopes": [{"scope": "workspace/inputs"}],
            "filesystem_write_scopes": [{"scope": "workspace/outputs"}],
            "network_domain_scopes": ["api.example.com"],
            "registered_tool_ids": ["echo"],
            "artifact_access": {"read": True, "write": True},
            "secret_references": ["example_api_key"],
            "worker_capability_requirements": ["python.safe"],
            "system_impact_flags": ["external_communication"],
        },
        "model_hints": {
            "preferred_model_families": ["gpt", "claude"],
            "reasoning_style": "critical",
            "context_tier": "medium",
        },
        "examples": [
            {
                "title": "Basic request",
                "description": "Summarize the operator request before invoking tools.",
                "input_payload": {"message": "hello"},
                "expected_output": {"summary": "prepared"},
            }
        ],
        "evaluation_criteria": [
            {
                "criterion_id": "must_summarize",
                "description": "The skill produces a concise summary before action.",
                "required": True,
            }
        ],
        "compatibility_metadata": {
            "supported_model_families": ["gpt", "claude", "gemini", "local"],
            "minimum_core_version": "0.1.0",
            "worker_environment": {
                "required_runtime_families": ["python"],
                "minimum_python_version": "3.12",
                "docker_required": False,
                "required_registered_worker_capabilities": ["python.safe"],
                "optional_system_packages": ["git"],
                "minimum_memory_mb": 512,
                "minimum_disk_mb": 256,
                "supported_operating_systems": ["macos", "linux"],
                "architecture_constraints": ["arm64", "x86_64"],
                "gpu_requirements": None,
            },
        },
        "provenance": {
            "source_type": "native",
            "source_identifier": "unit-test",
            "source_uri": None,
        },
        "imported_source_format": "native_v1",
        "deprecation_state": "active",
    }
    (package_dir / CANONICAL_MANIFEST_FILENAME).write_text(
        json.dumps(manifest),
        encoding="utf-8",
    )
    return package_dir
