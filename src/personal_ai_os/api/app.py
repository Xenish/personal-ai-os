from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from personal_ai_os.api.middleware import TrustedProxyHeadersMiddleware
from personal_ai_os.api.operator_web import install_operator_web
from personal_ai_os.api.routes.artifacts import router as artifacts_router
from personal_ai_os.api.routes.health import router as health_router
from personal_ai_os.api.routes.jobs import router as jobs_router
from personal_ai_os.api.routes.operator import router as operator_router
from personal_ai_os.api.routes.worker_pairings import router as worker_pairings_router
from personal_ai_os.api.routes.workers import router as workers_router
from personal_ai_os.application.services.health import HealthService
from personal_ai_os.artifacts.store import LocalFilesystemArtifactStore
from personal_ai_os.persistence.db import DatabaseSessionFactory
from personal_ai_os.settings import Settings


def create_app() -> FastAPI:
    settings = Settings()
    db_factory = DatabaseSessionFactory(settings)
    artifact_store = LocalFilesystemArtifactStore(settings.artifact_storage_root_path)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        await app.state.db_factory.engine.dispose()

    app = FastAPI(title="Personal AI OS Core API", lifespan=lifespan)
    app.state.settings = settings
    app.state.db_factory = db_factory
    app.state.artifact_store = artifact_store
    app.state.health_service = HealthService(
        db_factory=db_factory,
        artifact_store=artifact_store,
    )

    if settings.trusted_proxy_count > 0:
        app.add_middleware(
            TrustedProxyHeadersMiddleware,
            trusted_proxy_count=settings.trusted_proxy_count,
        )

    if settings.allowed_hosts:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allowed_origins,
        allow_credentials=bool(settings.cors_allowed_origins),
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "X-Admin-Token",
            "X-Lease-Token",
        ],
    )

    app.include_router(artifacts_router)
    app.include_router(health_router)
    app.include_router(jobs_router)
    app.include_router(operator_router)
    app.include_router(worker_pairings_router)
    app.include_router(workers_router)
    install_operator_web(app)
    return app
