from __future__ import annotations

import base64
import json
import uuid
from dataclasses import dataclass
from datetime import datetime

from personal_ai_os.application.errors import InvalidRequestError


@dataclass(frozen=True)
class CursorPage:
    limit: int
    cursor: str | None


@dataclass(frozen=True)
class DecodedCursor:
    created_at: datetime
    resource_id: uuid.UUID


def normalize_page_size(
    *,
    requested_limit: int | None,
    default_limit: int,
    max_limit: int,
) -> int:
    limit = default_limit if requested_limit is None else requested_limit
    if limit < 1 or limit > max_limit:
        raise InvalidRequestError(f"limit must be between 1 and {max_limit}")
    return limit


def encode_cursor(*, created_at: datetime, resource_id: uuid.UUID) -> str:
    payload = json.dumps(
        {
            "created_at": created_at.isoformat(),
            "resource_id": str(resource_id),
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii")


def decode_cursor(cursor: str | None) -> DecodedCursor | None:
    if cursor is None:
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(cursor.encode("ascii")))
        created_at = datetime.fromisoformat(str(payload["created_at"]))
        resource_id = uuid.UUID(str(payload["resource_id"]))
    except Exception as exc:  # pragma: no cover - exercised through API/service tests
        raise InvalidRequestError("invalid cursor") from exc
    if created_at.tzinfo is None:
        raise InvalidRequestError("invalid cursor")
    return DecodedCursor(created_at=created_at, resource_id=resource_id)
