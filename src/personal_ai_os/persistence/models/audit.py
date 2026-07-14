from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, String, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from personal_ai_os.persistence.base import Base


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_type: Mapped[str] = mapped_column(String(length=100), nullable=False)
    actor_type: Mapped[str | None] = mapped_column(String(length=100), nullable=True)
    actor_id: Mapped[str | None] = mapped_column(String(length=255), nullable=True)
    resource_type: Mapped[str | None] = mapped_column(String(length=100), nullable=True)
    resource_id: Mapped[str | None] = mapped_column(String(length=255), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
