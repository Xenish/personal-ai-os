from __future__ import annotations

from pathlib import Path
from typing import Any

from personal_ai_os.worker_agent.diagnostics.redaction import redact_public_value


def redact_pairing_value(value: Any, *, home_directory: Path) -> Any:
    return redact_public_value(value, home_directory=home_directory)


def redact_command_argv(argv: list[str], *, home_directory: Path) -> list[str]:
    redacted: list[str] = []
    redact_next = False
    for item in argv:
        if redact_next:
            redacted.append("<redacted>")
            redact_next = False
            continue
        if item in {"-w", "--password", "--secret"}:
            redacted.append(item)
            redact_next = True
            continue
        redacted.append(str(redact_pairing_value(item, home_directory=home_directory)))
    return redacted
