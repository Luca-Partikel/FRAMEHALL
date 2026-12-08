"""Application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from redis.asyncio import Redis

from framehall import __version__
from framehall.api.errors import register_error_handlers
from framehall.api.middleware import RequestIdMiddleware
from framehall.api.router import api_router
from framehall.config import Settings, get_settings
from framehall.db.session import create_engine, create_sessionmaker
from framehall.health.router import router as health_router
from framehall.logging import configure_logging

log = structlog.get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI application. Without ``settings`` they are read from the environment."""
    settings = settings or get_settings()
    configure_logging(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        redis = Redis.from_url(settings.redis_url.get_secret_value())
        app.state.engine = engine
        app.state.sessionmaker = create_sessionmaker(engine)
        app.state.redis = redis
        log.info(
            "framehall_started",
            version=__version__,
            environment=settings.environment,
            database=settings.database_url_redacted(),
        )
        try:
            yield
        finally:
            await redis.aclose()
            await engine.dispose()
            log.info("framehall_stopped")

    app = FastAPI(
        title="FRAMEHALL Core",
        version=__version__,
        lifespan=lifespan,
        openapi_url="/api/v1/openapi.json",
        docs_url="/api/docs",
        redoc_url=None,
    )
    app.state.settings = settings
    app.add_middleware(RequestIdMiddleware)
    register_error_handlers(app)
    app.include_router(health_router)
    app.include_router(api_router)
    return app
