"""Health endpoints for container orchestration and the installer.

``/health/live`` only says the process serves requests. ``/health/ready``
checks the dependencies Core needs to serve traffic: PostgreSQL, Redis and a
database schema that matches the installed migrations.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Literal

import structlog
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall.db.migrations import database_revisions, script_heads

CHECK_TIMEOUT_SECONDS = 2.0

router = APIRouter(prefix="/health", tags=["health"])
log = structlog.get_logger(__name__)

CheckStatus = Literal["ok", "error"]


class LiveResponse(BaseModel):
    status: Literal["ok"] = "ok"


class CheckResult(BaseModel):
    status: CheckStatus
    detail: str | None = None


class ReadyResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, CheckResult]


@router.get("/live")
async def health_live() -> LiveResponse:
    return LiveResponse()


async def _check_database(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


async def _check_redis(redis: Redis) -> None:
    await redis.ping()


async def _check_migrations(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        current = sorted(await database_revisions(connection))
    expected = sorted(script_heads())
    if current != expected:
        msg = "database schema does not match the installed migrations"
        raise RuntimeError(msg)


async def _run_check(name: str, check: Callable[[], Awaitable[None]]) -> CheckResult:
    try:
        async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
            await check()
    except TimeoutError:
        log.warning("readiness_check_failed", check=name, reason="timeout")
        return CheckResult(status="error", detail="timed out")
    except Exception as exc:
        log.warning("readiness_check_failed", check=name, reason=type(exc).__name__)
        # The client sees a generic reason only; the log has the exception type.
        return CheckResult(status="error", detail="unavailable")
    return CheckResult(status="ok")


@router.get("/ready", response_model=ReadyResponse, responses={503: {"model": ReadyResponse}})
async def health_ready(request: Request) -> JSONResponse:
    engine: AsyncEngine = request.app.state.engine
    redis: Redis = request.app.state.redis
    database, cache, migrations = await asyncio.gather(
        _run_check("database", lambda: _check_database(engine)),
        _run_check("redis", lambda: _check_redis(redis)),
        _run_check("migrations", lambda: _check_migrations(engine)),
    )
    checks = {"database": database, "redis": cache, "migrations": migrations}
    is_ready = all(result.status == "ok" for result in checks.values())
    body = ReadyResponse(status="ready" if is_ready else "not_ready", checks=checks)
    return JSONResponse(body.model_dump(exclude_none=True), status_code=200 if is_ready else 503)
