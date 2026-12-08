from __future__ import annotations

import httpx

from framehall.app import create_app
from tests.conftest import SettingsFactory, open_client

UNREACHABLE_REDIS = "redis://127.0.0.1:1/0"
UNREACHABLE_DATABASE = "postgresql+asyncpg://framehall:framehall@127.0.0.1:1/framehall"


async def test_live(client: httpx.AsyncClient) -> None:
    response = await client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_ready_when_all_dependencies_are_up(client: httpx.AsyncClient) -> None:
    response = await client.get("/health/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert {name: check["status"] for name, check in body["checks"].items()} == {
        "database": "ok",
        "redis": "ok",
        "migrations": "ok",
    }


async def test_not_ready_when_redis_is_unreachable(make_settings: SettingsFactory) -> None:
    app = create_app(make_settings(redis_url=UNREACHABLE_REDIS))
    async for client in open_client(app):
        response = await client.get("/health/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["redis"] == {"status": "error", "detail": "unavailable"}
    assert body["checks"]["database"]["status"] == "ok"


async def test_not_ready_when_database_is_unreachable(make_settings: SettingsFactory) -> None:
    app = create_app(make_settings(database_url=UNREACHABLE_DATABASE))
    async for client in open_client(app):
        response = await client.get("/health/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["checks"]["database"]["status"] == "error"
    assert body["checks"]["migrations"]["status"] == "error"
    assert body["checks"]["redis"]["status"] == "ok"
    # No connection details leak into the response.
    assert "127.0.0.1" not in response.text
