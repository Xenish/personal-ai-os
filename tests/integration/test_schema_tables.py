from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import AsyncEngine

from personal_ai_os.persistence.db import create_engine
from personal_ai_os.settings import Settings


async def test_core_tables_exist(settings: Settings) -> None:
    engine = create_engine(settings.database_url)

    try:
        table_names = await _get_table_names(engine)
    finally:
        await engine.dispose()

    assert {
        "approvals",
        "audit_events",
        "job_artifacts",
        "job_attempts",
        "job_logs",
        "jobs",
        "worker_credentials",
        "worker_heartbeats",
        "worker_pairings",
        "workers",
    }.issubset(table_names)


async def test_workers_jobs_and_attempts_have_expected_columns(settings: Settings) -> None:
    engine = create_engine(settings.database_url)

    try:
        columns_by_table = await _get_columns_by_table(
            engine,
            table_names=["workers", "jobs", "job_attempts", "job_artifacts"],
        )
    finally:
        await engine.dispose()

    assert {
        "id",
        "display_name",
        "public_key",
        "state",
        "trust_level",
        "capabilities",
        "approved_capabilities",
        "allowed_job_types",
        "max_concurrent_jobs",
        "agent_version",
        "last_heartbeat_at",
        "created_at",
        "approved_at",
        "disabled_at",
    }.issubset(columns_by_table["workers"])
    assert {
        "id",
        "job_type",
        "state",
        "priority",
        "payload",
        "result",
        "execution_profile",
        "required_capabilities",
        "required_trust_level",
        "max_attempts",
        "available_at",
        "created_at",
        "started_at",
        "completed_at",
    }.issubset(columns_by_table["jobs"])
    assert {
        "id",
        "job_id",
        "worker_id",
        "attempt_number",
        "state",
        "lease_token_hash",
        "lease_expires_at",
        "started_at",
        "finished_at",
        "error_code",
        "error_message",
    }.issubset(columns_by_table["job_attempts"])
    assert {
        "id",
        "job_id",
        "attempt_id",
        "role",
        "logical_path",
        "storage_key",
        "content_type",
        "size_bytes",
        "sha256",
        "idempotency_key",
        "metadata_json",
        "created_at",
    }.issubset(columns_by_table["job_artifacts"])


async def test_job_attempts_reference_jobs_separately(settings: Settings) -> None:
    engine = create_engine(settings.database_url)

    try:
        foreign_keys = await _get_foreign_keys(engine, table_name="job_attempts")
    finally:
        await engine.dispose()

    assert any(
        foreign_key["referred_table"] == "jobs" and foreign_key["constrained_columns"] == ["job_id"]
        for foreign_key in foreign_keys
    )


async def _get_table_names(engine: AsyncEngine) -> set[str]:
    def sync_get_table_names(sync_engine: object) -> set[str]:
        inspector = inspect(sync_engine)
        return set(inspector.get_table_names())

    async with engine.connect() as connection:
        return await connection.run_sync(sync_get_table_names)


async def _get_columns_by_table(
    engine: AsyncEngine,
    table_names: list[str],
) -> dict[str, set[str]]:
    def sync_get_columns(sync_engine: object) -> dict[str, set[str]]:
        inspector = inspect(sync_engine)
        return {
            table_name: {column["name"] for column in inspector.get_columns(table_name)}
            for table_name in table_names
        }

    async with engine.connect() as connection:
        return await connection.run_sync(sync_get_columns)


async def _get_foreign_keys(
    engine: AsyncEngine,
    table_name: str,
) -> list[dict[str, object]]:
    def sync_get_foreign_keys(sync_engine: object) -> list[dict[str, object]]:
        inspector = inspect(sync_engine)
        return list(inspector.get_foreign_keys(table_name))

    async with engine.connect() as connection:
        return await connection.run_sync(sync_get_foreign_keys)
