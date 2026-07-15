from __future__ import annotations

from typing import Any

FORBIDDEN_RESPONSE_KEYS = {
    "credential_hash",
    "token_hash",
    "lease_token",
    "lease_token_hash",
    "pairing_code_hash",
    "bootstrap_secret_hash",
    "storage_key",
}


def sanitize_mapping(value: dict[str, Any]) -> dict[str, Any]:
    sanitized: dict[str, Any] = {}
    for key, raw_value in value.items():
        if key in FORBIDDEN_RESPONSE_KEYS:
            continue
        safe_value = sanitize_value(raw_value)
        if safe_value is None:
            continue
        sanitized[key] = safe_value
    return sanitized


def sanitize_value(value: Any) -> Any | None:
    if isinstance(value, dict):
        return sanitize_mapping(value)
    if isinstance(value, list):
        sanitized_items = [sanitize_value(item) for item in value]
        return [item for item in sanitized_items if item is not None]
    if isinstance(value, str):
        if _looks_like_local_filesystem_path(value):
            return None
        return value
    return value


def _looks_like_local_filesystem_path(value: str) -> bool:
    return (
        value.startswith("/Users/")
        or value.startswith("/private/")
        or value.startswith("/var/folders/")
    )
