"""Fixtures and helpers for job framework tests (real PostgreSQL and Redis)."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

import pytest
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from framehall.db.session import create_sessionmaker
from framehall.jobs.models import Job, JobEvent, JobState
from framehall.jobs.types import JobTypeRegistry
from framehall.jobs.worker import Worker, WorkerConfig


class Note(BaseModel):
    text: str = "hello"


class Echo(BaseModel):
    text: str


@pytest.fixture(autouse=True)
async def clean_jobs(db_engine: AsyncEngine) -> AsyncIterator[None]:
    await _truncate(db_engine)
    yield
    await _truncate(db_engine)


async def _truncate(db_engine: AsyncEngine) -> None:
    async with db_engine.begin() as connection:
        await connection.execute(text("TRUNCATE jobs CASCADE"))


@pytest.fixture
def sessionmaker(db_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return create_sessionmaker(db_engine)


@pytest.fixture
async def redis(redis_url: str) -> AsyncIterator[Redis]:
    client = Redis.from_url(redis_url)
    try:
        yield client
    finally:
        await client.aclose()


@pytest.fixture
def registry() -> JobTypeRegistry:
    """A registry of its own per test, so test job types never clash."""
    return JobTypeRegistry()


def fast_config(**overrides: Any) -> WorkerConfig:
    values: dict[str, Any] = {
        "queues": {"default": 1},
        "lease": timedelta(seconds=1.5),
        "poll_interval": 0.05,
        "shutdown_grace": 5.0,
        "retention": None,
        "progress_interval": 1.0,
    }
    values.update(overrides)
    return WorkerConfig(**values)


@asynccontextmanager
async def running(worker: Worker) -> AsyncIterator[asyncio.Event]:
    """Run ``worker`` in the background; stop it (and wait for it) on exit."""
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run(stop))
    try:
        yield stop
    finally:
        stop.set()
        await asyncio.wait_for(task, 15)


async def load(sessionmaker: async_sessionmaker[AsyncSession], job_id: uuid.UUID) -> Job:
    async with sessionmaker() as db:
        return await db.get_one(Job, job_id)


async def wait_until(
    condition: Callable[[], Any], *, within: float = 10.0, interval: float = 0.02
) -> None:
    deadline = time.monotonic() + within
    while True:
        result = condition()
        if asyncio.iscoroutine(result):
            result = await result
        if result:
            return
        if time.monotonic() > deadline:
            msg = "condition not met in time"
            raise AssertionError(msg)
        await asyncio.sleep(interval)


async def wait_for_state(
    sessionmaker: async_sessionmaker[AsyncSession],
    job_id: uuid.UUID,
    state: JobState,
    *,
    within: float = 10.0,
) -> Job:
    async def reached() -> bool:
        return (await load(sessionmaker, job_id)).state == state

    await wait_until(reached, within=within)
    return await load(sessionmaker, job_id)


async def events(
    sessionmaker: async_sessionmaker[AsyncSession], job_id: uuid.UUID
) -> list[JobEvent]:
    async with sessionmaker() as db:
        rows = await db.scalars(
            select(JobEvent).where(JobEvent.job_id == job_id).order_by(JobEvent.id)
        )
        return list(rows)


async def transitions(
    sessionmaker: async_sessionmaker[AsyncSession], job_id: uuid.UUID
) -> list[str]:
    return [event.to_state.value for event in await events(sessionmaker, job_id)]
