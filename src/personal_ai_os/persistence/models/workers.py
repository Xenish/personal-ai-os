from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from personal_ai_os.domain.workers.types import TrustLevel, WorkerState
from personal_ai_os.persistence.base import Base
from personal_ai_os.persistence.types import build_sqlalchemy_enum


class Worker(Base):
    __tablename__ = "workers"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    display_name: Mapped[str] = mapped_column(String(length=255), nullable=False)
    public_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    state: Mapped[WorkerState] = mapped_column(
        build_sqlalchemy_enum(WorkerState, "worker_state"),
        nullable=False,
        default=WorkerState.PENDING_APPROVAL,
        index=True,
    )
    trust_level: Mapped[TrustLevel] = mapped_column(
        build_sqlalchemy_enum(TrustLevel, "trust_level"),
        nullable=False,
        default=TrustLevel.STANDARD,
    )
    capabilities: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    allowed_job_types: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    max_concurrent_jobs: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkerCredential(Base):
    __tablename__ = "worker_credentials"

    __table_args__ = (UniqueConstraint("worker_id", "credential_hash"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    worker_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workers.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    credential_hash: Mapped[str] = mapped_column(String(length=255), nullable=False)
    token_scope: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeats"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    worker_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workers.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
