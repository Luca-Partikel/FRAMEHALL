"""First-run setup: setup token, first SUPERADMIN, no default credentials."""

from __future__ import annotations

import asyncio
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall.app import create_app
from framehall.auth.setup import setup_token_path
from framehall.config import Settings
from tests.auth.conftest import PASSWORD, UserFactory, bearer, fetch_value, login_body
from tests.conftest import SettingsFactory, open_client


def _token(settings: Settings) -> str:
    return setup_token_path(settings).read_text(encoding="utf-8").strip()


def _setup_body(token: str, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "setup_token": token,
        "username": "Luca",
        "password": PASSWORD,
        "display_name": "Luca",
        "device_name": "Studio",
        "platform": "web",
    }
    body.update(overrides)
    return body


async def test_fresh_server_requires_setup_and_issues_a_private_token(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    response = await client.get("/api/v1/setup")
    assert response.status_code == 200
    assert response.json() == {"setup_required": True}

    path = setup_token_path(settings)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    token = _token(settings)
    assert token.startswith("fhs_")
    assert len(token) > 40


async def test_setup_token_is_never_logged(
    make_settings: SettingsFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = make_settings()
    async for _ in open_client(create_app(settings)):
        pass
    token = _token(settings)
    output = capsys.readouterr().err
    assert "setup_required" in output
    assert str(setup_token_path(settings)) in output
    assert token not in output


async def test_no_default_credentials(client: httpx.AsyncClient, db_engine: AsyncEngine) -> None:
    for username, password in [
        ("admin", "admin"),
        ("admin", "password"),
        ("framehall", "framehall"),
        ("root", ""),
    ]:
        response = await client.post(
            "/api/v1/auth/login", json=login_body(username, password or "x")
        )
        assert response.status_code == 401
        assert response.json()["code"] == "invalid_credentials"
    assert await fetch_value(db_engine, "SELECT count(*) FROM users") == 0


async def test_wrong_setup_token_is_rejected(
    client: httpx.AsyncClient, db_engine: AsyncEngine
) -> None:
    response = await client.post("/api/v1/setup", json=_setup_body("fhs_wrong"))
    assert response.status_code == 403
    assert response.json()["code"] == "invalid_setup_token"
    # The hint points to where the token really is (never the log).
    assert "setup-token file" in response.json()["detail"]
    assert "log" not in response.json()["detail"]
    assert await fetch_value(db_engine, "SELECT count(*) FROM users") == 0


async def test_setup_creates_the_superadmin_and_signs_in(
    client: httpx.AsyncClient, settings: Settings, db_engine: AsyncEngine
) -> None:
    response = await client.post("/api/v1/setup", json=_setup_body(_token(settings)))
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["user"]["username"] == "luca"
    assert body["user"]["role"] == "superadmin"
    assert body["access_token"].startswith("fha_")
    assert body["refresh_token"].startswith("fhr_")
    assert body["session"]["platform"] == "web"

    me = await client.get("/api/v1/auth/me", headers=bearer(body["access_token"]))
    assert me.status_code == 200
    assert me.json()["user"]["id"] == body["user"]["id"]

    assert not setup_token_path(settings).exists()
    assert (await client.get("/api/v1/setup")).json() == {"setup_required": False}
    assert await fetch_value(db_engine, "SELECT display_name FROM profiles") == "Luca"
    assert (
        await fetch_value(db_engine, "SELECT action FROM audit_events WHERE action LIKE 'setup.%'")
        == "setup.completed"
    )
    stored_hash = await fetch_value(db_engine, "SELECT password_hash FROM users")
    assert stored_hash.startswith("$argon2id$")
    assert PASSWORD not in stored_hash


async def test_setup_token_works_only_once(client: httpx.AsyncClient, settings: Settings) -> None:
    token = _token(settings)
    first = await client.post("/api/v1/setup", json=_setup_body(token))
    assert first.status_code == 201
    second = await client.post("/api/v1/setup", json=_setup_body(token, username="mallory"))
    assert second.status_code == 409
    assert second.json()["code"] == "setup_completed"


async def test_concurrent_setup_creates_one_superadmin(
    client: httpx.AsyncClient, settings: Settings, db_engine: AsyncEngine
) -> None:
    token = _token(settings)
    responses = await asyncio.gather(
        client.post("/api/v1/setup", json=_setup_body(token, username="first")),
        client.post("/api/v1/setup", json=_setup_body(token, username="second")),
    )
    assert sorted(response.status_code for response in responses) == [201, 409]
    assert await fetch_value(db_engine, "SELECT count(*) FROM users") == 1


@pytest.mark.parametrize(
    "password",
    ["fourteen chars", "my luca password is long", "framehall rocks forever"],
)
async def test_superadmin_password_policy(
    client: httpx.AsyncClient, settings: Settings, password: str
) -> None:
    """At least 15 characters, without the username or the product name."""
    response = await client.post(
        "/api/v1/setup", json=_setup_body(_token(settings), password=password)
    )
    assert response.status_code == 422
    assert response.json()["code"] == "weak_password"


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"password": "short"}, "body.password"),
        ({"username": "no spaces"}, "body.username"),
        ({"username": "ab"}, "body.username"),
        ({"display_name": "   "}, "body.display_name"),
        ({"platform": "vr"}, "body.platform"),
    ],
)
async def test_setup_validates_the_account(
    client: httpx.AsyncClient, settings: Settings, overrides: dict[str, Any], field: str
) -> None:
    response = await client.post("/api/v1/setup", json=_setup_body(_token(settings), **overrides))
    assert response.status_code == 422
    assert field in [error["field"] for error in response.json()["errors"]]


async def test_setup_is_rate_limited(client: httpx.AsyncClient) -> None:
    for _ in range(10):
        response = await client.post("/api/v1/setup", json=_setup_body("fhs_wrong"))
        assert response.status_code == 403
    response = await client.post("/api/v1/setup", json=_setup_body("fhs_wrong"))
    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) > 0


async def test_existing_superadmin_means_no_setup_token(
    create_user: UserFactory, make_settings: SettingsFactory
) -> None:
    from framehall.users.models import UserRole

    await create_user("owner", role=UserRole.SUPERADMIN)
    settings = make_settings()
    async for client in open_client(create_app(settings)):
        assert (await client.get("/api/v1/setup")).json() == {"setup_required": False}
    assert not setup_token_path(settings).exists()


def _cli(settings: Settings) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("FRAMEHALL_")}
    env.update(
        {
            "FRAMEHALL_DATABASE_URL": settings.database_url.get_secret_value(),
            "FRAMEHALL_CONFIG_DIR": str(settings.config_dir),
            "FRAMEHALL_LOG_FORMAT": "console",
        }
    )
    return subprocess.run(
        [sys.executable, "-m", "framehall", "setup-token"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
        cwd=Path(__file__).resolve().parents[2],
    )


async def test_cli_issues_a_new_setup_token_until_setup_is_done(
    settings: Settings, create_user: UserFactory
) -> None:
    result = await asyncio.to_thread(_cli, settings)
    assert result.returncode == 0, result.stderr
    printed = result.stdout.strip()
    assert printed.startswith("fhs_")
    assert _token(settings) == printed

    from framehall.users.models import UserRole

    await create_user("owner", role=UserRole.SUPERADMIN)
    result = await asyncio.to_thread(_cli, settings)
    assert result.returncode == 1
    assert "already complete" in result.stderr
