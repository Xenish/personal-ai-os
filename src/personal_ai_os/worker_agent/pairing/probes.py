from __future__ import annotations

import subprocess
from dataclasses import dataclass


@dataclass(frozen=True)
class CommandExecutionResult:
    argv: tuple[str, ...]
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool
    truncated: bool
    error_message: str | None = None


class CommandRunner:
    def run(
        self,
        argv: list[str],
        *,
        timeout_seconds: float,
        maximum_output_bytes: int,
    ) -> CommandExecutionResult:
        try:
            completed = subprocess.run(
                argv,
                capture_output=True,
                check=False,
                encoding="utf-8",
                errors="replace",
                shell=False,
                timeout=timeout_seconds,
            )
        except FileNotFoundError:
            return CommandExecutionResult(
                argv=tuple(argv),
                exit_code=None,
                stdout="",
                stderr="",
                timed_out=False,
                truncated=False,
                error_message="command not found",
            )
        except subprocess.TimeoutExpired as exc:
            stdout = _coerce_output(exc.stdout)
            stderr = _coerce_output(exc.stderr)
            truncated_stdout, stdout_truncated = _truncate(stdout, maximum_output_bytes)
            truncated_stderr, stderr_truncated = _truncate(stderr, maximum_output_bytes)
            return CommandExecutionResult(
                argv=tuple(argv),
                exit_code=None,
                stdout=truncated_stdout,
                stderr=truncated_stderr,
                timed_out=True,
                truncated=stdout_truncated or stderr_truncated,
                error_message="command timed out",
            )

        stdout, stdout_truncated = _truncate(completed.stdout, maximum_output_bytes)
        stderr, stderr_truncated = _truncate(completed.stderr, maximum_output_bytes)
        return CommandExecutionResult(
            argv=tuple(argv),
            exit_code=completed.returncode,
            stdout=stdout,
            stderr=stderr,
            timed_out=False,
            truncated=stdout_truncated or stderr_truncated,
            error_message=None,
        )


def _coerce_output(value: bytes | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _truncate(value: str, maximum_output_bytes: int) -> tuple[str, bool]:
    encoded = value.encode("utf-8", errors="replace")
    if len(encoded) <= maximum_output_bytes:
        return value, False
    return encoded[:maximum_output_bytes].decode("utf-8", errors="replace"), True
