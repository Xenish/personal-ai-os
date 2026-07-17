from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import SplitResult, urlsplit, urlunsplit

_TOKEN_PATTERNS = (
    re.compile(r"(?i)\b(?:bearer|token|secret)\b[=: ]+[A-Za-z0-9._\-+/=]+"),
    re.compile(r"(?i)\b(?:admin_api_token|worker_bearer_token|bootstrap_secret)\b[=: ]+\S+"),
)
_HOME_PREFIX_MARKERS = ("/Users/", "/home/", "/private/", "/var/folders/")


def redact_public_value(value: Any, *, home_directory: Path) -> Any:
    if isinstance(value, dict):
        return {
            str(key): redact_public_value(item, home_directory=home_directory)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact_public_value(item, home_directory=home_directory) for item in value]
    if isinstance(value, tuple):
        return [redact_public_value(item, home_directory=home_directory) for item in value]
    if isinstance(value, str):
        return redact_string(value, home_directory=home_directory)
    return value


def redact_string(value: str, *, home_directory: Path) -> str:
    redacted = _redact_url(value)
    redacted = _redact_tokens(redacted)
    redacted = _redact_home_path(redacted, home_directory=home_directory)
    return redacted


def _redact_tokens(value: str) -> str:
    redacted = value
    for pattern in _TOKEN_PATTERNS:
        redacted = pattern.sub(lambda match: _mask_token_like_fragment(match.group(0)), redacted)
    return redacted


def _mask_token_like_fragment(value: str) -> str:
    if "=" in value:
        prefix, _, _ = value.partition("=")
        return f"{prefix}=<redacted>"
    if ":" in value:
        prefix, _, _ = value.partition(":")
        return f"{prefix}:<redacted>"
    parts = value.split(" ", maxsplit=1)
    if len(parts) == 2:
        return f"{parts[0]} <redacted>"
    return "<redacted>"


def _redact_home_path(value: str, *, home_directory: Path) -> str:
    normalized_home = str(home_directory.expanduser())
    redacted = value
    if normalized_home and normalized_home != "/":
        redacted = redacted.replace(normalized_home, "<home>")
    for marker in _HOME_PREFIX_MARKERS:
        if marker in redacted:
            return "<redacted-path>"
    return redacted


def _redact_url(value: str) -> str:
    try:
        parsed = urlsplit(value)
    except ValueError:
        return value
    if not parsed.scheme or not parsed.netloc:
        return value
    hostname = parsed.hostname or ""
    port = f":{parsed.port}" if parsed.port is not None else ""
    if parsed.username or parsed.password:
        netloc = f"<redacted>@{hostname}{port}"
    else:
        netloc = parsed.netloc
    sanitized = SplitResult(
        scheme=parsed.scheme,
        netloc=netloc,
        path=parsed.path,
        query="<redacted>" if parsed.query else "",
        fragment="",
    )
    return urlunsplit(sanitized)
