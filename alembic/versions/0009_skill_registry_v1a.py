"""Add Skill Registry V1A tables and deterministic native seed data.

Revision ID: 0009_skill_registry_v1a
Revises: 0008_tool_registry_v1a
Create Date: 2026-07-17 10:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from personal_ai_os.application.skill_registry_seed import (
    CODE_REVIEW_BASIC_IDENTIFIERS,
    build_code_review_basic_seed,
    materialize_skill_seed_rows,
)

revision: str = "0009_skill_registry_v1a"
down_revision: str | None = "0008_tool_registry_v1a"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

skill_kind = postgresql.ENUM(
    "instruction_only",
    "executable_guidance",
    "workflow",
    name="skill_kind",
    create_type=False,
)
imported_source_format = postgresql.ENUM(
    "native_v1",
    "unknown_external",
    name="imported_source_format",
    create_type=False,
)
skill_deprecation_state = postgresql.ENUM(
    "active",
    "deprecated",
    "removed",
    name="skill_deprecation_state",
    create_type=False,
)
skill_resource_kind = postgresql.ENUM(
    "instruction",
    "reference",
    "template",
    "example",
    "script",
    "test_fixture",
    "schema",
    name="skill_resource_kind",
    create_type=False,
)


def upgrade() -> None:
    bind = op.get_bind()
    skill_kind.create(bind, checkfirst=True)
    imported_source_format.create(bind, checkfirst=True)
    skill_deprecation_state.create(bind, checkfirst=True)
    skill_resource_kind.create(bind, checkfirst=True)

    op.create_table(
        "skill_definitions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("skill_id", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skill_definitions")),
        sa.UniqueConstraint("skill_id", name="uq_skill_definitions_skill_id"),
    )
    op.create_index(op.f("ix_skill_definitions_skill_id"), "skill_definitions", ["skill_id"])

    op.create_table(
        "skill_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("skill_definition_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.String(length=50), nullable=False),
        sa.Column("format_version", sa.String(length=100), nullable=False),
        sa.Column("skill_kind", skill_kind, nullable=False),
        sa.Column("instructions_text", sa.Text(), nullable=False),
        sa.Column("input_schema_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("output_schema_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "required_capabilities_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "permission_scopes_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("model_hints_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("examples_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "evaluation_criteria_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "compatibility_metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("provenance_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("imported_source_format", imported_source_format, nullable=False),
        sa.Column("immutable_package_hash", sa.String(length=64), nullable=False),
        sa.Column("deprecation_state", skill_deprecation_state, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["skill_definition_id"],
            ["skill_definitions.id"],
            name=op.f("fk_skill_versions_skill_definition_id_skill_definitions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skill_versions")),
        sa.UniqueConstraint(
            "skill_definition_id",
            "version",
            name="uq_skill_versions_definition_version",
        ),
        sa.UniqueConstraint("immutable_package_hash", name="uq_skill_versions_package_hash"),
        sa.UniqueConstraint("id", "skill_definition_id", name="uq_skill_versions_id_definition"),
    )
    op.create_index(
        op.f("ix_skill_versions_skill_definition_id"),
        "skill_versions",
        ["skill_definition_id"],
    )

    op.create_table(
        "skill_active_versions",
        sa.Column("skill_definition_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("active_skill_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["skill_definition_id"],
            ["skill_definitions.id"],
            name=op.f("fk_skill_active_versions_skill_definition_id_skill_definitions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["active_skill_version_id", "skill_definition_id"],
            ["skill_versions.id", "skill_versions.skill_definition_id"],
            name=op.f("fk_skill_active_versions_active_skill_version_id_skill_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("skill_definition_id", name=op.f("pk_skill_active_versions")),
    )
    op.create_index(
        "ix_skill_active_versions_enabled",
        "skill_active_versions",
        ["enabled"],
    )

    op.create_table(
        "skill_tool_bindings",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("skill_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tool_definition_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("required", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.ForeignKeyConstraint(
            ["skill_version_id"],
            ["skill_versions.id"],
            name=op.f("fk_skill_tool_bindings_skill_version_id_skill_versions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tool_definition_id"],
            ["tool_definitions.id"],
            name=op.f("fk_skill_tool_bindings_tool_definition_id_tool_definitions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skill_tool_bindings")),
        sa.UniqueConstraint(
            "skill_version_id",
            "tool_definition_id",
            name="uq_skill_tool_bindings_version_tool",
        ),
    )
    op.create_index(
        op.f("ix_skill_tool_bindings_skill_version_id"),
        "skill_tool_bindings",
        ["skill_version_id"],
    )
    op.create_index(
        op.f("ix_skill_tool_bindings_tool_definition_id"),
        "skill_tool_bindings",
        ["tool_definition_id"],
    )

    op.create_table(
        "skill_resources",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("skill_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("logical_path", sa.String(length=1024), nullable=False),
        sa.Column("resource_kind", skill_resource_kind, nullable=False),
        sa.Column("content_type", sa.String(length=255), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("required", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "executable_indicator",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("description", sa.String(length=500), nullable=True),
        sa.Column("storage_reference", sa.String(length=255), nullable=True),
        sa.ForeignKeyConstraint(
            ["skill_version_id"],
            ["skill_versions.id"],
            name=op.f("fk_skill_resources_skill_version_id_skill_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skill_resources")),
        sa.UniqueConstraint(
            "skill_version_id",
            "logical_path",
            name="uq_skill_resources_version_path",
        ),
    )
    op.create_index(
        op.f("ix_skill_resources_skill_version_id"),
        "skill_resources",
        ["skill_version_id"],
    )

    _seed_native_skill()


def downgrade() -> None:
    op.drop_index(op.f("ix_skill_resources_skill_version_id"), table_name="skill_resources")
    op.drop_table("skill_resources")
    op.drop_index(
        op.f("ix_skill_tool_bindings_tool_definition_id"),
        table_name="skill_tool_bindings",
    )
    op.drop_index(
        op.f("ix_skill_tool_bindings_skill_version_id"),
        table_name="skill_tool_bindings",
    )
    op.drop_table("skill_tool_bindings")
    op.drop_index("ix_skill_active_versions_enabled", table_name="skill_active_versions")
    op.drop_table("skill_active_versions")
    op.drop_index(op.f("ix_skill_versions_skill_definition_id"), table_name="skill_versions")
    op.drop_table("skill_versions")
    op.drop_index(op.f("ix_skill_definitions_skill_id"), table_name="skill_definitions")
    op.drop_table("skill_definitions")

    bind = op.get_bind()
    skill_resource_kind.drop(bind, checkfirst=True)
    skill_deprecation_state.drop(bind, checkfirst=True)
    imported_source_format.drop(bind, checkfirst=True)
    skill_kind.drop(bind, checkfirst=True)


def _seed_native_skill() -> None:
    definitions = sa.table(
        "skill_definitions",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("skill_id", sa.String()),
        sa.column("name", sa.String()),
        sa.column("description", sa.Text()),
    )
    versions = sa.table(
        "skill_versions",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("skill_definition_id", postgresql.UUID(as_uuid=True)),
        sa.column("version", sa.String()),
        sa.column("format_version", sa.String()),
        sa.column("skill_kind", skill_kind),
        sa.column("instructions_text", sa.Text()),
        sa.column("input_schema_json", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("output_schema_json", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("required_capabilities_json", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("permission_scopes_json", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("model_hints_json", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("examples_json", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("evaluation_criteria_json", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("compatibility_metadata_json", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("provenance_json", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("imported_source_format", imported_source_format),
        sa.column("immutable_package_hash", sa.String()),
        sa.column("deprecation_state", skill_deprecation_state),
    )
    active_versions = sa.table(
        "skill_active_versions",
        sa.column("skill_definition_id", postgresql.UUID(as_uuid=True)),
        sa.column("active_skill_version_id", postgresql.UUID(as_uuid=True)),
        sa.column("enabled", sa.Boolean()),
    )
    resources = sa.table(
        "skill_resources",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("skill_version_id", postgresql.UUID(as_uuid=True)),
        sa.column("logical_path", sa.String()),
        sa.column("resource_kind", skill_resource_kind),
        sa.column("content_type", sa.String()),
        sa.column("size_bytes", sa.BigInteger()),
        sa.column("sha256", sa.String()),
        sa.column("required", sa.Boolean()),
        sa.column("executable_indicator", sa.Boolean()),
        sa.column("description", sa.String()),
        sa.column("storage_reference", sa.String()),
    )

    rows = materialize_skill_seed_rows(
        seed_package=build_code_review_basic_seed(),
        identifiers=CODE_REVIEW_BASIC_IDENTIFIERS,
        tool_definition_ids_by_tool_id={},
    )

    op.execute(
        postgresql.insert(definitions)
        .values(**rows.definition_row)
        .on_conflict_do_nothing(index_elements=["skill_id"])
    )
    op.execute(
        postgresql.insert(versions)
        .values(**rows.version_row)
        .on_conflict_do_nothing(constraint="uq_skill_versions_package_hash")
    )
    op.execute(
        postgresql.insert(active_versions)
        .values(**rows.active_version_row)
        .on_conflict_do_update(
            index_elements=["skill_definition_id"],
            set_={
                "active_skill_version_id": rows.active_version_row["active_skill_version_id"],
                "enabled": rows.active_version_row["enabled"],
            },
        )
    )
    for row in rows.resource_rows:
        op.execute(
            postgresql.insert(resources)
            .values(**row)
            .on_conflict_do_nothing(constraint="uq_skill_resources_version_path")
        )
