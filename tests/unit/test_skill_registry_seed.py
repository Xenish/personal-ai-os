from __future__ import annotations

import uuid

import pytest

from personal_ai_os.application.skill_registry_seed import (
    CODE_REVIEW_BASIC_IDENTIFIERS,
    build_code_review_basic_seed,
    materialize_skill_seed_rows,
)


def test_seed_is_deterministic_and_idempotent() -> None:
    first = build_code_review_basic_seed()
    second = build_code_review_basic_seed()

    assert first.manifest.immutable_package_hash == second.manifest.immutable_package_hash
    assert first.instructions_text == second.instructions_text
    assert first.resources == second.resources


def test_materialized_rows_map_to_persistence_shape() -> None:
    seed = build_code_review_basic_seed()

    rows = materialize_skill_seed_rows(
        seed_package=seed,
        identifiers=CODE_REVIEW_BASIC_IDENTIFIERS,
        tool_definition_ids_by_tool_id={},
    )

    assert rows.definition_row["skill_id"] == "code_review_basic"
    assert rows.version_row["immutable_package_hash"] == seed.manifest.immutable_package_hash
    assert rows.active_version_row["enabled"] is True
    assert rows.resource_rows[0]["logical_path"] == "SKILL.md"
    assert rows.resource_rows[0]["executable_indicator"] is False
    assert rows.tool_binding_rows == ()


def test_unknown_tool_references_are_rejected() -> None:
    seed = build_code_review_basic_seed()
    manifest = seed.manifest.__class__.model_validate(
        seed.manifest.model_dump(mode="json")
        | {
            "skill_kind": "executable_guidance",
            "allowed_tools": ["echo"],
            "permission_scopes": {
                "registered_tool_ids": ["echo"],
            },
        }
    )
    seed = seed.__class__(
        manifest=manifest,
        instructions_text=seed.instructions_text,
        resources=seed.resources,
    )

    with pytest.raises(ValueError, match="unknown tool references"):
        materialize_skill_seed_rows(
            seed_package=seed,
            identifiers=CODE_REVIEW_BASIC_IDENTIFIERS,
            tool_definition_ids_by_tool_id={},
        )


def test_allowed_tool_bindings_resolve_to_real_tool_ids() -> None:
    seed = build_code_review_basic_seed()
    manifest = seed.manifest.__class__.model_validate(
        seed.manifest.model_dump(mode="json")
        | {
            "skill_kind": "executable_guidance",
            "allowed_tools": ["echo"],
            "permission_scopes": {
                "registered_tool_ids": ["echo"],
            },
        }
    )
    identifiers = CODE_REVIEW_BASIC_IDENTIFIERS.__class__(
        definition_id=CODE_REVIEW_BASIC_IDENTIFIERS.definition_id,
        version_id=CODE_REVIEW_BASIC_IDENTIFIERS.version_id,
        active_version_id=CODE_REVIEW_BASIC_IDENTIFIERS.active_version_id,
        resource_ids_by_logical_path=CODE_REVIEW_BASIC_IDENTIFIERS.resource_ids_by_logical_path,
        tool_binding_ids_by_tool_id={"echo": uuid.uuid4()},
    )

    rows = materialize_skill_seed_rows(
        seed_package=seed.__class__(
            manifest=manifest,
            instructions_text=seed.instructions_text,
            resources=seed.resources,
        ),
        identifiers=identifiers,
        tool_definition_ids_by_tool_id={"echo": uuid.uuid4()},
    )

    assert len(rows.tool_binding_rows) == 1
    assert rows.tool_binding_rows[0]["required"] is True


def test_resource_rows_do_not_leak_host_paths_or_authority() -> None:
    seed = build_code_review_basic_seed()
    rows = materialize_skill_seed_rows(
        seed_package=seed,
        identifiers=CODE_REVIEW_BASIC_IDENTIFIERS,
        tool_definition_ids_by_tool_id={},
    )

    serialized = str(rows.resource_rows[0])
    assert "/Users/" not in serialized
    assert "storage_reference" in serialized
    assert rows.version_row["permission_scopes_json"]["network_domain_scopes"] == []
