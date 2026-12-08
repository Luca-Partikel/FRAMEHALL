"""What a client relies on when it connects to a FRAMEHALL server.

These checks run in both modes. They hold for the Core skeleton today; the
Phase 1 flows (setup, login, users, profiles, events) are added as the
Backend work packages land.
"""

from __future__ import annotations

import re
import secrets

import httpx

from framehall_e2e.stack import Stack

API_PREFIX = "/api/v1/"
HEALTH_PREFIX = "/health/"


def test_liveness(api: httpx.Client) -> None:
    response = api.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readiness_reports_every_dependency(api: httpx.Client) -> None:
    response = api.get("/health/ready")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ready"
    assert {name: check["status"] for name, check in body["checks"].items()} == {
        "database": "ok",
        "redis": "ok",
        "migrations": "ok",
    }


def test_client_can_identify_the_server(api: httpx.Client, stack: Stack) -> None:
    response = api.get("/api/v1/system/info")
    assert response.status_code == 200
    info = response.json()
    assert info["product"] == "FRAMEHALL"
    assert info["api_version"] == "v1"
    assert info["version"]
    if stack.server_name is not None:
        assert info["server_name"] == stack.server_name


def test_request_id_is_returned_and_no_server_banner(api: httpx.Client) -> None:
    generated = api.get("/api/v1/system/info")
    assert re.fullmatch(r"[A-Za-z0-9._-]{1,64}", generated.headers["x-request-id"])
    assert "server" not in generated.headers

    own_id = f"e2e-{secrets.token_hex(8)}"
    echoed = api.get("/api/v1/system/info", headers={"X-Request-ID": own_id})
    assert echoed.headers["x-request-id"] == own_id


def test_openapi_document_describes_the_public_api(api: httpx.Client) -> None:
    response = api.get("/api/v1/openapi.json")
    assert response.status_code == 200
    document = response.json()
    assert document["openapi"].startswith("3.")
    paths = set(document["paths"])
    assert {"/health/live", "/health/ready", "/api/v1/system/info"} <= paths
    # ADR-0007: the versioned API lives under /api/v1, health checks under /health.
    stray = sorted(p for p in paths if not p.startswith((API_PREFIX, HEALTH_PREFIX)))
    assert stray == [], f"routes outside /api/v1 and /health: {stray}"


def test_unknown_route_returns_problem_details(api: httpx.Client) -> None:
    response = api.get(f"/api/v1/e2e-missing-{secrets.token_hex(4)}")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    problem = response.json()
    assert problem["status"] == 404
    assert problem["code"] == "not_found"
    assert problem["title"]
    assert "Traceback" not in response.text
