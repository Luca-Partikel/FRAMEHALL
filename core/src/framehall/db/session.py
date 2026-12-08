"""Async engine and session handling."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine as _create_async_engine

from framehall.config import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    return _create_async_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=True,
        # Bound values (token hashes, user names) stay out of exception messages and logs.
        hide_parameters=True,
        pool_size=10,
        max_overflow=10,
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
