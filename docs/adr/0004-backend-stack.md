# ADR-0004: Backend stack

- Status: Accepted
- Date: 2026-12-08
- Owner: Backend

## Decision

- Python 3.13 (Debian 13 "trixie" ships 3.13; images use `python:3.13-slim-trixie`).
- FastAPI + Pydantic v2 for the API and OpenAPI generation; Uvicorn as server.
- SQLAlchemy 2 (async, asyncpg driver) and Alembic migrations; PostgreSQL 17
  (the version in Debian 13).
- `redis` (redis-py asyncio) for signalling, pub/sub, rate limits. The server
  shipped in Compose files is Valkey 8 (BSD-3-Clause, protocol compatible);
  Redis 7.2+ works as well. Redis 7.4 and later changed to source-available
  licences, which is why the default is Valkey.
- structlog for structured JSON logging.
- argon2-cffi for Argon2id password and PIN hashing.
- uv for environments and the lock file (`core/uv.lock` is committed).
- Quality gates: ruff (lint + format), mypy `--strict`, pytest with
  pytest-asyncio against real PostgreSQL and Redis (no SQLite substitutes).

## Alternatives considered

- Django: batteries included, but sync-first ORM and heavier for an API-only
  service with WebSockets and streaming.
- Litestar: comparable to FastAPI; smaller ecosystem and fewer contributors
  familiar with it.
- Poetry: works, but uv is faster and covers Python version management.
- SQLModel: thin layer over SQLAlchemy, lags behind SQLAlchemy 2 features.

## Consequences

Contributors need Docker (or local PostgreSQL and Redis) to run the test
suite. Exact dependency versions live in `core/uv.lock`.
