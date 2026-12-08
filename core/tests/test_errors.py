from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI, Query

from framehall.api.errors import AppError
from tests.conftest import open_client

PROBLEM = "application/problem+json"


@pytest.fixture
async def error_client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async def needs_int(limit: int = Query(ge=1, le=10)) -> dict[str, int]:
        return {"limit": limit}

    async def explodes() -> None:
        msg = "database password is hunter2"
        raise RuntimeError(msg)

    async def conflict() -> None:
        raise AppError(409, "library_exists", "A library with this name already exists.")

    app.add_api_route("/test/needs-int", needs_int, methods=["GET"])
    app.add_api_route("/test/explodes", explodes, methods=["GET"])
    app.add_api_route("/test/conflict", conflict, methods=["GET"])
    async for client in open_client(app, raise_app_exceptions=False):
        yield client


async def test_unknown_route_is_problem_json(error_client: httpx.AsyncClient) -> None:
    response = await error_client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    assert response.headers["content-type"] == PROBLEM
    assert response.json() == {
        "type": "about:blank",
        "title": "Not Found",
        "status": 404,
        "code": "not_found",
    }


async def test_wrong_method(error_client: httpx.AsyncClient) -> None:
    response = await error_client.post("/health/live")
    assert response.status_code == 405
    assert response.json()["code"] == "method_not_allowed"
    assert response.headers["allow"] == "GET"


async def test_validation_error_shape(error_client: httpx.AsyncClient) -> None:
    response = await error_client.get("/test/needs-int", params={"limit": "abc"})
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "validation_error"
    assert body["errors"][0]["field"] == "query.limit"
    assert body["errors"][0]["message"]
    assert "abc" not in response.text  # input values are not echoed


async def test_app_error(error_client: httpx.AsyncClient) -> None:
    response = await error_client.get("/test/conflict")
    assert response.status_code == 409
    assert response.json() == {
        "type": "about:blank",
        "title": "Conflict",
        "status": 409,
        "code": "library_exists",
        "detail": "A library with this name already exists.",
    }


async def test_unhandled_error_does_not_leak(error_client: httpx.AsyncClient) -> None:
    response = await error_client.get("/test/explodes", headers={"X-Request-ID": "req-500"})
    assert response.status_code == 500
    assert response.headers["content-type"] == PROBLEM
    assert response.json()["code"] == "internal_error"
    assert "hunter2" not in response.text
    assert "RuntimeError" not in response.text
    assert response.headers["x-request-id"] == "req-500"


async def test_request_id_is_echoed(error_client: httpx.AsyncClient) -> None:
    response = await error_client.get("/health/live", headers={"X-Request-ID": "abc-123"})
    assert response.headers["x-request-id"] == "abc-123"


async def test_invalid_request_id_is_replaced(error_client: httpx.AsyncClient) -> None:
    response = await error_client.get(
        "/health/live", headers={"X-Request-ID": "bad id\twith spaces"}
    )
    generated = response.headers["x-request-id"]
    assert generated != "bad id\twith spaces"
    assert len(generated) == 32


async def test_request_id_is_generated(error_client: httpx.AsyncClient) -> None:
    first = await error_client.get("/health/live")
    second = await error_client.get("/health/live")
    assert first.headers["x-request-id"] != second.headers["x-request-id"]
