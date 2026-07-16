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

from personal_ai_os.domain.tools.types import (
    ToolApprovalPolicy,
    ToolBindingType,
    ToolDeprecationState,
    ToolExecutionLocation,
    ToolRiskLevel,
)
from personal_ai_os.domain.workers.types import TrustLevel
from personal_ai_os.persistence.base import Base
from personal_ai_os.persistence.types import build_sqlalchemy_enum


class ToolDefinition(Base):
    """Stable logical tool identity. Only active-pointer state mutates elsewhere."""

    __tablename__ = "tool_definitions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    tool_id: Mapped[str] = mapped_column(
        String(length=100),
        nullable=False,
        unique=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    versions: Mapped[list[ToolVersion]] = relationship(back_populates="definition")
    active_version: Mapped[ToolActiveVersion | None] = relationship(back_populates="definition")


class ToolVersion(Base):
    """Immutable tool manifest snapshot rows."""

    __tablename__ = "tool_versions"
    __table_args__ = (
        UniqueConstraint(
            "tool_definition_id",
            "version",
            name="uq_tool_versions_definition_version",
        ),
        UniqueConstraint("immutable_manifest_hash", name="uq_tool_versions_manifest_hash"),
        UniqueConstraint("id", "tool_definition_id", name="uq_tool_versions_id_definition"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    tool_definition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tool_definitions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version: Mapped[str] = mapped_column(String(length=50), nullable=False)
    name: Mapped[str] = mapped_column(String(length=255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    input_schema: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    output_schema: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    execution_location: Mapped[ToolExecutionLocation] = mapped_column(
        build_sqlalchemy_enum(ToolExecutionLocation, "tool_execution_location"),
        nullable=False,
    )
    required_worker_capabilities: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
    )
    required_trust_level: Mapped[TrustLevel] = mapped_column(
        build_sqlalchemy_enum(TrustLevel, "trust_level"),
        nullable=False,
    )
    permission_scopes: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    risk_level: Mapped[ToolRiskLevel] = mapped_column(
        build_sqlalchemy_enum(ToolRiskLevel, "tool_risk_level"),
        nullable=False,
    )
    approval_policy: Mapped[ToolApprovalPolicy] = mapped_column(
        build_sqlalchemy_enum(ToolApprovalPolicy, "tool_approval_policy"),
        nullable=False,
    )
    timeout_seconds: Mapped[int] = mapped_column(nullable=False)
    resource_limits: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    implementation_version: Mapped[str] = mapped_column(String(length=100), nullable=False)
    provenance: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    deprecation_state: Mapped[ToolDeprecationState] = mapped_column(
        build_sqlalchemy_enum(ToolDeprecationState, "tool_deprecation_state"),
        nullable=False,
    )
    immutable_manifest_hash: Mapped[str] = mapped_column(String(length=64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    definition: Mapped[ToolDefinition] = relationship(back_populates="versions")
    execution_binding: Mapped[ToolExecutionBinding | None] = relationship(
        back_populates="tool_version"
    )


class ToolExecutionBinding(Base):
    """Immutable binding metadata from a tool version to an existing native contract."""

    __tablename__ = "tool_execution_bindings"
    __table_args__ = (
        UniqueConstraint(
            "tool_version_id",
            name="uq_tool_execution_bindings_tool_version",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    tool_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tool_versions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    binding_type: Mapped[ToolBindingType] = mapped_column(
        build_sqlalchemy_enum(ToolBindingType, "tool_binding_type"),
        nullable=False,
        index=True,
    )
    job_type: Mapped[str] = mapped_column(String(length=100), nullable=False)
    execution_profile: Mapped[str | None] = mapped_column(String(length=100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    tool_version: Mapped[ToolVersion] = relationship(back_populates="execution_binding")


class ToolActiveVersion(Base):
    """Mutable pointer row selecting the active immutable version for a tool definition."""

    __tablename__ = "tool_active_versions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["active_tool_version_id", "tool_definition_id"],
            ["tool_versions.id", "tool_versions.tool_definition_id"],
            ondelete="CASCADE",
        ),
        Index("ix_tool_active_versions_enabled", "enabled"),
    )

    tool_definition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tool_definitions.id", ondelete="CASCADE"),
        primary_key=True,
    )
    active_tool_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    definition: Mapped[ToolDefinition] = relationship(back_populates="active_version")
