from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from personal_ai_os.api.app import create_app
from personal_ai_os.domain.tools.types import ToolBindingType
from personal_ai_os.persistence.db import DatabaseSessionFactory
from personal_ai_os.persistence.models.audit import AuditEvent
from personal_ai_os.persistence.models.jobs import Job, JobArtifact, JobAttempt
from personal_ai_os.persistence.models.tools import (
    ToolActiveVersion,
    ToolDefinition,
    ToolExecutionBinding,
    ToolVersion,
)
from personal_ai_os.persistence.models.workers import (
    Worker,
    WorkerCredential,
    WorkerHeartbeat,
    WorkerPairing,
)
from personal_ai_os.settings import Settings


@asynccontextmanager
async def api_client() -> AsyncIterator[AsyncClient]:
    app = create_app()
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        yield client


async def clear_worker_job_state(settings: Settings) -> None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        for model in (
            JobArtifact,
            AuditEvent,
            JobAttempt,
            Job,
            WorkerHeartbeat,
            WorkerCredential,
            WorkerPairing,
            Worker,
        ):
            await session.execute(delete(model))
        await session.commit()
    await db_factory.engine.dispose()


async def ensure_native_echo_tool_state(settings: Settings) -> None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        definition = await session.scalar(
            select(ToolDefinition).where(ToolDefinition.tool_id == "echo").limit(1)
        )
        if definition is None:
            raise AssertionError("native echo tool definition is missing")

        active = await session.get(ToolActiveVersion, definition.id)
        if active is None:
            latest_version = await session.scalar(
                select(ToolVersion)
                .where(ToolVersion.tool_definition_id == definition.id)
                .order_by(ToolVersion.created_at.desc(), ToolVersion.id.desc())
                .limit(1)
            )
            if latest_version is None:
                raise AssertionError("native echo tool version is missing")
            active = ToolActiveVersion(
                tool_definition_id=definition.id,
                active_tool_version_id=latest_version.id,
                enabled=True,
            )
            session.add(active)
            await session.flush()

        version = await session.get(ToolVersion, active.active_tool_version_id)
        if version is None:
            raise AssertionError("active echo tool version row is missing")

        binding = await session.scalar(
            select(ToolExecutionBinding)
            .where(ToolExecutionBinding.tool_version_id == version.id)
            .limit(1)
        )
        if binding is None:
            session.add(
                ToolExecutionBinding(
                    id=uuid.uuid4(),
                    tool_version_id=version.id,
                    binding_type=ToolBindingType.ECHO_JOB,
                    job_type="echo",
                    execution_profile=None,
                )
            )
        else:
            binding.binding_type = ToolBindingType.ECHO_JOB
            binding.job_type = "echo"
            binding.execution_profile = None

        active.enabled = True
        await session.commit()
    await db_factory.engine.dispose()


async def break_native_echo_tool_state(settings: Settings) -> None:
    db_factory = DatabaseSessionFactory(settings.database_url)
    async with db_factory.session() as session:
        definition = await session.scalar(
            select(ToolDefinition).where(ToolDefinition.tool_id == "echo").limit(1)
        )
        assert definition is not None
        active = await session.get(ToolActiveVersion, definition.id)
        assert active is not None
        active.enabled = False
        binding = await session.scalar(
            select(ToolExecutionBinding)
            .where(ToolExecutionBinding.tool_version_id == active.active_tool_version_id)
            .limit(1)
        )
        assert binding is not None
        binding.binding_type = ToolBindingType.PYTHON_SCRIPT_DRAFT_ARTIFACT_ENQUEUE
        binding.execution_profile = "python-safe-offline-v1"
        await session.commit()
    await db_factory.engine.dispose()
