from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from personal_ai_os.settings import Settings


def create_engine(settings: Settings | str) -> AsyncEngine:
    if isinstance(settings, Settings):
        runtime_settings = settings
        database_url = settings.database_url
    else:
        runtime_settings = None
        database_url = settings
    connect_args: dict[str, object] = {}
    engine_kwargs: dict[str, object] = {
        "pool_pre_ping": True,
    }
    url = make_url(database_url)

    if url.drivername.startswith("postgresql"):
        connect_args["server_settings"] = {
            "application_name": _postgres_application_name(runtime_settings),
            "timezone": "UTC",
        }
        if runtime_settings is not None:
            engine_kwargs.update(
                pool_size=runtime_settings.db_pool_size,
                max_overflow=runtime_settings.db_max_overflow,
                pool_timeout=runtime_settings.db_pool_timeout_seconds,
            )

    if connect_args:
        engine_kwargs["connect_args"] = connect_args

    return create_async_engine(database_url, **engine_kwargs)


class DatabaseSessionFactory:
    def __init__(self, settings: Settings | str) -> None:
        self._engine = create_engine(settings)
        self._sessionmaker = async_sessionmaker(
            bind=self._engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

    @property
    def engine(self) -> AsyncEngine:
        return self._engine

    @asynccontextmanager
    async def session(self, *, bind: AsyncConnection | None = None) -> AsyncIterator[AsyncSession]:
        sessionmaker = (
            self._sessionmaker
            if bind is None
            else async_sessionmaker(
                bind=bind,
                class_=AsyncSession,
                expire_on_commit=False,
            )
        )
        async with sessionmaker() as session:
            yield session


async def probe_database(engine: AsyncEngine) -> int:
    async with engine.connect() as connection:
        result = await connection.execute(text("SELECT 1"))
        return int(result.scalar_one())


def _postgres_application_name(settings: Settings | None) -> str:
    if settings is None:
        return "personal-ai-os"
    return f"personal-ai-os/{settings.app_env}"
