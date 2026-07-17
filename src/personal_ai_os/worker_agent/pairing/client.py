from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from personal_ai_os.worker_agent.pairing.errors import PairingAgentError, PairingErrorCode
from personal_ai_os.worker_agent.pairing.models import (
    PairingClaimRequest,
    PairingClaimResult,
    PairingStatusResult,
)


class PairingApiClient:
    def __init__(
        self,
        *,
        core_url: str,
        allow_insecure_local_core: bool = False,
        request_timeout_seconds: float = 5.0,
        polling_interval_seconds: float = 2.0,
        approval_timeout_seconds: float = 120.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._core_url = _validate_core_url(
            core_url,
            allow_insecure_local_core=allow_insecure_local_core,
        )
        self._polling_interval_seconds = polling_interval_seconds
        self._approval_timeout_seconds = approval_timeout_seconds
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            base_url=self._core_url,
            timeout=httpx.Timeout(request_timeout_seconds),
        )

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def claim_pairing(self, request: PairingClaimRequest) -> PairingClaimResult:
        try:
            response = await self._client.post(
                "/api/v1/worker-pairings/claim",
                json={
                    "pairing_code": request.pairing_code.get_secret_value(),
                    "display_name": request.display_name,
                    "reported_capabilities": sorted(set(request.reported_capabilities)),
                    "agent_version": request.agent_version,
                    "public_key": request.public_key,
                },
            )
        except httpx.ConnectError as exc:
            raise PairingAgentError(
                code=PairingErrorCode.CORE_UNREACHABLE,
                message="Core pairing endpoint is unreachable",
            ) from exc
        except httpx.TimeoutException as exc:
            raise PairingAgentError(
                code=PairingErrorCode.CORE_UNREACHABLE,
                message="Core pairing endpoint timed out",
            ) from exc
        except httpx.TransportError as exc:
            raise PairingAgentError(
                code=PairingErrorCode.TLS_ERROR,
                message="Core pairing transport failed",
            ) from exc

        if response.status_code == httpx.codes.FORBIDDEN:
            raise PairingAgentError(
                code=PairingErrorCode.PAIRING_CODE_INVALID,
                message="pairing code is invalid",
            )
        if response.status_code == httpx.codes.CONFLICT:
            detail = _extract_detail(response)
            if "expired" in detail:
                raise PairingAgentError(
                    code=PairingErrorCode.PAIRING_EXPIRED,
                    message="pairing code has expired",
                )
            raise PairingAgentError(
                code=PairingErrorCode.AUTH_ERROR,
                message="pairing claim conflicted with current pairing state",
            )
        try:
            response.raise_for_status()
            payload = response.json()
            return PairingClaimResult.model_validate(payload)
        except (httpx.HTTPStatusError, ValueError, ValidationError) as exc:
            raise PairingAgentError(
                code=PairingErrorCode.INVALID_PAIRING_RESPONSE,
                message="Core pairing claim response is invalid",
            ) from exc

    async def get_pairing_status(
        self,
        *,
        pairing_id: uuid.UUID,
        bootstrap_secret: str,
    ) -> PairingStatusResult:
        try:
            response = await self._client.get(
                f"/api/v1/worker-pairings/{pairing_id}/status",
                headers={"Authorization": f"Bearer {bootstrap_secret}"},
            )
        except httpx.ConnectError as exc:
            raise PairingAgentError(
                code=PairingErrorCode.CORE_UNREACHABLE,
                message="Core pairing status endpoint is unreachable",
            ) from exc
        except httpx.TimeoutException as exc:
            raise PairingAgentError(
                code=PairingErrorCode.CORE_UNREACHABLE,
                message="Core pairing status request timed out",
            ) from exc
        except httpx.TransportError as exc:
            raise PairingAgentError(
                code=PairingErrorCode.TLS_ERROR,
                message="Core pairing status transport failed",
            ) from exc

        if response.status_code == httpx.codes.FORBIDDEN:
            detail = _extract_detail(response)
            if "expired" in detail:
                raise PairingAgentError(
                    code=PairingErrorCode.PAIRING_EXPIRED,
                    message="pairing bootstrap credential has expired",
                )
            raise PairingAgentError(
                code=PairingErrorCode.AUTH_ERROR,
                message="pairing bootstrap authentication failed",
            )
        if response.status_code == httpx.codes.UNAUTHORIZED:
            raise PairingAgentError(
                code=PairingErrorCode.AUTH_ERROR,
                message="pairing bootstrap authentication failed",
            )
        if response.status_code == httpx.codes.CONFLICT:
            detail = _extract_detail(response)
            if "expired" in detail:
                raise PairingAgentError(
                    code=PairingErrorCode.PAIRING_EXPIRED,
                    message="pairing bootstrap credential has expired",
                )
            raise PairingAgentError(
                code=PairingErrorCode.INVALID_PAIRING_RESPONSE,
                message="pairing status conflicted with current state",
            )
        try:
            response.raise_for_status()
            payload = response.json()
            return PairingStatusResult.model_validate(payload)
        except (httpx.HTTPStatusError, ValueError, ValidationError) as exc:
            raise PairingAgentError(
                code=PairingErrorCode.INVALID_PAIRING_RESPONSE,
                message="Core pairing status response is invalid",
            ) from exc

    async def wait_for_terminal_pairing_state(
        self,
        *,
        pairing_id: uuid.UUID,
        bootstrap_secret: str,
        cancellation_event: asyncio.Event | None = None,
    ) -> PairingStatusResult:
        deadline = datetime.now(UTC).timestamp() + self._approval_timeout_seconds
        interval = self._polling_interval_seconds
        while True:
            if cancellation_event is not None and cancellation_event.is_set():
                raise PairingAgentError(
                    code=PairingErrorCode.PAIRING_CANCELLED,
                    message="pairing wait cancelled",
                )
            status = await self.get_pairing_status(
                pairing_id=pairing_id,
                bootstrap_secret=bootstrap_secret,
            )
            if status.status in {"approved", "rejected", "expired"}:
                return status
            if datetime.now(UTC).timestamp() >= deadline:
                raise PairingAgentError(
                    code=PairingErrorCode.PAIRING_TIMEOUT,
                    message="pairing approval timed out",
                )
            await _sleep_until_cancelled(
                interval,
                cancellation_event=cancellation_event,
            )
            interval = min(interval * 1.5, max(self._polling_interval_seconds, 10.0))


