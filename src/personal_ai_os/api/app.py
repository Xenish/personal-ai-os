from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from personal_ai_os.api.routes.artifacts import router as artifacts_router
from personal_ai_os.api.routes.health import router as health_router
from personal_ai_os.api.routes.jobs import router as jobs_router
from personal_ai_os.api.routes.workers import router as workers_router
from personal_ai_os.application.services.health import HealthService
from personal_ai_os.artifacts.store import LocalFilesystemArtifactStore
from personal_ai_os.persistence.db import DatabaseSessionFactory
from personal_ai_os.settings import Settings


def create_app() -> FastAPI:
    settings = Settings()
    db_factory = DatabaseSessionFactory(settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        await app.state.db_factory.engine.dispose()

    app = FastAPI(title="Personal AI OS Core API", lifespan=lifespan)
    app.state.settings = settings
    app.state.db_factory = db_factory
    app.state.artifact_store = LocalFilesystemArtifactStore(settings.artifact_storage_root)
    app.state.health_service = HealthService()
    app.include_router(artifacts_router)
    app.include_router(health_router)
    app.include_router(jobs_router)
    app.include_router(workers_router)
    return app
