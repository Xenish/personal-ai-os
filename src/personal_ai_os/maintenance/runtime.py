from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from personal_ai_os.application.services.jobs import (
    ExpiredAttemptRecoveryResult,
    JobLeasingService,
    WorkerExecutionStateReconciliationResult,
    WorkerLivenessReconciliationResult,
)
from personal_ai_os.persistence.db import DatabaseSessionFactory
from personal_ai_os.settings import Settings


@dataclass(frozen=True)
class MaintenanceRunResult:
    lock_acquired: bool
    recovery_result: ExpiredAttemptRecoveryResult
    reconciliation_result: WorkerExecutionStateReconciliationResult
    liveness_result: WorkerLivenessReconciliationResult


class MaintenanceRuntime:
    def __init__(
        self,
        settings: Settings,
        *,
        db_factory: DatabaseSessionFactory | None = None,
        sleep_func: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._settings = settings
        self._db_factory = db_factory or DatabaseSessionFactory(settings.database_url)
        self._sleep = sleep_func or asyncio.sleep
        self._running = True
        self._shutdown_requested = asyncio.Event()

    async def run(self) -> None:
        try:
            while self._running:
                await self.run_once()
                await self._sleep_until_shutdown(self._settings.maintenance_loop_interval_seconds)
        finally:
            await self._db_factory.engine.dispose()

    async def run_once(self) -> MaintenanceRunResult:
        async with self._db_factory.engine.connect() as connection:
            async with self._db_factory.session(bind=connection) as session:
                service = JobLeasingService(session=session, settings=self._settings)
                lock_key = self._settings.maintenance_advisory_lock_key
                lock_acquired = await service.try_acquire_maintenance_advisory_lock(lock_key)
                if not lock_acquired:
                    await session.rollback()
                    return MaintenanceRunResult(
                        lock_acquired=False,
                        recovery_result=ExpiredAttemptRecoveryResult(
                            recovered_attempt_count=0,
                            requeued_job_count=0,
                            failed_job_count=0,
                        ),
                        reconciliation_result=WorkerExecutionStateReconciliationResult(
                            reconciled_worker_count=0
                        ),
                        liveness_result=WorkerLivenessReconciliationResult(
                            reconciled_worker_count=0
                        ),
                    )

                try:
                    recovery_result = await service.recover_expired_attempts(
                        limit=self._settings.maintenance_recovery_batch_size
                    )
                    reconciliation_result = await service.reconcile_stale_worker_execution_states(
                        limit=self._settings.maintenance_stale_reconcile_batch_size
                    )
                    liveness_result = await service.reconcile_worker_heartbeat_liveness(
                        limit=self._settings.maintenance_worker_liveness_batch_size
                    )
                    return MaintenanceRunResult(
                        lock_acquired=True,
                        recovery_result=recovery_result,
                        reconciliation_result=reconciliation_result,
                        liveness_result=liveness_result,
                    )
                finally:
                    await service.release_maintenance_advisory_lock(lock_key)

    def request_shutdown(self) -> None:
        self._running = False
        self._shutdown_requested.set()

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
