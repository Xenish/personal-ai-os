from __future__ import annotations

import os
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import asyncpg
import pytest
from sqlalchemy.engine import URL, make_url

from personal_ai_os.settings import Settings

EXPECTED_HEAD = "0009_skill_registry_v1a"
EXPECTED_TABLES = {
    "alembic_version",
    "approvals",
    "audit_events",
    "job_artifacts",
    "job_attempts",
    "job_logs",
    "jobs",
    "skill_active_versions",
    "skill_definitions",
    "skill_resources",
    "skill_tool_bindings",
    "skill_versions",
    "tool_active_versions",
    "tool_definitions",
    "tool_execution_bindings",
    "tool_versions",
    "worker_credentials",
    "worker_heartbeats",
    "worker_pairings",
    "workers",
}
EXPECTED_JOB_ATTEMPT_STATES = [
    "created",
    "assigned",
    "running",
    "completed",
    "failed",
    "interrupted",
    "expired",
    "cancelled",
]
REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def migration_database_urls(settings: Settings) -> Iterator[tuple[str, str]]:
    app_url = make_url(settings.database_url)
    admin_url = app_url.set(database="postgres")
    database_name = f"personal_ai_os_migration_{uuid.uuid4().hex}"
    test_url = app_url.set(database=database_name)

    async def create_database() -> None:
        conn = await asyncpg.connect(_asyncpg_dsn(admin_url))
        try:
            await conn.execute(f'DROP DATABASE IF EXISTS "{database_name}"')
            await conn.execute(f'CREATE DATABASE "{database_name}" OWNER "{app_url.username}"')
        finally:
            await conn.close()

    async def drop_database() -> None:
        conn = await asyncpg.connect(_asyncpg_dsn(admin_url))
        try:
            await conn.execute(
                "SELECT pg_terminate_backend(pid) "
                "FROM pg_stat_activity "
                "WHERE datname = $1 AND pid <> pg_backend_pid()",
                database_name,
            )
            await conn.execute(f'DROP DATABASE IF EXISTS "{database_name}"')
        finally:
            await conn.close()

    import asyncio

    asyncio.run(create_database())
    try:
        yield test_url.render_as_string(hide_password=False), _asyncpg_dsn(test_url)
    finally:
        asyncio.run(drop_database())


def test_fresh_database_upgrades_to_head(
    migration_database_urls: tuple[str, str],
) -> None:
    alembic_url, database_dsn = migration_database_urls

    _run_alembic(alembic_url, "upgrade", "head")

    assert _run_alembic(alembic_url, "heads") == f"{EXPECTED_HEAD} (head)"
    assert _run_alembic(alembic_url, "current") == f"{EXPECTED_HEAD} (head)"
    _assert_schema_at_head(database_dsn)


def test_head_downgrades_to_base_and_upgrades_back(
    migration_database_urls: tuple[str, str],
) -> None:
    alembic_url, database_dsn = migration_database_urls

    _run_alembic(alembic_url, "upgrade", "head")
    _run_alembic(alembic_url, "downgrade", "base")
    _assert_schema_at_base(database_dsn)
    _run_alembic(alembic_url, "upgrade", "head")
    _assert_schema_at_head(database_dsn)


def test_single_step_round_trip_is_reversible(
    migration_database_urls: tuple[str, str],
) -> None:
    alembic_url, database_dsn = migration_database_urls

    _run_alembic(alembic_url, "upgrade", "head")
    _run_alembic(alembic_url, "downgrade", "-1")
    assert _run_alembic(alembic_url, "current") == "0008_tool_registry_v1a"
    _assert_skill_registry_schema_absent(database_dsn)
    _run_alembic(alembic_url, "upgrade", "head")
    _assert_schema_at_head(database_dsn)


