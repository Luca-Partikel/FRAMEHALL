"""Temporary passwords, re-authentication, session lifetime and account recovery (WP-B3)."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall.app import create_app
from framehall.config import Settings
from framehall.users.models import UserRole
from tests.accounts import (
    PASSWORD,
    UserFactory,
    bearer,
    execute,
    fetch_value,
    login,
    login_body,
)
from tests.conftest import SettingsFactory, open_client

TEMPORARY = "temporary passphrase 1"
OWN = "my very own passphrase"


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value)


async def _make_stale(db_engine: AsyncEngine, session_id: str) -> None:
    """Pretend the password was entered in this session 11 minutes ago."""
    await execute(
        db_engine,
        "UPDATE auth_sessions SET password_verified_at = now() - interval '11 minutes' "
        "WHERE id = :id",
        id=uuid.UUID(session_id),
    )


# Temporary passwords


async def test_accounts_created_by_an_admin_must_set_their_own_password(
    client: httpx.AsyncClient, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    await create_user("adam", role=UserRole.ADMIN)
    admin = bearer((await login(client, "adam"))["access_token"])
    created = await client.post(
        "/api/v1/users", json={"username": "newbie", "password": TEMPORARY}, headers=admin
    )
    assert created.status_code == 201

    signed_in = await login(client, "newbie", password=TEMPORARY)
    assert signed_in["user"]["password_change_required"] is True
    headers = bearer(signed_in["access_token"])
    # Reading oneself and signing out work; everything else waits for the change.
    me = await client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["user"]["password_change_required"] is True
    blocked = await client.get("/api/v1/auth/sessions", headers=headers)
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "password_change_required"

    changed = await client.post(
        "/api/v1/auth/password",
        json={"current_password": TEMPORARY, "new_password": OWN},
        headers=headers,
    )
    assert changed.status_code == 204
    assert (await client.get("/api/v1/auth/sessions", headers=headers)).status_code == 200
    required = await fetch_value(
        db_engine, "SELECT password_change_required FROM users WHERE username = 'newbie'"
    )
    assert required is False


async def test_a_reset_password_is_temporary(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user("adam", role=UserRole.ADMIN)
    anna = await create_user("anna")
    admin = bearer((await login(client, "adam"))["access_token"])
    reset = await client.patch(
        f"/api/v1/users/{anna.id}", json={"password": TEMPORARY}, headers=admin
    )
    assert reset.status_code == 200
    assert reset.json()["password_change_required"] is True

    headers = bearer((await login(client, "anna", password=TEMPORARY))["access_token"])
    blocked = await client.get("/api/v1/auth/sessions", headers=headers)
    assert blocked.json()["code"] == "password_change_required"
    assert (await client.post("/api/v1/auth/logout", headers=headers)).status_code == 204


async def test_administrators_with_a_temporary_password_cannot_administer(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user("root", role=UserRole.SUPERADMIN)
    root = bearer((await login(client, "root"))["access_token"])
    created = await client.post(
        "/api/v1/users",
        json={"username": "deputy", "password": "a temporary admin passphrase", "role": "admin"},
        headers=root,
    )
    assert created.status_code == 201
    deputy = await login(client, "deputy", password="a temporary admin passphrase")
    response = await client.get("/api/v1/users", headers=bearer(deputy["access_token"]))
    assert response.status_code == 403
    assert response.json()["code"] == "password_change_required"


async def test_the_new_password_must_differ_from_the_current_one(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    headers = bearer((await login(client))["access_token"])
    response = await client.post(
        "/api/v1/auth/password",
        json={"current_password": PASSWORD, "new_password": PASSWORD},
        headers=headers,
    )
    assert response.status_code == 422
    assert response.json()["code"] == "weak_password"


# Re-authentication for sensitive operations


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/api/v1/users", {"username": "deputy", "password": OWN, "role": "admin"}),
        ("POST", "/api/v1/users", {"username": "heiress", "password": OWN, "role": "superadmin"}),
        ("PATCH", "/api/v1/users/{anna}", {"role": "admin"}),
        ("PATCH", "/api/v1/users/{anna}", {"role": "admin", "password": OWN}),
        # Taking over an administrator account: a password the actor knows,
        # or enabling it again.
        ("PATCH", "/api/v1/users/{admin}", {"password": OWN}),
        ("PATCH", "/api/v1/users/{heir}", {"password": OWN}),
        ("PATCH", "/api/v1/users/{dormant}", {"disabled": False}),
        ("PATCH", "/api/v1/users/{dormant}", {"disabled": False, "role": "user"}),
    ],
)
async def test_creating_or_promoting_administrators_needs_a_recent_password(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    db_engine: AsyncEngine,
    method: str,
    path: str,
    body: dict[str, Any],
) -> None:
    await create_user("root", role=UserRole.SUPERADMIN)
    anna = await create_user("anna")
    admin = await create_user("admin", role=UserRole.ADMIN)
    heir = await create_user("heir", role=UserRole.SUPERADMIN)
    dormant = await create_user("dormant", role=UserRole.ADMIN, disabled=True)
    signed_in = await login(client, "root")
    headers = bearer(signed_in["access_token"])
    await _make_stale(db_engine, signed_in["session"]["id"])
    url = path.format(anna=anna.id, admin=admin.id, heir=heir.id, dormant=dormant.id)

    refused = await client.request(method, url, json=body, headers=headers)
    assert refused.status_code == 403
    assert refused.json()["code"] == "reauthentication_required"

    wrong = await client.post(
        "/api/v1/auth/reauthenticate", json={"password": "not it"}, headers=headers
    )
    assert wrong.status_code == 403
    assert wrong.json()["code"] == "invalid_current_password"
    confirmed = await client.post(
        "/api/v1/auth/reauthenticate", json={"password": PASSWORD}, headers=headers
    )
    assert confirmed.status_code == 204
    accepted = await client.request(method, url, json=body, headers=headers)
    assert accepted.status_code in {200, 201}, accepted.text
    audited = await fetch_value(
        db_engine, "SELECT count(*) FROM audit_events WHERE action = 'auth.reauthenticated'"
    )
    assert audited == 1


async def test_ordinary_administration_needs_no_reauthentication(
    client: httpx.AsyncClient, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    await create_user("root", role=UserRole.SUPERADMIN)
    anna = await create_user("anna")
    signed_in = await login(client, "root")
    headers = bearer(signed_in["access_token"])
    await _make_stale(db_engine, signed_in["session"]["id"])
    created = await client.post(
        "/api/v1/users", json={"username": "ben", "password": OWN}, headers=headers
    )
    assert created.status_code == 201
    disabled = await client.patch(
        f"/api/v1/users/{anna.id}", json={"disabled": True}, headers=headers
    )
    assert disabled.status_code == 200
    enabled = await client.patch(
        f"/api/v1/users/{anna.id}", json={"disabled": False}, headers=headers
    )
    assert enabled.status_code == 200
    reset = await client.patch(
        f"/api/v1/users/{anna.id}", json={"password": TEMPORARY}, headers=headers
    )
    assert reset.status_code == 200
    # Disabling or demoting an administrator takes power away: no re-authentication.
    admin = await create_user("admin", role=UserRole.ADMIN)
    demoted = await client.patch(
        f"/api/v1/users/{admin.id}", json={"role": "user", "disabled": True}, headers=headers
    )
    assert demoted.status_code == 200, demoted.text


async def test_refreshing_does_not_renew_the_password_confirmation(
    client: httpx.AsyncClient, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    await create_user("root", role=UserRole.SUPERADMIN)
    signed_in = await login(client, "root")
    await _make_stale(db_engine, signed_in["session"]["id"])
    refreshed = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": signed_in["refresh_token"]}
    )
    assert refreshed.status_code == 200
    response = await client.post(
        "/api/v1/users",
        json={"username": "deputy", "password": OWN, "role": "admin"},
        headers=bearer(refreshed.json()["access_token"]),
    )
    assert response.json()["code"] == "reauthentication_required"


async def test_password_confirmations_share_one_failure_limit(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    headers = bearer((await login(client))["access_token"])
    for _ in range(3):
        await client.post("/api/v1/auth/reauthenticate", json={"password": "x"}, headers=headers)
    for _ in range(2):
        await client.post(
            "/api/v1/auth/password",
            json={"current_password": "x", "new_password": OWN},
            headers=headers,
        )
    response = await client.post(
        "/api/v1/auth/reauthenticate", json={"password": PASSWORD}, headers=headers
    )
    assert response.status_code == 429


# Absolute session lifetime


@pytest.mark.parametrize(
    ("platform", "use_cookies", "days"),
    [
        ("web", False, 90),
        ("ios", False, 365),
        ("tvos", False, 365),
        ("web", True, 90),
        # A browser session claiming to be an app still gets the web lifetime.
        ("ios", True, 90),
    ],
)
async def test_sessions_have_an_absolute_lifetime(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    platform: str,
    use_cookies: bool,
    days: int,
) -> None:
    await create_user()
    before = datetime.now(UTC)
    session = (await login(client, platform=platform, use_cookies=use_cookies))["session"]
    after = datetime.now(UTC)
    expires = _parse(session["expires_at"])
    assert before + timedelta(days=days) <= expires <= after + timedelta(days=days)
    assert _parse(session["refresh_expires_at"]) <= _parse(session["expires_at"])


async def test_tokens_never_outlive_the_session(
    make_settings: SettingsFactory, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    await create_user()
    app = create_app(make_settings(session_max_age_app_days=1))
    async for client in open_client(app):
        signed_in = await login(client)
        session = signed_in["session"]
        assert session["refresh_expires_at"] == session["expires_at"]

        # Ten minutes before the end, a refresh gets tokens that stop with the session.
        await execute(
            db_engine,
            "UPDATE auth_sessions SET expires_at = now() + interval '10 minutes', "
            "access_expires_at = now() + interval '5 minutes', "
            "refresh_expires_at = now() + interval '10 minutes' WHERE id = :id",
            id=uuid.UUID(session["id"]),
        )
        refreshed = await client.post(
            "/api/v1/auth/refresh", json={"refresh_token": signed_in["refresh_token"]}
        )
        assert refreshed.status_code == 200
        body = refreshed.json()
        assert body["session"]["refresh_expires_at"] == body["session"]["expires_at"]
        assert _parse(body["access_expires_at"]) <= _parse(body["session"]["expires_at"])

        # After the end the session is over, whatever the refresh token says.
        await execute(
            db_engine,
            "UPDATE auth_sessions SET expires_at = now() - interval '1 second', "
            "access_expires_at = now() - interval '1 second', "
            "refresh_expires_at = now() - interval '1 second' WHERE id = :id",
            id=uuid.UUID(session["id"]),
        )
        over = await client.post(
            "/api/v1/auth/refresh", json={"refresh_token": body["refresh_token"]}
        )
        assert over.status_code == 401
        assert over.json()["code"] == "invalid_refresh_token"


def test_session_lifetimes_are_configurable() -> None:
    settings = Settings.model_validate(
        {
            "database_url": "postgresql+asyncpg://u:p@h/db",
            "session_max_age_web_days": 7,
            "session_max_age_app_days": 30,
        }
    )
    assert settings.session_max_age("web", cookies=False) == timedelta(days=7)
    assert settings.session_max_age("ios", cookies=False) == timedelta(days=30)
    assert settings.session_max_age("ios", cookies=True) == timedelta(days=7)


# Recovery from the server host


def _cli(settings: Settings, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("FRAMEHALL_")}
    env.update(
        {
            "FRAMEHALL_DATABASE_URL": settings.database_url.get_secret_value(),
            "FRAMEHALL_CONFIG_DIR": str(settings.config_dir),
            "FRAMEHALL_LOG_FORMAT": "console",
        }
    )
    command = [sys.executable, "-m", "framehall", "users", "reset-password", *args]
    return subprocess.run(  # noqa: S603 - the test's own interpreter and fixed arguments
        command,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
        cwd=Path(__file__).resolve().parents[2],
    )


async def test_recovery_command_sets_a_temporary_password(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    db_engine: AsyncEngine,
    settings: Settings,
) -> None:
    await create_user("root", role=UserRole.SUPERADMIN, disabled=True)

    result = await asyncio.to_thread(_cli, settings, "ROOT", "--enable")
    assert result.returncode == 0, result.stderr
    temporary = result.stdout.strip()
    assert len(temporary) == 24
    assert "must be changed" in result.stderr
    assert temporary not in result.stderr

    signed_in = await login(client, "root", password=temporary)
    assert signed_in["user"]["password_change_required"] is True
    refused = await client.post("/api/v1/auth/login", json=login_body("root"))
    assert refused.status_code == 401
    details = await fetch_value(
        db_engine, "SELECT details FROM audit_events WHERE action = 'user.password.reset'"
    )
    assert details == {"via": "command_line", "enabled": True, "sessions_revoked": 0}
    stored = await fetch_value(db_engine, "SELECT details::text FROM audit_events")
    assert temporary not in str(stored)


async def test_recovery_command_signs_out_existing_sessions(
    client: httpx.AsyncClient, create_user: UserFactory, settings: Settings
) -> None:
    await create_user("root", role=UserRole.SUPERADMIN)
    headers = bearer((await login(client, "root"))["access_token"])
    result = await asyncio.to_thread(_cli, settings, "root")
    assert result.returncode == 0, result.stderr
    assert (await client.get("/api/v1/auth/me", headers=headers)).status_code == 401


async def test_recovery_command_names_unknown_accounts(settings: Settings) -> None:
    result = await asyncio.to_thread(_cli, settings, "nobody")
    assert result.returncode == 1
    assert "No account named 'nobody'" in result.stderr
    assert result.stdout == ""
