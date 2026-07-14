from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from personal_ai_os.settings import Settings
from personal_ai_os.worker.client import ClaimedJob, CoreApiClient
from personal_ai_os.worker.errors import JobExecutionError
from personal_ai_os.worker.handlers import EchoJobHandler, JobHandler


@dataclass(frozen=True)
class ActiveAttempt:
    attempt_id: uuid.UUID
    lease_token: str
    job_type: str


class WorkerRuntime:
    def __init__(
        self,
        settings: Settings,
        *,
        api_client: CoreApiClient | None = None,
        handlers: Mapping[str, JobHandler] | None = None,
        sleep_func: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._settings = settings
        worker_id = settings.worker_id
        worker_bearer_token = settings.worker_bearer_token
        if api_client is None and (worker_id is None or worker_bearer_token is None):
            raise ValueError("WORKER_ID and WORKER_BEARER_TOKEN are required for worker runtime")
        self._worker_id = worker_id or ""
        self._api_client = api_client or CoreApiClient(
            base_url=settings.core_api_base_url,
            worker_id=self._worker_id,
            worker_bearer_token=worker_bearer_token or "",
        )
        self._sleep = sleep_func or asyncio.sleep
        self._handlers: Mapping[str, JobHandler] = handlers or {"echo": EchoJobHandler()}
        self._active_attempt: ActiveAttempt | None = None
        self._running = True

    async def run(self) -> None:
        heartbeat_task = asyncio.create_task(self._worker_heartbeat_loop())
        try:
            while self._running:
                processed_job = await self.run_once()
                if not processed_job:
                    await self._sleep(self._settings.worker_claim_poll_interval_seconds)
        finally:
            heartbeat_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat_task
            await self._api_client.close()

    async def run_once(self) -> bool:
        claimed_job = await self._api_client.claim_job()
        if claimed_job is None:
            return False
        await self._execute_claimed_job(claimed_job)
        return True

    def build_worker_heartbeat_payload(self) -> dict[str, Any]:
        active_attempt_id = (
            None if self._active_attempt is None else str(self._active_attempt.attempt_id)
        )
        return {
            "status": "idle" if self._active_attempt is None else "running",
            "active_attempt_id": active_attempt_id,
            "supported_job_types": sorted(self._handlers.keys()),
        }

    async def _worker_heartbeat_loop(self) -> None:
        while self._running:
            await self._api_client.send_worker_heartbeat(self.build_worker_heartbeat_payload())
            await self._sleep(self._settings.worker_heartbeat_interval_seconds)

    async def _execute_claimed_job(self, claimed_job: ClaimedJob) -> None:
        self._active_attempt = ActiveAttempt(
            attempt_id=claimed_job.attempt_id,
            lease_token=claimed_job.lease_token,
            job_type=claimed_job.job_type,
        )
        lease_task = asyncio.create_task(self._lease_renewal_loop(claimed_job))
        try:
            handler = self._handlers.get(claimed_job.job_type)
            if handler is None:
                raise JobExecutionError(
                    error_code="UNSUPPORTED_JOB_TYPE",
                    error_message=f"unsupported job type: {claimed_job.job_type}",
                    retryable=False,
                )
            result = await handler.execute(claimed_job.payload, self._worker_id)
            await self._api_client.complete_attempt(
                attempt_id=claimed_job.attempt_id,
                lease_token=claimed_job.lease_token,
                result=result,
            )
        except JobExecutionError as exc:
            await self._api_client.fail_attempt(
                attempt_id=claimed_job.attempt_id,
                lease_token=claimed_job.lease_token,
                error_code=exc.error_code,
                error_message=exc.error_message,
                retryable=exc.retryable,
            )
        except Exception as exc:
            await self._api_client.fail_attempt(
                attempt_id=claimed_job.attempt_id,
                lease_token=claimed_job.lease_token,
                error_code="UNEXPECTED_EXECUTION_ERROR",
                error_message=str(exc),
                retryable=False,
            )
        finally:
            lease_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await lease_task
            self._active_attempt = None

    async def _lease_renewal_loop(self, claimed_job: ClaimedJob) -> None:
        while True:
            await self._sleep(self._settings.worker_lease_renewal_interval_seconds)
            await self._api_client.heartbeat_attempt(
                attempt_id=claimed_job.attempt_id,
                lease_token=claimed_job.lease_token,
                lease_extension_seconds=self._settings.job_lease_seconds,
                payload={"status": "running"},
            )