def test_repeated_round_trips_remain_stable(
    migration_database_urls: tuple[str, str],
) -> None:
    alembic_url, database_dsn = migration_database_urls

    for _ in range(2):
        _run_alembic(alembic_url, "upgrade", "head")
        _assert_schema_at_head(database_dsn)
        _run_alembic(alembic_url, "downgrade", "-1")
        _run_alembic(alembic_url, "upgrade", "head")
        _assert_schema_at_head(database_dsn)
        _run_alembic(alembic_url, "downgrade", "base")
        _assert_schema_at_base(database_dsn)


def test_active_attempt_partial_unique_index_enforces_one_live_attempt(
    migration_database_urls: tuple[str, str],
) -> None:
    alembic_url, database_dsn = migration_database_urls

    _run_alembic(alembic_url, "upgrade", "head")

    import asyncio

    asyncio.run(_assert_partial_index_behavior(database_dsn))


def _run_alembic(database_url: str, *args: str) -> str:
    env = os.environ.copy()
    env["DATABASE_URL"] = database_url
    env["ALEMBIC_DATABASE_URL"] = database_url
    completed = subprocess.run(
        ["uv", "run", "alembic", *args],
        cwd=REPO_ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=True,
    )
    return completed.stdout.strip()


def _asyncpg_dsn(url: str | URL) -> str:
    normalized = url if isinstance(url, URL) else make_url(url)
    return normalized.render_as_string(hide_password=False).replace(
        "+asyncpg",
        "",
    )


def _assert_schema_at_head(database_dsn: str) -> None:
    import asyncio

    async def inner() -> None:
        conn = await asyncpg.connect(database_dsn)
        try:
            version_rows = await conn.fetch("SELECT * FROM alembic_version")
            assert [row["version_num"] for row in version_rows] == [EXPECTED_HEAD]

            tables = await conn.fetch(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
            )
            assert {row["tablename"] for row in tables} == EXPECTED_TABLES

            labels = await conn.fetch(
                """
                SELECT enumlabel
                FROM pg_type t
                JOIN pg_enum e ON t.oid = e.enumtypid
                JOIN pg_namespace n ON n.oid = t.typnamespace
                WHERE n.nspname = 'public' AND typname = 'job_attempt_state'
                ORDER BY enumsortorder
                """
            )
            assert [row["enumlabel"] for row in labels] == EXPECTED_JOB_ATTEMPT_STATES

            artifact_labels = await conn.fetch(
                """
                SELECT enumlabel
                FROM pg_type t
                JOIN pg_enum e ON t.oid = e.enumtypid
                JOIN pg_namespace n ON n.oid = t.typnamespace
                WHERE n.nspname = 'public' AND typname = 'artifact_role'
                ORDER BY enumsortorder
                """
            )
            assert [row["enumlabel"] for row in artifact_labels] == ["input", "output"]

            indexes = await conn.fetch(
                """
                SELECT indexdef
                FROM pg_indexes
                WHERE schemaname = 'public' AND indexname = 'uq_job_attempts_active_job'
                """
            )
            assert len(indexes) == 1
            indexdef = indexes[0]["indexdef"]
            assert "assigned" in indexdef
            assert "running" in indexdef

            job_columns = await conn.fetch(
                """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'jobs'
                """
            )
            assert "execution_profile" in {row["column_name"] for row in job_columns}

            artifact_columns = await conn.fetch(
                """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'job_artifacts'
                """
            )
            assert "idempotency_key" in {row["column_name"] for row in artifact_columns}

            tool_ids = await conn.fetch("SELECT tool_id FROM tool_definitions ORDER BY tool_id")
            assert [row["tool_id"] for row in tool_ids] == ["echo", "python_script"]

            hashes = await conn.fetch(
                "SELECT immutable_manifest_hash FROM tool_versions ORDER BY immutable_manifest_hash"
            )
            assert len(hashes) == 2
            assert all(len(row["immutable_manifest_hash"]) == 64 for row in hashes)

            skill_ids = await conn.fetch("SELECT skill_id FROM skill_definitions ORDER BY skill_id")
            assert [row["skill_id"] for row in skill_ids] == ["code_review_basic"]

            skill_hashes = await conn.fetch(
                "SELECT immutable_package_hash FROM skill_versions ORDER BY immutable_package_hash"
            )
            assert len(skill_hashes) == 1
            assert all(len(row["immutable_package_hash"]) == 64 for row in skill_hashes)
        finally:
            await conn.close()

    asyncio.run(inner())


