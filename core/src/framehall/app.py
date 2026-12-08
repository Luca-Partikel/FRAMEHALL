"""Application factory."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from framehall import __version__
from framehall.api.errors import register_error_handlers
from framehall.api.middleware import (
    NoStoreMiddleware,
    RequestIdMiddleware,
    SecurityHeadersMiddleware,
)
from framehall.api.openapi import operation_id
from framehall.api.router import api_router
from framehall.auth.rate_limit import RateLimiter
from framehall.auth.setup import ensure_setup_token
from framehall.config import Settings, get_settings
from framehall.db.session import create_engine, create_sessionmaker
from framehall.events.bus import PUBLISHER, EventPublisher
from framehall.events.hub import EventHub
from framehall.health.router import router as health_router
from framehall.logging import configure_logging
from framehall.studio import StudioRoute, load_studio

log = structlog.get_logger(__name__)


async def _prepare_setup(
    settings: Settings, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    """Issue the first-run setup token if needed. Startup continues if this fails:
    the readiness check reports an unavailable or unmigrated database."""
    try:
        await ensure_setup_token(settings, sessionmaker)
    except (SQLAlchemyError, OSError) as exc:
        log.warning("setup_check_skipped", reason=type(exc).__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI application. Without ``settings`` they are read from the environment."""
    settings = settings or get_settings()
    configure_logging(settings)
    # Read before anything starts: a missing or broken Studio stops Core here.
    studio = load_studio(settings.studio_dir) if settings.studio_dir is not None else None

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        redis = Redis.from_url(settings.redis_url.get_secret_value())
        publisher = EventPublisher(redis)
        app.state.engine = engine
        # Every session publishes its events after commit (framehall.events).
        app.state.sessionmaker = create_sessionmaker(engine, info={PUBLISHER: publisher})
        app.state.redis = redis
        app.state.rate_limiter = RateLimiter(redis)
        app.state.event_publisher = publisher
        app.state.event_hub = EventHub(redis, app.state.sessionmaker)
        hub_task = asyncio.create_task(app.state.event_hub.run(), name="event-hub")
        await _prepare_setup(settings, app.state.sessionmaker)
        if settings.allows_plain_http_cookies:
            log.warning(
                "plain_http_cookies_allowed",
                cookie_secure=settings.effective_cookie_secure,
                hint="browser sessions may travel over plain HTTP; use HTTPS in production",
            )
        log.info(
            "framehall_started",
            version=__version__,
            environment=settings.environment,
            database=settings.database_url_redacted(),
        )
        try:
            yield
        finally:
            hub_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await hub_task
            await app.state.event_hub.hints.close()
            await publisher.drain()
            await redis.aclose()
            await engine.dispose()
            log.info("framehall_stopped")

    app = FastAPI(
        title="FRAMEHALL Core",
        version=__version__,
        lifespan=lifespan,
        openapi_url="/api/v1/openapi.json",
        # Off in production by default (Settings.api_docs); the OpenAPI document stays.
        docs_url="/api/docs" if settings.effective_api_docs else None,
        # Nothing signs in through Swagger UI; FastAPI would put this helper
        # outside /api, among the Studio's paths.
        swagger_ui_oauth2_redirect_url=None,
        redoc_url=None,
        generate_unique_id_function=operation_id,
    )
    app.state.settings = settings
    app.add_middleware(NoStoreMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestIdMiddleware)
    register_error_handlers(app)
    app.include_router(health_router)
    app.include_router(api_router)
    if studio is not None:
        # Last: it answers every other GET and HEAD outside /api and /health.
        app.router.routes.append(StudioRoute(studio))
        log.info("studio_served", files=len(studio.files))
    return app
