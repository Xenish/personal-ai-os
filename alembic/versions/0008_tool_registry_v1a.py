"""Add Tool Registry V1A tables and deterministic native seed data.

Revision ID: 0008_tool_registry_v1a
Revises: 0007_operator_control_api_v1
Create Date: 2026-07-16 14:00:00
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0008_tool_registry_v1a"
down_revision: str | None = "0007_operator_control_api_v1"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

tool_execution_location = postgresql.ENUM(
    "worker_job_system",
    name="tool_execution_location",
    create_type=False,
)
tool_binding_type = postgresql.ENUM(
    "echo_job",
    "python_script_draft_artifact_enqueue",
    name="tool_binding_type",
    create_type=False,
)
tool_risk_level = postgresql.ENUM(
    "low",
    "moderate",
    "high",
    "critical",
    name="tool_risk_level",
    create_type=False,
)
tool_approval_policy = postgresql.ENUM(
    "none",
    "operator_review",
    name="tool_approval_policy",
    create_type=False,
)
tool_deprecation_state = postgresql.ENUM(
    "active",
    "deprecated",
    "removed",
    name="tool_deprecation_state",
    create_type=False,
)
trust_level = postgresql.ENUM(
    "low",
    "standard",
    "high",
    name="trust_level",
    create_type=False,
)


def upgrade() -> None:
    bind = op.get_bind()
    tool_execution_location.create(bind, checkfirst=True)
    tool_binding_type.create(bind, checkfirst=True)
    tool_risk_level.create(bind, checkfirst=True)
    tool_approval_policy.create(bind, checkfirst=True)
    tool_deprecation_state.create(bind, checkfirst=True)

    op.create_table(
        "tool_definitions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tool_id", sa.String(length=100), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tool_definitions")),
        sa.UniqueConstraint("tool_id", name="uq_tool_definitions_tool_id"),
    )
    op.create_index(op.f("ix_tool_definitions_tool_id"), "tool_definitions", ["tool_id"])

    op.create_table(
        "tool_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tool_definition_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("input_schema", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("output_schema", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("execution_location", tool_execution_location, nullable=False),
        sa.Column(
            "required_worker_capabilities",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("required_trust_level", trust_level, nullable=False),
        sa.Column("permission_scopes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("risk_level", tool_risk_level, nullable=False),
        sa.Column("approval_policy", tool_approval_policy, nullable=False),
        sa.Column("timeout_seconds", sa.Integer(), nullable=False),
        sa.Column("resource_limits", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("implementation_version", sa.String(length=100), nullable=False),
        sa.Column("provenance", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("deprecation_state", tool_deprecation_state, nullable=False),
        sa.Column("immutable_manifest_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["tool_definition_id"],
            ["tool_definitions.id"],
            name=op.f("fk_tool_versions_tool_definition_id_tool_definitions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tool_versions")),
        sa.UniqueConstraint(
            "tool_definition_id",
            "version",
            name="uq_tool_versions_definition_version",
        ),
        sa.UniqueConstraint("immutable_manifest_hash", name="uq_tool_versions_manifest_hash"),
        sa.UniqueConstraint("id", "tool_definition_id", name="uq_tool_versions_id_definition"),
    )
    op.create_index(
        op.f("ix_tool_versions_tool_definition_id"),
        "tool_versions",
        ["tool_definition_id"],
    )

    op.create_table(
        "tool_execution_bindings",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tool_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("binding_type", tool_binding_type, nullable=False),
        sa.Column("job_type", sa.String(length=100), nullable=False),
        sa.Column("execution_profile", sa.String(length=100), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["tool_version_id"],
            ["tool_versions.id"],
            name=op.f("fk_tool_execution_bindings_tool_version_id_tool_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tool_execution_bindings")),
        sa.UniqueConstraint(
            "tool_version_id",
            name="uq_tool_execution_bindings_tool_version",
        ),
    )
    op.create_index(
        op.f("ix_tool_execution_bindings_binding_type"),
        "tool_execution_bindings",
        ["binding_type"],
    )
    op.create_index(
        op.f("ix_tool_execution_bindings_tool_version_id"),
        "tool_execution_bindings",
        ["tool_version_id"],
    )

    op.create_table(
        "tool_active_versions",
        sa.Column("tool_definition_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("active_tool_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["tool_definition_id"],
            ["tool_definitions.id"],
            name=op.f("fk_tool_active_versions_tool_definition_id_tool_definitions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["active_tool_version_id", "tool_definition_id"],
            ["tool_versions.id", "tool_versions.tool_definition_id"],
            name=op.f("fk_tool_active_versions_active_tool_version_id_tool_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("tool_definition_id", name=op.f("pk_tool_active_versions")),
    )
    op.create_index(
        "ix_tool_active_versions_enabled",
        "tool_active_versions",
        ["enabled"],
    )

    _seed_native_tools()


def downgrade() -> None:
    op.drop_index("ix_tool_active_versions_enabled", table_name="tool_active_versions")
    op.drop_table("tool_active_versions")
    op.drop_index(
        op.f("ix_tool_execution_bindings_tool_version_id"),
        table_name="tool_execution_bindings",
    )
    op.drop_index(
        op.f("ix_tool_execution_bindings_binding_type"),
        table_name="tool_execution_bindings",
    )
    op.drop_table("tool_execution_bindings")
    op.drop_index(op.f("ix_tool_versions_tool_definition_id"), table_name="tool_versions")
    op.drop_table("tool_versions")
    op.drop_index(op.f("ix_tool_definitions_tool_id"), table_name="tool_definitions")
    op.drop_table("tool_definitions")

    bind = op.get_bind()
    tool_deprecation_state.drop(bind, checkfirst=True)
    tool_approval_policy.drop(bind, checkfirst=True)
    tool_risk_level.drop(bind, checkfirst=True)
    tool_binding_type.drop(bind, checkfirst=True)
    tool_execution_location.drop(bind, checkfirst=True)


def _seed_native_tools() -> None:
    definitions = sa.table(
        "tool_definitions",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("tool_id", sa.String()),
    )
    versions = sa.table(
        "tool_versions",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("tool_definition_id", postgresql.UUID(as_uuid=True)),
        sa.column("version", sa.String()),
        sa.column("name", sa.String()),
        sa.column("description", sa.Text()),
        sa.column("input_schema", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("output_schema", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("execution_location", tool_execution_location),
        sa.column("required_worker_capabilities", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("required_trust_level", trust_level),
        sa.column("permission_scopes", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("risk_level", tool_risk_level),
        sa.column("approval_policy", tool_approval_policy),
        sa.column("timeout_seconds", sa.Integer()),
        sa.column("resource_limits", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("implementation_version", sa.String()),
        sa.column("provenance", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("deprecation_state", tool_deprecation_state),
        sa.column("immutable_manifest_hash", sa.String()),
    )
    bindings = sa.table(
        "tool_execution_bindings",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("tool_version_id", postgresql.UUID(as_uuid=True)),
        sa.column("binding_type", tool_binding_type),
        sa.column("job_type", sa.String()),
        sa.column("execution_profile", sa.String()),
    )
    active_versions = sa.table(
        "tool_active_versions",
        sa.column("tool_definition_id", postgresql.UUID(as_uuid=True)),
        sa.column("active_tool_version_id", postgresql.UUID(as_uuid=True)),
        sa.column("enabled", sa.Boolean()),
    )

    echo_definition_id = uuid.UUID("c5f273ee-e150-4e1c-9735-a9fcd98af3ef")
    echo_version_id = uuid.UUID("f726c6ca-3db2-4d78-bcfd-f0e3892f957c")
    echo_binding_id = uuid.UUID("ad267b18-4431-46cf-9f9f-ad35790f4ad8")

    python_definition_id = uuid.UUID("e6b65f9e-140c-4af0-98c7-5689f1828c78")
    python_version_id = uuid.UUID("dccb3d18-a758-4d85-ad85-99ce193f26c6")
    python_binding_id = uuid.UUID("b53ddc95-0d56-4c47-8909-f1dfdf27b93c")

    echo_manifest = {
        "tool_id": "echo",
        "version": "1.0.0",
        "name": "Echo",
        "description": "Submit the existing echo job contract and return its echoed result.",
        "input_schema": {
            "type": "object",
            "properties": {"message": {"type": "string"}},
            "required": ["message"],
            "additionalProperties": False,
        },
        "output_schema": {
            "type": "object",
            "properties": {
                "message": {"type": "string"},
                "worker_id": {"type": "string"},
                "executed_at": {"type": "string"},
            },
            "required": ["message", "worker_id", "executed_at"],
            "additionalProperties": False,
        },
        "execution_location": "worker_job_system",
        "required_worker_capabilities": [],
        "required_trust_level": "standard",
        "permission_scopes": [],
        "risk_level": "low",
        "approval_policy": "none",
        "timeout_seconds": 60,
        "resource_limits": {},
        "implementation_version": "native-echo-v1",
        "provenance": {"source_type": "native", "source_identifier": "core"},
        "deprecation_state": "active",
        "execution_binding": {
            "binding_type": "echo_job",
            "job_type": "echo",
            "execution_profile": None,
        },
    }
    python_manifest = {
        "tool_id": "python_script",
        "version": "1.0.0",
        "name": "Python Script",
        "description": (
            "Create a python_script draft job, attach an immutable script artifact, "
            "validate arguments, and enqueue the existing sandboxed execution flow."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "script_artifact_id": {"type": "string"},
                "arguments": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["script_artifact_id"],
            "additionalProperties": False,
        },
        "output_schema": {
            "type": "object",
            "properties": {
                "schema_version": {"type": "integer"},
                "execution_profile": {"type": "string"},
                "exit_code": {"type": ["integer", "null"]},
                "termination_reason": {"type": "string"},
                "duration_ms": {"type": "integer"},
                "stdout_preview": {"type": "string"},
                "stderr_preview": {"type": "string"},
                "stdout_truncated": {"type": "boolean"},
                "stderr_truncated": {"type": "boolean"},
                "artifact_ids": {"type": "array", "items": {"type": "string"}},
            },
            "required": [
                "schema_version",
                "execution_profile",
                "exit_code",
                "termination_reason",
                "duration_ms",
                "stdout_preview",
                "stderr_preview",
                "stdout_truncated",
                "stderr_truncated",
                "artifact_ids",
            ],
            "additionalProperties": False,
        },
        "execution_location": "worker_job_system",
        "required_worker_capabilities": ["docker", "python_script_v1"],
        "required_trust_level": "standard",
        "permission_scopes": ["artifacts:input", "jobs:enqueue_python_script"],
        "risk_level": "high",
        "approval_policy": "operator_review",
        "timeout_seconds": 30,
        "resource_limits": {
            "memory_mb": 256,
            "cpu_limit": 1.0,
            "pid_limit": 128,
            "network_access": False,
        },
        "implementation_version": "native-python-script-v1",
        "provenance": {"source_type": "native", "source_identifier": "core"},
        "deprecation_state": "active",
        "execution_binding": {
            "binding_type": "python_script_draft_artifact_enqueue",
            "job_type": "python_script",
            "execution_profile": "python-safe-offline-v1",
        },
    }

    definition_rows = [
        {"id": echo_definition_id, "tool_id": "echo"},
        {"id": python_definition_id, "tool_id": "python_script"},
    ]
    for row in definition_rows:
        op.execute(
            postgresql.insert(definitions)
            .values(**row)
            .on_conflict_do_nothing(index_elements=["tool_id"])
        )

    version_rows = [
        _tool_version_row(echo_definition_id, echo_version_id, echo_manifest),
        _tool_version_row(python_definition_id, python_version_id, python_manifest),
    ]
    for row in version_rows:
        op.execute(
            postgresql.insert(versions)
            .values(**row)
            .on_conflict_do_nothing(constraint="uq_tool_versions_manifest_hash")
        )

    binding_rows = [
        {
            "id": echo_binding_id,
            "tool_version_id": echo_version_id,
            "binding_type": "echo_job",
            "job_type": "echo",
            "execution_profile": None,
        },
        {
            "id": python_binding_id,
            "tool_version_id": python_version_id,
            "binding_type": "python_script_draft_artifact_enqueue",
            "job_type": "python_script",
            "execution_profile": "python-safe-offline-v1",
        },
    ]
    for row in binding_rows:
        op.execute(
            postgresql.insert(bindings)
            .values(**row)
            .on_conflict_do_nothing(constraint="uq_tool_execution_bindings_tool_version")
        )

    active_rows = [
        {
            "tool_definition_id": echo_definition_id,
            "active_tool_version_id": echo_version_id,
            "enabled": True,
        },
        {
            "tool_definition_id": python_definition_id,
            "active_tool_version_id": python_version_id,
            "enabled": True,
        },
    ]
    for row in active_rows:
        op.execute(
            postgresql.insert(active_versions)
            .values(**row)
            .on_conflict_do_update(
                index_elements=["tool_definition_id"],
                set_={
                    "active_tool_version_id": row["active_tool_version_id"],
                    "enabled": row["enabled"],
                },
            )
        )


def _tool_version_row(
    tool_definition_id: uuid.UUID,
    version_id: uuid.UUID,
    manifest: dict[str, object],
) -> dict[str, object]:
    return {
        "id": version_id,
        "tool_definition_id": tool_definition_id,
        "version": manifest["version"],
        "name": manifest["name"],
        "description": manifest["description"],
        "input_schema": manifest["input_schema"],
        "output_schema": manifest["output_schema"],
        "execution_location": manifest["execution_location"],
        "required_worker_capabilities": manifest["required_worker_capabilities"],
        "required_trust_level": manifest["required_trust_level"],
        "permission_scopes": manifest["permission_scopes"],
        "risk_level": manifest["risk_level"],
        "approval_policy": manifest["approval_policy"],
        "timeout_seconds": manifest["timeout_seconds"],
        "resource_limits": manifest["resource_limits"],
        "implementation_version": manifest["implementation_version"],
        "provenance": manifest["provenance"],
        "deprecation_state": manifest["deprecation_state"],
        "immutable_manifest_hash": _manifest_hash(manifest),
    }


def _manifest_hash(manifest: dict[str, object]) -> str:
    canonical = json.dumps(
        manifest,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
