from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Protocol

from personal_ai_os.worker.client import ClaimedJob
from personal_ai_os.worker.errors import JobExecutionError


class JobHandler(Protocol):
    async def execute(
        self,
        claimed_job: ClaimedJob,
        worker_id: str,
        cancellation_event: asyncio.Event,
    ) -> dict[str, Any]: ...


class EchoJobHandler:
    def __init__(
        self,
        *,
        executed_at_provider: Callable[[], datetime] | None = None,
        delay_seconds: float = 0.0,
    ) -> None:
        self._executed_at_provider = executed_at_provider or (lambda: datetime.now(UTC))
        self._delay_seconds = delay_seconds

    async def execute(
        self,
        claimed_job: ClaimedJob,
        worker_id: str,
        cancellation_event: asyncio.Event,
    ) -> dict[str, Any]:
        del cancellation_event
        payload = claimed_job.payload
        message = payload.get("message")
        if not isinstance(message, str):
            raise JobExecutionError(
                error_code="INVALID_ECHO_PAYLOAD",
                error_message="echo payload must include a string message",
                retryable=False,
            )
        if self._delay_seconds > 0:
            import asyncio

            await asyncio.sleep(self._delay_seconds)
        return {
            "message": message,
            "worker_id": worker_id,
            "executed_at": self._executed_at_provider().isoformat(),
        }
