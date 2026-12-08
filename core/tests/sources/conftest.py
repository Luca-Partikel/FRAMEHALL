"""Fixtures for Source Manager tests. No network access: DNS is faked."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from framehall.db.session import create_sessionmaker


class FakeResolver:
    """Answers DNS lookups from a fixed table and records every query."""

    def __init__(self, answers: Mapping[str, Sequence[str]] | None = None) -> None:
        self.answers: dict[str, list[str]] = {
            host: list(addresses) for host, addresses in (answers or {}).items()
        }
        self.queries: list[tuple[str, int]] = []

    async def __call__(self, host: str, port: int) -> Sequence[str]:
        self.queries.append((host, port))
        if host not in self.answers:
            raise OSError(f"no answer for {host}")
        return self.answers[host]


@pytest.fixture
def resolver() -> FakeResolver:
    return FakeResolver(
        {
            "videos.example.com": ["93.184.215.14", "2606:2800:21f:cb07:6820:80da:af6b:8b2c"],
            "media.example.org": ["93.184.215.15"],
            "rebind.example.com": ["93.184.215.14", "127.0.0.1"],
            "metadata.example.com": ["169.254.169.254"],
            "lan.example.com": ["192.168.1.20"],
            "mapped.example.com": ["::ffff:10.0.0.1"],
            "zone.example.com": ["fe80::1%eth0"],
            "empty.example.com": [],
            "garbage.example.com": ["not-an-address"],
        }
    )


# Database fixtures for the download manager (real PostgreSQL, see tests/conftest.py).


@pytest.fixture
async def source_tables(db_engine: AsyncEngine) -> AsyncIterator[None]:
    """Empty source, job and library tables before and after the test."""
    await _truncate_source_tables(db_engine)
    yield
    await _truncate_source_tables(db_engine)


async def _truncate_source_tables(db_engine: AsyncEngine) -> None:
    async with db_engine.begin() as connection:
        await connection.execute(
            text(
                "TRUNCATE source_downloads, source_providers, source_import_roots,"
                " source_tasks, source_subscriptions, source_subscription_items, jobs,"
                " libraries CASCADE"
            )
        )


@pytest.fixture
def sessions(db_engine: AsyncEngine, source_tables: None) -> async_sessionmaker[AsyncSession]:
    return create_sessionmaker(db_engine)
