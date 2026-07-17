from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from personal_ai_os.domain.skills.types import (
    ImportedSourceFormat,
    ResourceKind,
    SkillDeprecationState,
    SkillKind,
)
from personal_ai_os.persistence.base import Base
from personal_ai_os.persistence.types import build_sqlalchemy_enum


class SkillDefinition(Base):
    __tablename__ = "skill_definitions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    skill_id: Mapped[str] = mapped_column(
        String(length=100),
        nullable=False,
        unique=True,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(length=255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    versions: Mapped[list[SkillVersion]] = relationship(back_populates="definition")
    active_version: Mapped[SkillActiveVersion | None] = relationship(back_populates="definition")


class SkillVersion(Base):
    __tablename__ = "skill_versions"
    __table_args__ = (
        UniqueConstraint(
            "skill_definition_id",
            "version",
            name="uq_skill_versions_definition_version",
        ),
        UniqueConstraint("immutable_package_hash", name="uq_skill_versions_package_hash"),
        UniqueConstraint("id", "skill_definition_id", name="uq_skill_versions_id_definition"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    skill_definition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("skill_definitions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version: Mapped[str] = mapped_column(String(length=50), nullable=False)
    format_version: Mapped[str] = mapped_column(String(length=100), nullable=False)
    skill_kind: Mapped[SkillKind] = mapped_column(
        build_sqlalchemy_enum(SkillKind, "skill_kind"),
        nullable=False,
    )
    instructions_text: Mapped[str] = mapped_column(Text, nullable=False)
    input_schema_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    output_schema_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    required_capabilities_json: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
    )
    permission_scopes_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
    )
    model_hints_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    examples_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
    )
    evaluation_criteria_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
    )
    compatibility_metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
    )
    provenance_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    imported_source_format: Mapped[ImportedSourceFormat] = mapped_column(
        build_sqlalchemy_enum(ImportedSourceFormat, "imported_source_format"),
        nullable=False,
    )
    immutable_package_hash: Mapped[str] = mapped_column(String(length=64), nullable=False)
    deprecation_state: Mapped[SkillDeprecationState] = mapped_column(
        build_sqlalchemy_enum(SkillDeprecationState, "skill_deprecation_state"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    definition: Mapped[SkillDefinition] = relationship(back_populates="versions")
    resources: Mapped[list[SkillResource]] = relationship(back_populates="skill_version")
    tool_bindings: Mapped[list[SkillToolBinding]] = relationship(back_populates="skill_version")


class SkillActiveVersion(Base):
    __tablename__ = "skill_active_versions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["active_skill_version_id", "skill_definition_id"],
            ["skill_versions.id", "skill_versions.skill_definition_id"],
            ondelete="CASCADE",
        ),
        Index("ix_skill_active_versions_enabled", "enabled"),
    )

    skill_definition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("skill_definitions.id", ondelete="CASCADE"),
        primary_key=True,
    )
    active_skill_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    definition: Mapped[SkillDefinition] = relationship(back_populates="active_version")


class SkillToolBinding(Base):
    __tablename__ = "skill_tool_bindings"
    __table_args__ = (
        UniqueConstraint(
            "skill_version_id",
            "tool_definition_id",
            name="uq_skill_tool_bindings_version_tool",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    skill_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("skill_versions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tool_definition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tool_definitions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    skill_version: Mapped[SkillVersion] = relationship(back_populates="tool_bindings")


class SkillResource(Base):
    __tablename__ = "skill_resources"
    __table_args__ = (
        UniqueConstraint(
            "skill_version_id",
            "logical_path",
            name="uq_skill_resources_version_path",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    skill_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("skill_versions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    logical_path: Mapped[str] = mapped_column(String(length=1024), nullable=False)
    resource_kind: Mapped[ResourceKind] = mapped_column(
        build_sqlalchemy_enum(ResourceKind, "skill_resource_kind"),
        nullable=False,
    )
    content_type: Mapped[str] = mapped_column(String(length=255), nullable=False)
    size_bytes: Mapped[int] = mapped_column(nullable=False)
    sha256: Mapped[str] = mapped_column(String(length=64), nullable=False)
    required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    executable_indicator: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    description: Mapped[str | None] = mapped_column(String(length=500), nullable=True)
    storage_reference: Mapped[str | None] = mapped_column(String(length=255), nullable=True)

    skill_version: Mapped[SkillVersion] = relationship(back_populates="resources")
