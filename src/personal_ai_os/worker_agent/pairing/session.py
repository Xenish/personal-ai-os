from __future__ import annotations

import asyncio
from dataclasses import dataclass

from personal_ai_os.worker_agent.pairing.client import PairingApiClient
from personal_ai_os.worker_agent.pairing.errors import PairingAgentError, PairingErrorCode
from personal_ai_os.worker_agent.pairing.models import (
    PairingClaimRequest,
    PairingSessionResult,
    PairingSessionState,
)
from personal_ai_os.worker_agent.pairing.store import (
    WorkerCredentialStore,
    build_stored_worker_identity,
)


@dataclass
class _SessionSecrets:
    bootstrap_secret: str | None = None
    worker_credential: str | None = None

    def clear(self) -> None:
        self.bootstrap_secret = None
        self.worker_credential = None


class PairingSessionService:
    def __init__(
        self,
        *,
        api_client: PairingApiClient,
        credential_store: WorkerCredentialStore,
    ) -> None:
        self._api_client = api_client
        self._credential_store = credential_store
        self._claim_started = False

    async def pair_worker(
        self,
        request: PairingClaimRequest,
        *,
        profile_id: str,
        device_identity_metadata: dict[str, str],
        cancellation_event: asyncio.Event | None = None,
    ) -> PairingSessionResult:
        if self._claim_started:
            raise PairingAgentError(
                code=PairingErrorCode.AUTH_ERROR,
                message="duplicate claim attempts are not allowed in a pairing session",
            )
        self._claim_started = True
        secrets = _SessionSecrets()
        try:
            claim_result = await self._api_client.claim_pairing(request)
            secrets.bootstrap_secret = claim_result.bootstrap_secret.get_secret_value()
            status_result = await self._api_client.wait_for_terminal_pairing_state(
                pairing_id=claim_result.pairing_id,
                bootstrap_secret=secrets.bootstrap_secret,
                cancellation_event=cancellation_event,
            )
            if status_result.status == "rejected":
                return PairingSessionResult(
                    state=PairingSessionState.REJECTED,
                    pairing_id=claim_result.pairing_id,
                    worker_id=status_result.worker_id,
                    profile_id=profile_id,
                    short_summary="Pairing was rejected by the operator.",
                    remediation_code="pairing_rejected",
                    remediation_hint="Request a new pairing code after operator review.",
                )
            if status_result.status == "expired":
                return PairingSessionResult(
                    state=PairingSessionState.EXPIRED,
                    pairing_id=claim_result.pairing_id,
                    worker_id=status_result.worker_id,
                    profile_id=profile_id,
                    short_summary="Pairing expired before credential storage completed.",
                    remediation_code="pairing_expired",
                    remediation_hint="Request a new pairing code and repeat pairing.",
                )
            if status_result.worker_id is None or status_result.worker_credential is None:
                raise PairingAgentError(
                    code=PairingErrorCode.CREDENTIAL_MISSING,
                    message="approved pairing did not return a worker credential",
                    remediation_code="credential_missing",
                    remediation_hint=(
                        "Operator intervention is required because the one-time "
                        "credential may already have been delivered."
                    ),
                )
            secrets.worker_credential = status_result.worker_credential.get_secret_value()
            identity = build_stored_worker_identity(
                profile_id=profile_id,
                core_url=request.core_url,
                worker_id=str(status_result.worker_id),
                worker_bearer_credential=secrets.worker_credential,
                display_name=request.display_name,
                device_identity_metadata=device_identity_metadata,
            )
            self._credential_store.replace_credential_atomically(identity)
            loaded_identity = self._credential_store.load_worker_identity(profile_id)
            if loaded_identity.credential_value() != identity.credential_value():
                raise PairingAgentError(
                    code=PairingErrorCode.CREDENTIAL_STORE_READBACK_FAILED,
                    message="stored worker credential could not be verified after write",
                    remediation_code="credential_store_readback_failed",
                    remediation_hint="Delete the stored profile and pair again.",
                )
            return PairingSessionResult(
                state=PairingSessionState.CREDENTIAL_STORED,
                pairing_id=claim_result.pairing_id,
                worker_id=status_result.worker_id,
                profile_id=profile_id,
                short_summary="Worker credential stored successfully.",
                stored_identity=loaded_identity,
            )
        except PairingAgentError as exc:
            if exc.code is PairingErrorCode.PAIRING_CANCELLED:
                return PairingSessionResult(
                    state=PairingSessionState.CANCELLED,
                    profile_id=profile_id,
                    short_summary="Pairing was cancelled.",
                    remediation_code="pairing_cancelled",
                )
            raise
        finally:
            secrets.clear()
