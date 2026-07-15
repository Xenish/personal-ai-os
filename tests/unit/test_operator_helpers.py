from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from personal_ai_os.application.errors import InvalidRequestError
from personal_ai_os.application.pagination import decode_cursor, encode_cursor, normalize_page_size
from personal_ai_os.application.redaction import sanitize_mapping
from personal_ai_os.application.services.operator import (
    _serialize_worker_item,
    _validate_policy_inputs,
)
from personal_ai_os.domain.workers.types import TrustLevel, WorkerState


def test_cursor_round_trip() -> None:
    created_at = datetime.now(UTC).replace(microsecond=123456)
    resource_id = uuid.uuid4()

    encoded = encode_cursor(created_at=created_at, resource_id=resource_id)
    decoded = decode_cursor(encoded)

    assert decoded is not None
    assert decoded.created_at == created_at
    assert decoded.resource_id == resource_id


def test_invalid_cursor_is_rejected() -> None:
    with pytest.raises(InvalidRequestError):
        decode_cursor("not-a-cursor")


def test_max_page_size_enforcement() -> None:
    with pytest.raises(InvalidRequestError):
        normalize_page_size(requested_limit=101, default_limit=25, max_limit=100)


def test_sensitive_projection_removes_forbidden_fields() -> None:
    sanitized = sanitize_mapping(
        {
            "credential_hash": "secret",
            "storage_key": "internal",
            "public": "ok",
            "nested": {"bootstrap_secret_hash": "x", "kept": "y"},
            "path": "/Users/test/private.txt",
        }
    )

    assert "credential_hash" not in sanitized
    assert "storage_key" not in sanitized
    assert sanitized["public"] == "ok"
    assert sanitized["nested"] == {"kept": "y"}
    assert "path" not in sanitized


def test_worker_policy_validation_rejects_invalid_inputs() -> None:
    with pytest.raises(InvalidRequestError):
        _validate_policy_inputs(
            allowed_job_types=["echo", ""],
            approved_capabilities=["python"],
            max_concurrent_jobs=1,
        )


def test_worker_effective_slots_are_derived_from_active_attempts() -> None:
    worker = SimpleNamespace(
        id=uuid.uuid4(),
        display_name="m5-primary",
        state=WorkerState.BUSY,
        trust_level=TrustLevel.STANDARD,
        capabilities=["python", "docker"],
        approved_capabilities=["python"],
        allowed_job_types=["python_script_job"],
        max_concurrent_jobs=2,
        last_heartbeat_at=None,
        created_at=datetime.now(UTC),
        approved_at=datetime.now(UTC),
        agent_version="1.0.0",
    )
    item = SimpleNamespace(worker=worker, active_attempt_count=1)

    serialized = _serialize_worker_item(item)

    assert serialized["effective_capabilities"] == ["python"]
    assert serialized["available_execution_slots"] == 1
