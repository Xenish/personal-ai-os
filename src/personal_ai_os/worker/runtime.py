from __future__ import annotations

import asyncio
import contextlib
import random
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from personal_ai_os.settings import Settings
from personal_ai_os.worker.client import ClaimedJob, CoreApiClient
from personal_ai_os.worker.errors import (
    JobExecutionError,
    LeaseLostError,
    WorkerAuthenticationError,
    WorkerClaimConflictError,
    WorkerTransientError,
)
from personal_ai_os.worker.handlers import EchoJobHandler, JobHandler
from personal_ai_os.worker.python_jobs import PythonScriptJobHandler
from personal_ai_os.worker.sandbox import DockerSandboxExecutor


@dataclass
class ActiveAttempt:
    attempt_id: uuid.UUID
    lease_token: str
    job_type: str
    lease_lost: bool = False


class WorkerRuntime:
    def __init__(
        self,
        settings: Settings,
        *,
        api_client: CoreApiClient | None = None,
        handlers: Mapping[str, JobHandler] | None = None,
        sleep_func: Callable[[float], Awaitable[None]] | None = None,
        random_uniform: Callable[[float, float], float] | None = None,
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
        self._random_uniform = random_uniform or random.uniform
        self._handlers: Mapping[str, JobHandler] = handlers or self._build_default_handlers()
        self._handlers_prepared = False
        self._effective_capabilities: list[str] = []
        self._active_attempt: ActiveAttempt | None = None
        self._active_execution_cancel_event: asyncio.Event | None = None
        self._running = True
        self._shutdown_requested = asyncio.Event()
        self._heartbeat_ready = asyncio.Event()

    async def run(self) -> None:
        await self._prepare_handlers()
        heartbeat_task = asyncio.create_task(self._worker_heartbeat_loop())
        try:
            while self._running:
                processed_job = await self.run_once()
                if not processed_job:
                    await self._sleep_until_shutdown(self.next_claim_poll_interval_seconds())
        finally:
            heartbeat_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat_task
            await self._api_client.close()

    async def run_once(self) -> bool:
        await self._prepare_handlers()
        if not self._running:
            return False
        await self._wait_for_initial_heartbeat()
        try:
            claimed_job = await self._api_client.claim_job()
        except WorkerAuthenticationError:
            self.request_shutdown()
            raise
        except WorkerClaimConflictError:
            await self._sleep_until_shutdown(self.next_claim_poll_interval_seconds())
            return False
        except WorkerTransientError:
            await self._sleep_until_shutdown(self.next_claim_retry_interval_seconds())
            return False
        if claimed_job is None:
            return False
        await self._execute_claimed_job(claimed_job)
        return True

    def request_shutdown(self) -> None:
        self._running = False
        self._shutdown_requested.set()
        if self._active_execution_cancel_event is not None:
            self._active_execution_cancel_event.set()

    def build_worker_heartbeat_payload(self) -> dict[str, Any]:
        active_attempt_id = (
            None if self._active_attempt is None else str(self._active_attempt.attempt_id)
        )
        return {
            "status": "idle" if self._active_attempt is None else "running",
            "active_attempt_id": active_attempt_id,
            "supported_job_types": sorted(self._handlers.keys()),
            "effective_capabilities": sorted(self._effective_capabilities),
        }

    def next_claim_poll_interval_seconds(self) -> float:
        return self._random_uniform(
            self._settings.worker_claim_min_interval_seconds,
            self._settings.worker_claim_max_interval_seconds,
        )

    def next_claim_retry_interval_seconds(self) -> float:
        return min(self.next_claim_poll_interval_seconds() * 2, 15.0)

    async def _worker_heartbeat_loop(self) -> None:
        while self._running:
            try:
                await self._api_client.send_worker_heartbeat(self.build_worker_heartbeat_payload())
            except WorkerAuthenticationError:
                self.request_shutdown()
                raise
            self._heartbeat_ready.set()
            await self._sleep_until_shutdown(self._settings.worker_heartbeat_interval_seconds)

    async def _wait_for_initial_heartbeat(self) -> None:
        if self._heartbeat_ready.is_set():
            return
        await self._heartbeat_ready.wait()

    async def _execute_claimed_job(self, claimed_job: ClaimedJob) -> None:
        active_attempt = ActiveAttempt(
            attempt_id=claimed_job.attempt_id,
            lease_token=claimed_job.lease_token,
            job_type=claimed_job.job_type,
        )
        self._active_attempt = active_attempt
        execution_cancel_event = asyncio.Event()
        self._active_execution_cancel_event = execution_cancel_event
        lease_task = asyncio.create_task(
            self._lease_renewal_loop(claimed_job, active_attempt, execution_cancel_event)
        )
        try:
            handler = self._handlers.get(claimed_job.job_type)
            if handler is None:
                raise JobExecutionError(
                    error_code="UNSUPPORTED_JOB_TYPE",
                    error_message=f"unsupported job type: {claimed_job.job_type}",
                    retryable=False,
                )
            result = await handler.execute(claimed_job, self._worker_id, execution_cancel_event)
            if active_attempt.lease_lost or execution_cancel_event.is_set():
                return
            await self._api_client.complete_attempt(
                attempt_id=claimed_job.attempt_id,
                lease_token=claimed_job.lease_token,
                result=result,
            )
        except JobExecutionError as exc:
            if active_attempt.lease_lost or execution_cancel_event.is_set():
                return
            with contextlib.suppress(LeaseLostError):
                await self._api_client.fail_attempt(
                    attempt_id=claimed_job.attempt_id,
                    lease_token=claimed_job.lease_token,
                    error_code=exc.error_code,
                    error_message=exc.error_message,
                    retryable=exc.retryable,
                    result=exc.result,
                )
        except LeaseLostError:
            active_attempt.lease_lost = True
        except Exception as exc:
            if active_attempt.lease_lost or execution_cancel_event.is_set():
                return
            with contextlib.suppress(LeaseLostError):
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
            self._active_execution_cancel_event = None
            self._active_attempt = None

    async def _lease_renewal_loop(
        self,
        claimed_job: ClaimedJob,
        active_attempt: ActiveAttempt,
        execution_cancel_event: asyncio.Event,
    ) -> None:
        while True:
            await self._sleep(self._settings.job_lease_renew_interval_seconds)
            try:
                await self._api_client.renew_attempt_lease(
                    attempt_id=claimed_job.attempt_id,
                    lease_token=claimed_job.lease_token,
                    lease_extension_seconds=self._settings.job_lease_seconds,
                    payload={"status": "running"},
                )
            except LeaseLostError:
                active_attempt.lease_lost = True
                execution_cancel_event.set()
                return

    async def _sleep_until_shutdown(self, timeout_seconds: float) -> None:
        if timeout_seconds <= 0:
            await self._sleep(0)
            return
        if self._shutdown_requested.is_set():
            return
        try:
            await asyncio.wait_for(self._shutdown_requested.wait(), timeout=timeout_seconds)
        except TimeoutError:
            return

    def _build_default_handlers(self) -> Mapping[str, JobHandler]:
        return {
            "echo": EchoJobHandler(),
            "python_script": PythonScriptJobHandler(
                settings=self._settings,
                api_client=self._api_client,
                sandbox_executor=DockerSandboxExecutor.from_settings(
                    self._settings,
                    allow_mutable_image_for_tests=(
                        self._settings.sandbox_allow_mutable_image_test_override
                    ),
                ),
            ),
        }

    async def _prepare_handlers(self) -> None:
        if self._handlers_prepared:
            return
        prepared_handlers: dict[str, JobHandler] = {}
        effective_capabilities: set[str] = set()
        for job_type, handler in self._handlers.items():
            prepare = getattr(handler, "prepare", None)
            if callable(prepare):
                available = await prepare()
                if not available:
                    continue
                handler_capabilities = getattr(handler, "effective_capabilities", [])
                effective_capabilities.update(str(item) for item in handler_capabilities)
            prepared_handlers[job_type] = handler
        self._handlers = prepared_handlers
        self._effective_capabilities = sorted(effective_capabilities)
        self._handlers_prepared = True
