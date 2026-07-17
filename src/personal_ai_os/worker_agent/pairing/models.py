from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class PairingSessionState(StrEnum):
    NOT_STARTED = "not_started"
    CLAIMING = "claiming"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    FAILED = "failed"
    CREDENTIAL_STORED = "credential_stored"


class CredentialStoreStatus(StrEnum):
    HEALTHY = "healthy"
    UNAVAILABLE = "unavailable"
    CORRUPTED = "corrupted"


class PairingClaimRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    core_url: str
    pairing_code: SecretStr = Field(repr=False)
    display_name: str
    reported_capabilities: list[str] = Field(default_factory=list)
    agent_version: str | None = None
    public_key: str | None = None


class PairingClaimResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    pairing_id: uuid.UUID
    bootstrap_secret: SecretStr = Field(repr=False)
    status: str


class PairingStatusResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    pairing_id: uuid.UUID
    status: str
    worker_id: uuid.UUID | None = None
    worker_credential: SecretStr | None = Field(default=None, repr=False)


class StoredWorkerIdentity(BaseModel):
    model_config = ConfigDict(frozen=True)

    profile_id: str
    core_url: str
    worker_id: uuid.UUID
    worker_bearer_credential: SecretStr = Field(repr=False)
    display_name: str | None = None
    device_identity_metadata: dict[str, Any] = Field(default_factory=dict)
    saved_at: datetime
    credential_schema_version: int

    def credential_value(self) -> str:
        return self.worker_bearer_credential.get_secret_value()


class PairingSessionResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    state: PairingSessionState
    pairing_id: uuid.UUID | None = None
    worker_id: uuid.UUID | None = None
    profile_id: str | None = None
    short_summary: str
    remediation_code: str | None = None
    remediation_hint: str | None = None
    stored_identity: StoredWorkerIdentity | None = None


class CredentialStoreHealth(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: CredentialStoreStatus
    short_summary: str
    remediation_code: str | None = None
    remediation_hint: str | None = None
