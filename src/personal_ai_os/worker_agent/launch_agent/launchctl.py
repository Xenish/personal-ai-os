from __future__ import annotations

import re
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from personal_ai_os.worker_agent.diagnostics.redaction import redact_string
from personal_ai_os.worker_agent.launch_agent.errors import (
    LaunchAgentError,
    LaunchAgentErrorCode,
)
from personal_ai_os.worker_agent.launch_agent.models import (
    LaunchctlCommandResult,
    LaunchctlResultCategory,
    LaunchctlServiceState,
)

_PID_PATTERN = re.compile(r"\bpid\s*=\s*(\d+)")
_LAST_EXIT_PATTERN = re.compile(r"\blast exit code\s*=\s*(-?\d+)")
_STATE_PATTERN = re.compile(r"\bstate\s*=\s*([A-Za-z_]+)")


class LaunchctlAdapter(Protocol):
    def bootstrap(self, *, domain: str, plist_path: str) -> LaunchctlCommandResult: ...

    def bootout(self, *, domain: str, plist_path: str) -> LaunchctlCommandResult: ...

    def kickstart(self, *, domain: str, label: str) -> LaunchctlCommandResult: ...

    def print_service(self, *, domain: str, label: str) -> LaunchctlServiceState: ...


class SubprocessLaunchctlAdapter:
    def __init__(self, *, timeout_seconds: float = 5.0) -> None:
        self._timeout_seconds = timeout_seconds

    def bootstrap(self, *, domain: str, plist_path: str) -> LaunchctlCommandResult:
        return self._run(
            ["launchctl", "bootstrap", domain, plist_path],
            operation="bootstrap",
            target=plist_path,
        )

    def bootout(self, *, domain: str, plist_path: str) -> LaunchctlCommandResult:
        return self._run(
            ["launchctl", "bootout", domain, plist_path],
            operation="bootout",
            target=plist_path,
        )

    def kickstart(self, *, domain: str, label: str) -> LaunchctlCommandResult:
        return self._run(
            ["launchctl", "kickstart", "-k", f"{domain}/{label}"],
            operation="kickstart",
            target=f"{domain}/{label}",
        )

    def print_service(self, *, domain: str, label: str) -> LaunchctlServiceState:
        result = self._run(
            ["launchctl", "print", f"{domain}/{label}"],
            operation="print",
            target=f"{domain}/{label}",
        )
        if not result.ok:
            return LaunchctlServiceState(loaded=False)
        pid_match = _PID_PATTERN.search(result.stdout)
        exit_match = _LAST_EXIT_PATTERN.search(result.stdout)
        state_match = _STATE_PATTERN.search(result.stdout)
        return LaunchctlServiceState(
            loaded=True,
            pid=None if pid_match is None else int(pid_match.group(1)),
            last_exit_code=(None if exit_match is None else int(exit_match.group(1))),
            raw_state=None if state_match is None else state_match.group(1).lower(),
        )

    def _run(
        self,
        argv: Sequence[str],
        *,
        operation: str,
        target: str,
    ) -> LaunchctlCommandResult:
        try:
            completed = subprocess.run(
                list(argv),
                capture_output=True,
                check=False,
                encoding="utf-8",
                errors="replace",
                shell=False,
                timeout=self._timeout_seconds,
            )
        except FileNotFoundError as exc:
            raise LaunchAgentError(
                code=LaunchAgentErrorCode.LAUNCHCTL_UNAVAILABLE,
                message="launchctl is unavailable",
            ) from exc
        except subprocess.TimeoutExpired as exc:
            return LaunchctlCommandResult(
                ok=False,
                command=list(argv),
                operation=operation,
                target=target,
                category=LaunchctlResultCategory.TIMEOUT,
                stdout=_redact_output(exc.stdout),
                stderr=_redact_output(exc.stderr),
                timed_out=True,
            )
        stdout = _redact_output(completed.stdout)
        stderr = _redact_output(completed.stderr)
        return LaunchctlCommandResult(
            ok=completed.returncode == 0,
            command=list(argv),
            operation=operation,
            target=target,
            category=_classify_launchctl_result(
                exit_code=completed.returncode,
                stdout=stdout,
                stderr=stderr,
            ),
            exit_code=completed.returncode,
            stdout=stdout,
            stderr=stderr,
            timed_out=False,
        )


def _redact_output(value: bytes | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    return redact_string(value, home_directory=Path.home())


def _classify_launchctl_result(
    *,
    exit_code: int,
    stdout: str,
    stderr: str,
) -> LaunchctlResultCategory:
    if exit_code == 0:
        return LaunchctlResultCategory.SUCCESS
    normalized = f"{stdout}\n{stderr}".lower()
    if "already loaded" in normalized:
        return LaunchctlResultCategory.ALREADY_LOADED
    if "could not find service" in normalized or "service not found" in normalized:
        return LaunchctlResultCategory.SERVICE_NOT_FOUND
    if "no such process" in normalized or "not loaded" in normalized:
        return LaunchctlResultCategory.NOT_LOADED
    if "disabled" in normalized:
        return LaunchctlResultCategory.SERVICE_DISABLED
    if "i/o error" in normalized or "input/output error" in normalized:
        return LaunchctlResultCategory.IO_ERROR
    if "permission denied" in normalized or "operation not permitted" in normalized:
        return LaunchctlResultCategory.PERMISSION_ERROR
    if "domain" in normalized and "error" in normalized:
        return LaunchctlResultCategory.PERMISSION_ERROR
    return LaunchctlResultCategory.GENERIC_FAILURE
