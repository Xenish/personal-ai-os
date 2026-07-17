from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from personal_ai_os.application.services.tool_registry import (
    ToolRegistryService,
    _tool_audit,
)
from personal_ai_os.persistence.repositories.tool_registry import (
    ToolListItemRecord,
    ToolMutationRecord,
)
from personal_ai_os.settings import Settings


@pytest.mark.asyncio
async def test_enable_tool_noop_is_idempotent() -> None:
    session = MagicMock()
    session.commit = AsyncMock()
    service = ToolRegistryService(session=session, settings=Settings())

    definition = SimpleNamespace(id=uuid4(), tool_id="echo", created_at="2026-07-16T12:00:00Z")
    active_version = SimpleNamespace(
        id=uuid4(),
        version="1.0.0",
        name="Echo Tool",
        description="Echoes a message safely.",
        risk_level="low",
        execution_location="worker_job_system",
        required_worker_capabilities=[],
        required_trust_level="standard",
        input_schema={},
        output_schema={},
        permission_scopes=[],
        approval_policy="none",
        timeout_seconds=30,
        resource_limits={},
        implementation_version="seed",
        provenance={"source": "seed"},
        deprecation_state="active",
        immutable_manifest_hash="a" * 64,
    )
    active_pointer = SimpleNamespace(enabled=True, active_tool_version_id=active_version.id)
    binding = SimpleNamespace(
        binding_type="echo_job",
        job_type="echo",
        execution_profile=None,
    )

    repository = SimpleNamespace(
        get_tool_mutation_record_for_update=AsyncMock(
            return_value=ToolMutationRecord(
                definition=definition,
                active_pointer=active_pointer,
                active_version=active_version,
            )
        ),
        get_tool_by_tool_id=AsyncMock(
            return_value=ToolListItemRecord(
                definition=definition,
                active_version=active_version,
                binding=binding,
                enabled=True,
            )
        ),
    )
    service._repository = repository

    result = await service.enable_tool("echo")

    assert result["enabled"] is True
    session.add.assert_not_called()
    session.commit.assert_not_awaited()


def test_tool_audit_uses_safe_metadata_only() -> None:
    event = _tool_audit(
        "tool_version_activated",
        tool_id="python_script",
        payload={
            "tool_id": "python_script",
            "previous_active_version": "1.0.0",
            "new_active_version": "1.1.0",
        },
    )

    assert event.event_type == "tool_version_activated"
    assert event.actor_type == "admin"
    assert event.actor_id == "admin"
    assert event.resource_type == "tool"
    assert event.resource_id == "python_script"
    assert "schema" not in str(event.payload).lower()
    assert "secret" not in str(event.payload).lower()
