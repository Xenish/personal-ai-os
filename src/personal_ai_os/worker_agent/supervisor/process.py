from __future__ import annotations

import asyncio
import signal
from collections.abc import Sequence
from typing import Protocol, cast


class ProcessHandle(Protocol):
    pid: int
    returncode: int | None
    stdout: asyncio.StreamReader | None
    stderr: asyncio.StreamReader | None

    async def wait(self) -> int: ...

    def send_signal(self, signal_number: int) -> None: ...

    def kill(self) -> None: ...


class ProcessLauncher(Protocol):
    async def launch(
        self,
        *,
        argv: Sequence[str],
        cwd: str,
        env: dict[str, str],
    ) -> ProcessHandle: ...


class AsyncioProcessLauncher:
    async def launch(
        self,
        *,
        argv: Sequence[str],
        cwd: str,
        env: dict[str, str],
    ) -> ProcessHandle:
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=cwd,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            close_fds=True,
        )
        return cast(ProcessHandle, process)


class ProcessSignaler(Protocol):
    def terminate(self, process: ProcessHandle) -> None: ...

    def force_kill(self, process: ProcessHandle) -> None: ...


class DefaultProcessSignaler:
    def terminate(self, process: ProcessHandle) -> None:
        process.send_signal(signal.SIGTERM)

    def force_kill(self, process: ProcessHandle) -> None:
        process.kill()
