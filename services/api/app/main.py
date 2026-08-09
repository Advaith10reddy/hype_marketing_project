"""FastAPI application factory.

Route modules stay thin; everything cross-cutting (logging context, error shape, CORS) is wired here.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.config import get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import RequestContextMiddleware, configure_logging
from app.modules.analytics.router import public_router as links_router
from app.modules.analytics.router import router as analytics_router
from app.modules.approvals.router import router as approvals_router
from app.modules.assets.router import router as assets_router
from app.modules.calendars.router import router as calendars_router
from app.modules.catalog.router import router as catalog_router
from app.modules.decisioning.router import router as decisioning_router
from app.modules.generation.router import router as generation_router
from app.modules.health.router import router as health_router
from app.modules.identity.router import auth_router
from app.modules.identity.router import router as identity_router
from app.modules.ingestion.router import router as ingestion_router
from app.modules.integrations.configuration_router import router as ai_configuration_router
from app.modules.optimization.router import router as optimization_router
from app.modules.publishing.router import router as publishing_router
from app.workers.router import router as workers_router

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    logger.info(
        "service_starting",
        extra={"env": settings.env.value, "version": settings.version},
    )
    if settings.dev_bypass_enabled:
        logger.warning("dev_auth_bypass_enabled")
    yield
    logger.info("service_stopping")


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title="PourCast API",
        version=settings.version,
        description=(
            "Backend for the PourCast social-media automation platform. "
            "Every publishing path is gated by human approval; see the compliance documentation."
        ),
        docs_url="/docs" if settings.is_local else None,
        redoc_url=None,
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    app.add_middleware(RequestContextMiddleware)

    if settings.cors_origins:
        from starlette.middleware.cors import CORSMiddleware

        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Request-ID", "X-Idempotency-Key"],
            expose_headers=["X-Request-ID"],
        )

    register_exception_handlers(app)

    app.include_router(health_router)
    # Unauthenticated by design: this is where a session begins.
    app.include_router(auth_router)
    app.include_router(identity_router)
    app.include_router(catalog_router)
    app.include_router(ingestion_router)
    app.include_router(ai_configuration_router)
    app.include_router(calendars_router)
    app.include_router(assets_router)
    app.include_router(generation_router)
    app.include_router(decisioning_router)
    app.include_router(approvals_router)
    app.include_router(publishing_router)
    app.include_router(analytics_router)
    app.include_router(optimization_router)
    # Unauthenticated by design: this is the link in the client's social bio.
    app.include_router(links_router)
    app.include_router(workers_router)

    if settings.is_local:
        # Local development only: serve uploaded media so the asset library has working URLs without
        # a GCS bucket. Deployed environments serve media from the bucket/CDN.
        from pathlib import Path

        from starlette.staticfiles import StaticFiles

        media_root = Path(settings.media_local_dir).resolve()
        media_root.mkdir(parents=True, exist_ok=True)
        app.mount("/media", StaticFiles(directory=media_root), name="media")

    return app


app = create_app()
