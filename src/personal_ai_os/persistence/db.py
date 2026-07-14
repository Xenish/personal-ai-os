from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def create_engine(database_url: str) -> AsyncEngine:
    return create_async_engine(database_url, pool_pre_ping=True)


class DatabaseSessionFactory:
    def __init__(self, database_url: str) -> None:
        self._engine = create_engine(database_url)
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
