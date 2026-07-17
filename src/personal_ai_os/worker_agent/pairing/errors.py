from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class PairingErrorCode(StrEnum):
    INVALID_CORE_URL = "INVALID_CORE_URL"
    INSECURE_CORE_URL = "INSECURE_CORE_URL"
    PAIRING_CODE_INVALID = "PAIRING_CODE_INVALID"
    PAIRING_EXPIRED = "PAIRING_EXPIRED"
    PAIRING_REJECTED = "PAIRING_REJECTED"
    PAIRING_TIMEOUT = "PAIRING_TIMEOUT"
    CORE_UNREACHABLE = "CORE_UNREACHABLE"
    TLS_ERROR = "TLS_ERROR"
    AUTH_ERROR = "AUTH_ERROR"
    INVALID_PAIRING_RESPONSE = "INVALID_PAIRING_RESPONSE"
    CREDENTIAL_MISSING = "CREDENTIAL_MISSING"
    CREDENTIAL_STORE_UNAVAILABLE = "CREDENTIAL_STORE_UNAVAILABLE"
    CREDENTIAL_STORE_WRITE_FAILED = "CREDENTIAL_STORE_WRITE_FAILED"
    CREDENTIAL_STORE_READBACK_FAILED = "CREDENTIAL_STORE_READBACK_FAILED"
    PAIRING_CANCELLED = "PAIRING_CANCELLED"


class PairingAgentError(Exception):
    def __init__(
        self,
        *,
        code: PairingErrorCode,
        message: str,
        remediation_code: str | None = None,
        remediation_hint: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.remediation_code = remediation_code
        self.remediation_hint = remediation_hint

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"

    def to_public_model(self) -> PairingErrorPublicModel:
        return PairingErrorPublicModel(
            code=self.code,
            message=self.message,
            remediation_code=self.remediation_code,
            remediation_hint=self.remediation_hint,
        )


class PairingErrorPublicModel(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: PairingErrorCode
    message: str
    remediation_code: str | None = None
    remediation_hint: str | None = None
