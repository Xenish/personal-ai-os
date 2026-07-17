from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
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

logger = logging.getLogger(__name__)


@dataclass
class ActiveAttempt:
    attempt_id: uuid.UUID
    lease_token: str
    job_type: str
    lease_lost: bool = False


@dataclass(frozen=True)
class PreparedHandlerRegistry:
    registry_id: int
    handlers: Mapping[str, JobHandler]
    effective_capabilities: tuple[str, ...]
    pending_retry: bool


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
        self._configured_handlers = self._normalize_handler_mapping(
            handlers or self._build_default_handlers()
        )
        self._handler_registry = PreparedHandlerRegistry(
            registry_id=0,
            handlers=MappingProxyType({}),
            effective_capabilities=(),
            pending_retry=True,
        )
        self._active_attempt: ActiveAttempt | None = None
        self._active_execution_cancel_event: asyncio.Event | None = None
        self._running = True
        self._shutdown_requested = asyncio.Event()
        self._heartbeat_ready = asyncio.Event()
        self._initial_heartbeat_lock = asyncio.Lock()
        self._heartbeat_attempt_count = 0
        self._heartbeat_success_count = 0
        self._claim_attempt_count = 0

    async def run(self) -> None:
        logger.info(
            "worker runtime starting",
            extra={
                "worker_id_present": bool(self._worker_id),
                "core_api_base_url": self._settings.core_api_base_url,
                "configured_handler_names": sorted(self._configured_handlers.keys()),
            },
        )
        await self._prepare_handlers()
        heartbeat_task = asyncio.create_task(self._worker_heartbeat_loop())
        try:
            while self._running:
                logger.info(
                    "worker runtime loop iteration starting",
                    extra={
                        "heartbeat_ready": self._heartbeat_ready.is_set(),
                        "heartbeat_success_count": self._heartbeat_success_count,
                        "claim_attempt_count": self._claim_attempt_count,
                    },
                )
                processed_job = await self.run_once()
                if not processed_job:
                    poll_interval = self.next_claim_poll_interval_seconds()
                    logger.info(
                        "worker runtime idle after poll",
                        extra={
                            "next_poll_interval_seconds": poll_interval,
                            "heartbeat_ready": self._heartbeat_ready.is_set(),
                        },
                    )
                    await self._sleep_until_shutdown(poll_interval)
        finally:
            heartbeat_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat_task
            await self._api_client.close()

    async def run_once(self) -> bool:
        await self._prepare_handlers()
        if not self._running:
            logger.info(
                "worker runtime stopping before poll",
                extra={"reason": "shutdown_requested"},
            )
            return False
        logger.info(
            "worker runtime waiting for initial heartbeat gate",
            extra={
                "heartbeat_ready": self._heartbeat_ready.is_set(),
                "heartbeat_success_count": self._heartbeat_success_count,
            },
        )
        await self._ensure_initial_heartbeat()
        if not self._running:
            logger.info(
                "worker runtime stopping after initial heartbeat phase",
                extra={"reason": "shutdown_requested"},
            )
            return False
        try:
            self._claim_attempt_count += 1
            logger.info(
                "worker runtime claim attempt starting",
                extra={"claim_attempt_count": self._claim_attempt_count},
            )
            claimed_job = await self._api_client.claim_job()
        except WorkerAuthenticationError:
            logger.exception(
                "worker runtime claim attempt failed with authentication error",
                extra={"claim_attempt_count": self._claim_attempt_count},
            )
            self.request_shutdown()
            raise
        except WorkerClaimConflictError:
            logger.exception(
                "worker runtime claim attempt conflicted",
                extra={"claim_attempt_count": self._claim_attempt_count},
            )
            await self._sleep_until_shutdown(self.next_claim_poll_interval_seconds())
            return False
        except WorkerTransientError:
            logger.exception(
                "worker runtime claim attempt hit transient error",
                extra={"claim_attempt_count": self._claim_attempt_count},
            )
            await self._sleep_until_shutdown(self.next_claim_retry_interval_seconds())
            return False
        if claimed_job is None:
            logger.info(
                "worker runtime claim returned no job",
                extra={"claim_attempt_count": self._claim_attempt_count},
            )
            return False
        logger.info(
            "worker runtime claim succeeded",
            extra={
                "claim_attempt_count": self._claim_attempt_count,
                "job_id": str(claimed_job.job_id),
                "job_type": _bounded_job_type(claimed_job.job_type),
            },
        )
        await self._execute_claimed_job(claimed_job)
        return True

    def request_shutdown(self) -> None:
        logger.info(
            "worker runtime shutdown requested",
            extra={"active_attempt_present": self._active_attempt is not None},
        )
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
            "supported_job_types": sorted(self._handler_registry.handlers.keys()),
            "effective_capabilities": list(self._handler_registry.effective_capabilities),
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
                await self._send_heartbeat_once()
            except WorkerAuthenticationError:
                logger.exception(
                    "worker heartbeat failed with authentication error",
                    extra={"heartbeat_attempt_count": self._heartbeat_attempt_count},
                )
                self.request_shutdown()
                raise
            except WorkerTransientError:
                logger.exception(
                    "worker heartbeat failed with transient error",
                    extra={"heartbeat_attempt_count": self._heartbeat_attempt_count},
                )
                await self._sleep_until_shutdown(self.next_claim_retry_interval_seconds())
                continue
            except Exception:
                logger.exception(
                    "worker heartbeat failed with unexpected error",
                    extra={"heartbeat_attempt_count": self._heartbeat_attempt_count},
                )
                await self._sleep_until_shutdown(self.next_claim_retry_interval_seconds())
                continue
            self._heartbeat_success_count += 1
            self._heartbeat_ready.set()
            logger.info(
                "worker heartbeat succeeded",
                extra={
                    "heartbeat_attempt_count": self._heartbeat_attempt_count,
                    "heartbeat_success_count": self._heartbeat_success_count,
                },
            )
            await self._sleep_until_shutdown(self._settings.worker_heartbeat_interval_seconds)

    async def _send_heartbeat_once(self) -> None:
        self._heartbeat_attempt_count += 1
        payload = self.build_worker_heartbeat_payload()
        logger.info(
            "worker heartbeat attempt starting",
            extra={
                "heartbeat_attempt_count": self._heartbeat_attempt_count,
                "heartbeat_success_count": self._heartbeat_success_count,
                "supported_job_types": payload["supported_job_types"],
                "effective_capabilities": payload["effective_capabilities"],
            },
        )
        await self._api_client.send_worker_heartbeat(payload)
        self._heartbeat_success_count += 1
        self._heartbeat_ready.set()

    async def _ensure_initial_heartbeat(self) -> None:
        if self._heartbeat_ready.is_set():
            logger.info(
                "worker runtime initial heartbeat already available",
                extra={"heartbeat_success_count": self._heartbeat_success_count},
            )
            return
        logger.info("worker runtime blocked waiting for first heartbeat")
        async with self._initial_heartbeat_lock:
            if self._heartbeat_ready.is_set():
                logger.info(
                    "worker runtime initial heartbeat became available while waiting for lock",
                    extra={"heartbeat_success_count": self._heartbeat_success_count},
                )
                return
            logger.info("worker runtime sending initial heartbeat inline")
            await self._send_heartbeat_once()
        logger.info(
            "worker runtime heartbeat gate released",
            extra={"heartbeat_success_count": self._heartbeat_success_count},
        )

    async def _wait_for_initial_heartbeat(self) -> None:
        if self._heartbeat_ready.is_set():
            return
        logger.info("worker runtime blocked waiting for first heartbeat")
        await self._heartbeat_ready.wait()
        logger.info(
            "worker runtime heartbeat gate released",
            extra={"heartbeat_success_count": self._heartbeat_success_count},
        )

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
            normalized_job_type = normalize_job_type(claimed_job.job_type)
            handler = self._handler_registry.handlers.get(normalized_job_type)
            logger.info(
                "dispatching claimed job",
                extra={
                    "job_id": str(claimed_job.job_id),
                    "raw_job_type": _bounded_job_type(claimed_job.job_type),
                    "normalized_job_type": _bounded_job_type(normalized_job_type),
                    "available_handler_names": sorted(self._handler_registry.handlers.keys()),
                    "registry_id": self._handler_registry.registry_id,
                    "lookup_success": handler is not None,
                },
            )
            if handler is None:
                raise JobExecutionError(
                    error_code="UNSUPPORTED_JOB_TYPE",
                    error_message=f"unsupported job type: {normalized_job_type}",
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
        if self._handler_registry.registry_id > 0 and not self._handler_registry.pending_retry:
            return
        prepared_handlers: dict[str, JobHandler] = {}
        effective_capabilities: set[str] = set()
        pending_retry = False
        python_script_prepare_status = "not_configured"
        for job_type, handler in self._configured_handlers.items():
            prepare = getattr(handler, "prepare", None)
            if callable(prepare):
                available = await prepare()
                if not available:
                    pending_retry = True
                    if job_type == "python_script":
                        python_script_prepare_status = str(
                            getattr(handler, "last_prepare_status", "unavailable")
                        )
                    continue
                handler_capabilities = getattr(handler, "effective_capabilities", [])
                effective_capabilities.update(str(item) for item in handler_capabilities)
                if job_type == "python_script":
                    python_script_prepare_status = str(
                        getattr(handler, "last_prepare_status", "ready")
                    )
            prepared_handlers[job_type] = handler
        next_registry = PreparedHandlerRegistry(
            registry_id=self._handler_registry.registry_id + 1,
            handlers=MappingProxyType(prepared_handlers),
            effective_capabilities=tuple(sorted(effective_capabilities)),
            pending_retry=pending_retry,
        )
        self._handler_registry = next_registry
        logger.info(
            "prepared worker handler registry",
            extra={
                "registry_id": next_registry.registry_id,
                "configured_handler_names": sorted(self._configured_handlers.keys()),
                "available_handler_names": sorted(next_registry.handlers.keys()),
                "enabled_executor_names": sorted(next_registry.handlers.keys()),
                "sandbox_image_configured": bool(
                    str(self._settings.sandbox_image_reference).strip()
                ),
                "sandbox_workspace_configured": bool(
                    str(self._settings.sandbox_workspace_root).strip()
                ),
                "python_script_registration_status": python_script_prepare_status,
                "pending_retry": pending_retry,
            },
        )

    def _normalize_handler_mapping(
        self,
        handlers: Mapping[str, JobHandler],
    ) -> Mapping[str, JobHandler]:
        normalized: dict[str, JobHandler] = {}
        for job_type, handler in handlers.items():
            normalized[normalize_job_type(job_type)] = handler
        return MappingProxyType(normalized)


def normalize_job_type(job_type: str) -> str:
    return str(job_type)


def _bounded_job_type(job_type: str) -> str:
    normalized = normalize_job_type(job_type)
    if len(normalized) <= 100:
        return normalized
    return f"{normalized[:97]}..."