def _assert_schema_at_base(database_dsn: str) -> None:
    import asyncio

    async def inner() -> None:
        conn = await asyncpg.connect(database_dsn)
        try:
            version_rows = await conn.fetch("SELECT * FROM alembic_version")
            assert version_rows == []

            tables = await conn.fetch(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
            )
            assert [row["tablename"] for row in tables] == ["alembic_version"]

            enum_rows = await conn.fetch(
                """
                SELECT typname
                FROM pg_type t
                JOIN pg_namespace n ON n.oid = t.typnamespace
                WHERE n.nspname = 'public'
                  AND typname IN (
                    'artifact_role',
                    'job_attempt_state',
                    'job_state',
                    'worker_state',
                    'worker_pairing_state',
                    'trust_level',
                    'approval_state'
                  )
                """
            )
            assert enum_rows == []
        finally:
            await conn.close()

    asyncio.run(inner())


def _assert_artifact_service_schema_absent(database_dsn: str) -> None:
    import asyncio

    async def inner() -> None:
        conn = await asyncpg.connect(database_dsn)
        try:
            indexes = await conn.fetch(
                """
                SELECT indexname
                FROM pg_indexes
                WHERE schemaname = 'public' AND indexname = 'uq_job_attempts_active_job'
                """
            )
            assert len(indexes) == 1

            artifact_enum = await conn.fetch(
                """
                SELECT typname
                FROM pg_type t
                JOIN pg_namespace n ON n.oid = t.typnamespace
                WHERE n.nspname = 'public' AND typname = 'artifact_role'
                """
            )
            assert artifact_enum == []

            artifact_columns = await conn.fetch(
                """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'job_artifacts'
                ORDER BY column_name
                """
            )
            names = {row["column_name"] for row in artifact_columns}
            assert "artifact_type" in names
            assert "uri" in names
            assert "storage_key" not in names
        finally:
            await conn.close()

    asyncio.run(inner())


def _assert_operator_control_api_schema_absent(database_dsn: str) -> None:
    import asyncio

    async def inner() -> None:
        conn = await asyncpg.connect(database_dsn)
        try:
            worker_columns = await conn.fetch(
                """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'workers'
                """
            )
            worker_column_names = {row["column_name"] for row in worker_columns}
            assert "approved_capabilities" not in worker_column_names
            assert "agent_version" not in worker_column_names

            pairing_tables = await conn.fetch(
                """
                SELECT tablename
                FROM pg_tables
                WHERE schemaname = 'public' AND tablename = 'worker_pairings'
                """
            )
            assert pairing_tables == []

            pairing_enum = await conn.fetch(
                """
                SELECT typname
                FROM pg_type t
                JOIN pg_namespace n ON n.oid = t.typnamespace
                WHERE n.nspname = 'public' AND typname = 'worker_pairing_state'
                """
            )
            assert pairing_enum == []
        finally:
            await conn.close()

    asyncio.run(inner())


def _assert_tool_registry_schema_absent(database_dsn: str) -> None:
    import asyncio

    async def inner() -> None:
        conn = await asyncpg.connect(database_dsn)
        try:
            tool_tables = await conn.fetch(
                """
                SELECT tablename
                FROM pg_tables
                WHERE schemaname = 'public'
                  AND tablename IN (
                    'tool_definitions',
                    'tool_versions',
                    'tool_execution_bindings',
                    'tool_active_versions'
                  )
                """
            )
            assert tool_tables == []

            tool_enums = await conn.fetch(
                """
                SELECT typname
                FROM pg_type t
                JOIN pg_namespace n ON n.oid = t.typnamespace
                WHERE n.nspname = 'public'
                  AND typname IN (
                    'tool_execution_location',
                    'tool_binding_type',
                    'tool_risk_level',
                    'tool_approval_policy',
                    'tool_deprecation_state'
                  )
                """
            )
            assert tool_enums == []
        finally:
            await conn.close()

    asyncio.run(inner())


