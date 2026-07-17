from __future__ import annotations

import fcntl
import os
from dataclasses import dataclass
from pathlib import Path

from personal_ai_os.worker_agent.supervisor.errors import (
    SupervisorError,
    SupervisorErrorCode,
)


@dataclass(slots=True)
class SupervisorLockHandle:
    path: Path
    file_descriptor: int

    def release(self) -> None:
        try:
            fcntl.flock(self.file_descriptor, fcntl.LOCK_UN)
        finally:
            os.close(self.file_descriptor)


class SupervisorLockManager:
    def acquire(self, path: Path) -> SupervisorLockHandle:
        _reject_symlink_path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        file_descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(file_descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            os.close(file_descriptor)
            raise SupervisorError(
                code=SupervisorErrorCode.SUPERVISOR_LOCKED,
                message="supervisor lock is already held",
            ) from exc
        os.ftruncate(file_descriptor, 0)
        os.write(file_descriptor, str(os.getpid()).encode("utf-8"))
        return SupervisorLockHandle(path=path, file_descriptor=file_descriptor)


def _reject_symlink_path(path: Path) -> None:
    for candidate in (path.parent, path):
        if candidate.exists() and candidate.is_symlink():
            raise SupervisorError(
                code=SupervisorErrorCode.STALE_LOCK_ERROR,
                message="supervisor lock path must not be symlinked",
            )