async def _sleep_until_cancelled(
    timeout_seconds: float,
    *,
    cancellation_event: asyncio.Event | None,
) -> None:
    if cancellation_event is None:
        await asyncio.sleep(timeout_seconds)
        return
    try:
        await asyncio.wait_for(cancellation_event.wait(), timeout=timeout_seconds)
    except TimeoutError:
        return
    raise PairingAgentError(
        code=PairingErrorCode.PAIRING_CANCELLED,
        message="pairing wait cancelled",
    )


def _validate_core_url(
    core_url: str,
    *,
    allow_insecure_local_core: bool,
) -> str:
    parsed = urlsplit(core_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise PairingAgentError(
            code=PairingErrorCode.INVALID_CORE_URL,
            message="Core URL must be an absolute http or https URL",
        )
    if parsed.scheme == "https":
        return core_url.rstrip("/")
    if allow_insecure_local_core and parsed.hostname in {"localhost", "127.0.0.1", "::1"}:
        return core_url.rstrip("/")
    raise PairingAgentError(
        code=PairingErrorCode.INSECURE_CORE_URL,
        message="HTTP Core URL is rejected outside explicit local development mode",
    )


def _extract_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return ""
    if isinstance(payload, dict):
        return str(payload.get("detail", ""))
    return ""
