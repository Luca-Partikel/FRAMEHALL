from __future__ import annotations

import httpx

from framehall import __version__


async def test_system_info(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/system/info")
    assert response.status_code == 200
    assert response.json() == {
        "product": "FRAMEHALL",
        "version": __version__,
        "api_version": "v1",
        "server_name": "FRAMEHALL",
    }


async def test_openapi_is_served_under_v1(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    assert "/api/v1/system/info" in paths
    assert "/health/ready" in paths
