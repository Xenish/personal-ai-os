from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from personal_ai_os.domain.jobs.types import ApprovalState, ArtifactRole, JobAttemptState, JobState
from personal_ai_os.domain.workers.types import TrustLevel
from personal_ai_os.persistence.base import Base
from personal_ai_os.persistence.types import build_sqlalchemy_enum


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_type: Mapped[str] = mapped_column(String(length=100), nullable=False, index=True)
    state: Mapped[JobState] = mapped_column(
        build_sqlalchemy_enum(JobState, "job_state"),
        nullable=False,
        default=JobState.CREATED,
        index=True,
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    execution_profile: Mapped[str | None] = mapped_column(String(length=100), nullable=True)
    required_capabilities: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    required_trust_level: Mapped[TrustLevel] = mapped_column(
        build_sqlalchemy_enum(TrustLevel, "trust_level"),
        nullable=False,
        default=TrustLevel.STANDARD,
    )
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    attempts: Mapped[list[JobAttempt]] = relationship(back_populates="job")
    logs: Mapped[list[JobLog]] = relationship(back_populates="job")
    artifacts: Mapped[list[JobArtifact]] = relationship(back_populates="job")


class JobAttempt(Base):
    __tablename__ = "job_attempts"
    __table_args__ = (
        Index(
            "uq_job_attempts_active_job",
            "job_id",
            unique=True,
            postgresql_where=text("state IN ('assigned', 'running')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("jobs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    worker_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workers.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[JobAttemptState] = mapped_column(
        build_sqlalchemy_enum(JobAttemptState, "job_attempt_state"),
        nullable=False,
        default=JobAttemptState.CREATED,
        index=True,
    )
    lease_token_hash: Mapped[str | None] = mapped_column(String(length=255), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(length=100), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    job: Mapped[Job] = relationship(back_populates="attempts")


class JobLog(Base):
    __tablename__ = "job_logs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("jobs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    attempt_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("job_attempts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    log_level: Mapped[str] = mapped_column(String(length=20), nullable=False, default="info")
    message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    job: Mapped[Job] = relationship(back_populates="logs")


class JobArtifact(Base):
    __tablename__ = "job_artifacts"
    __table_args__ = (
        Index(
            "uq_job_artifacts_input_job_path",
            "job_id",
            "logical_path",
            unique=True,
            postgresql_where=text("role = 'input'"),
        ),
        Index(
            "uq_job_artifacts_output_attempt_path",
            "attempt_id",
            "logical_path",
            unique=True,
            postgresql_where=text("role = 'output'"),
        ),
        Index(
            "uq_job_artifacts_output_attempt_idempotency_key",
            "attempt_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("role = 'output' AND idempotency_key IS NOT NULL"),
        ),
        Index("uq_job_artifacts_storage_key", "storage_key", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("jobs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    attempt_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("job_attempts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    role: Mapped[ArtifactRole] = mapped_column(
        build_sqlalchemy_enum(ArtifactRole, "artifact_role"),
        nullable=False,
        index=True,
    )
    logical_path: Mapped[str] = mapped_column(String(length=255), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(length=255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(length=255), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(length=64), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(length=255), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    job: Mapped[Job] = relationship(back_populates="artifacts")


class Approval(Base):
    __tablename__ = "approvals"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    subject_type: Mapped[str] = mapped_column(String(length=100), nullable=False)
    subject_id: Mapped[str] = mapped_column(String(length=255), nullable=False)
    action: Mapped[str] = mapped_column(String(length=100), nullable=False)
    state: Mapped[ApprovalState] = mapped_column(
        build_sqlalchemy_enum(ApprovalState, "approval_state"),
        nullable=False,
        default=ApprovalState.PENDING,
        index=True,
    )
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(length=255), nullable=True)
