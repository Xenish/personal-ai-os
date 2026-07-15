from enum import StrEnum


class WorkerState(StrEnum):
    PENDING_APPROVAL = "pending_approval"
    ONLINE = "online"
    BUSY = "busy"
    DRAINING = "draining"
    DEGRADED = "degraded"
    OFFLINE = "offline"
    DISABLED = "disabled"
    REVOKED = "revoked"


class WorkerPairingState(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


class TrustLevel(StrEnum):
    LOW = "low"
    STANDARD = "standard"
    HIGH = "high"