def _assert_skill_registry_schema_absent(database_dsn: str) -> None:
    import asyncio

    async def inner() -> None:
        conn = await asyncpg.connect(database_dsn)
        try:
            skill_tables = await conn.fetch(
                """
                SELECT tablename
                FROM pg_tables
                WHERE schemaname = 'public'
                  AND tablename IN (
                    'skill_definitions',
                    'skill_versions',
                    'skill_active_versions',
                    'skill_tool_bindings',
                    'skill_resources'
                  )
                """
            )
            assert skill_tables == []

            skill_enums = await conn.fetch(
                """
                SELECT typname
                FROM pg_type t
                JOIN pg_namespace n ON n.oid = t.typnamespace
                WHERE n.nspname = 'public'
                  AND typname IN (
                    'skill_kind',
                    'imported_source_format',
                    'skill_deprecation_state',
                    'skill_resource_kind'
                  )
                """
            )
            assert skill_enums == []
        finally:
            await conn.close()

    asyncio.run(inner())


async def _assert_partial_index_behavior(database_dsn: str) -> None:
    conn = await asyncpg.connect(database_dsn)
    try:
        worker_id = uuid.uuid4()
        job_id = uuid.uuid4()
        attempt_one = uuid.uuid4()
        attempt_two = uuid.uuid4()
        attempt_three = uuid.uuid4()
        attempt_four = uuid.uuid4()

        await conn.execute(
            """
            INSERT INTO workers (
                id, display_name, public_key, state, trust_level, capabilities,
                approved_capabilities, allowed_job_types, max_concurrent_jobs
            )
            VALUES (
                $1,
                'worker-a',
                NULL,
                'online',
                'standard',
                '[]'::jsonb,
                '[]'::jsonb,
                '[]'::jsonb,
                1
            )
            """,
            worker_id,
        )
        await conn.execute(
            """
            INSERT INTO jobs (
                id, job_type, state, priority, payload, required_capabilities,
                required_trust_level, max_attempts
            )
            VALUES ($1, 'echo', 'queued', 1, '{}'::jsonb, '[]'::jsonb, 'standard', 3)
            """,
            job_id,
        )
        await conn.execute(
            """
            INSERT INTO job_attempts (
                id, job_id, worker_id, attempt_number, state,
                lease_token_hash, lease_expires_at
            )
            VALUES ($1, $2, $3, 1, 'assigned', 'hash-1', now() + interval '1 minute')
            """,
            attempt_one,
            job_id,
            worker_id,
        )

        with pytest.raises(asyncpg.UniqueViolationError):
            await conn.execute(
                """
                INSERT INTO job_attempts (
                    id, job_id, worker_id, attempt_number, state,
                    lease_token_hash, lease_expires_at
                )
                VALUES ($1, $2, $3, 2, 'running', 'hash-2', now() + interval '1 minute')
                """,
                attempt_two,
                job_id,
                worker_id,
            )

        await conn.execute(
            "UPDATE job_attempts SET state = 'completed', finished_at = now() WHERE id = $1",
            attempt_one,
        )
        await conn.execute(
            """
            INSERT INTO job_attempts (
                id, job_id, worker_id, attempt_number, state,
                lease_token_hash, lease_expires_at
            )
            VALUES ($1, $2, $3, 2, 'assigned', 'hash-3', now() + interval '1 minute')
            """,
            attempt_three,
            job_id,
            worker_id,
        )
        await conn.execute(
            "UPDATE job_attempts SET state = 'failed', finished_at = now() WHERE id = $1",
            attempt_three,
        )
        await conn.execute(
            """
            INSERT INTO job_attempts (
                id, job_id, worker_id, attempt_number, state,
                lease_token_hash, lease_expires_at
            )
            VALUES ($1, $2, $3, 3, 'running', 'hash-4', now() + interval '1 minute')
            """,
            attempt_four,
            job_id,
            worker_id,
        )
    finally:
        await conn.close()
