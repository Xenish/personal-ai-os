from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, cast

from personal_ai_os.application.services.jobs import (
    ExpiredAttemptRecoveryResult,
    WorkerExecutionStateReconciliationResult,
    WorkerLivenessReconciliationResult,
)
from personal_ai_os.maintenance.runtime import MaintenanceRunResult, MaintenanceRuntime
from personal_ai_os.settings import Settings


@dataclass
class _FakeEngine:
    disposed: bool = False

    async def dispose(self) -> None:
        self.disposed = True


@dataclass
class _FakeDbFactory:
    engine: _FakeEngine


class _ControlledMaintenanceRuntime(MaintenanceRuntime):
    def __init__(
        self,
        settings: Settings,
        *,
        db_factory: _FakeDbFactory,
        started: asyncio.Event,
        release: asyncio.Event,
    ) -> None:
        super().__init__(settings=settings, db_factory=db_factory)
        self._started = started
        self._release = release
        self.iteration_count = 0

    async def run_once(self) -> MaintenanceRunResult:
        self.iteration_count += 1
        self._started.set()
        await self._release.wait()
        return MaintenanceRunResult(
            lock_acquired=True,
            recovery_result=ExpiredAttemptRecoveryResult(
                recovered_attempt_count=0,
                requeued_job_count=0,
                failed_job_count=0,
            ),
            reconciliation_result=WorkerExecutionStateReconciliationResult(
                reconciled_worker_count=0
            ),
            liveness_result=WorkerLivenessReconciliationResult(reconciled_worker_count=0),
        )


async def test_maintenance_runtime_graceful_shutdown_finishes_inflight_iteration(
    settings: Settings,
) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    db_factory = _FakeDbFactory(engine=_FakeEngine())
    runtime = _ControlledMaintenanceRuntime(
        settings=settings,
        db_factory=cast(Any, db_factory),
        started=started,
        release=release,
    )

    task = asyncio.create_task(runtime.run())
    await started.wait()
    runtime.request_shutdown()
    release.set()
    await task

    assert runtime.iteration_count == 1
    assert db_factory.engine.disposed is True
