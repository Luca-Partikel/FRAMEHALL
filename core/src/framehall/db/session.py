"""Async engine and session handling."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import structlog
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine as _create_async_engine

from framehall.config import Settings

log = structlog.get_logger(__name__)


def load_json(value: str) -> Any:
    """``json.loads`` for JSON read from the database; ``None`` for JSON Python refuses.

    PostgreSQL keeps integers of any length and any nesting, while ``json.loads``
    refuses integers of more than 4300 digits and recurses once per level.
    Rows that a restricted role writes (the downloader's jobs) could hold such a
    value, and reading them must not fail (Security JA-7). The value is not
    logged. A ``None`` read is never written back: JSONB columns are not
    tracked for changes in place.
    """
    try:
        return json.loads(value)
    except (ValueError, RecursionError):
        log.warning("json_undecodable", length=len(value))
        return None


def create_engine(settings: Settings) -> AsyncEngine:
    return _create_async_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=True,
        # Bound values (token hashes, user names) stay out of exception messages and logs.
        hide_parameters=True,
        pool_size=10,
        max_overflow=10,
        json_deserializer=load_json,
    )


def create_sessionmaker(
    engine: AsyncEngine, *, info: dict[str, Any] | None = None
) -> async_sessionmaker[AsyncSession]:
    """Sessions of ``engine``; each starts with a copy of ``info`` in ``Session.info``
    (the API's event publisher, see ``framehall.events``)."""
    return async_sessionmaker(engine, expire_on_commit=False, info=info)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request, rolled back if not committed."""
    sessionmaker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    async with sessionmaker() as session:
        yield session
