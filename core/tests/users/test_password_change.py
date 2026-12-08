"""Changing one's own password: ``POST /api/v1/auth/password`` (WP-B3)."""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall.users.models import UserRole
from tests.accounts import PASSWORD, UserFactory, bearer, fetch_value, login, login_body

NEW_PASSWORD = "a completely new passphrase"
ENDPOINT = "/api/v1/auth/password"


def _change(current: str = PASSWORD, new: str = NEW_PASSWORD) -> dict[str, str]:
    return {"current_password": current, "new_password": new}


async def test_password_change_signs_out_the_other_sessions(
    client: httpx.AsyncClient, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    await create_user()
    phone = await login(client, device_name="Phone")
    laptop = await login(client, device_name="Laptop")

    response = await client.post(ENDPOINT, json=_change(), headers=bearer(phone["access_token"]))
    assert response.status_code == 204

    me = "/api/v1/auth/me"
    assert (await client.get(me, headers=bearer(phone["access_token"]))).status_code == 200
    assert (await client.get(me, headers=bearer(laptop["access_token"]))).status_code == 401
    reason = await fetch_value(
        db_engine,
        "SELECT revoked_reason FROM auth_sessions WHERE id = :id",
        id=uuid.UUID(laptop["session"]["id"]),
    )
    assert reason == "password_changed"
    old = await client.post("/api/v1/auth/login", json=login_body())
    assert old.status_code == 401
    await login(client, password=NEW_PASSWORD)
    details = await fetch_value(
        db_engine, "SELECT details FROM audit_events WHERE action = 'user.password.changed'"
    )
    assert details == {"sessions_revoked": 1}


async def test_wrong_current_password_changes_nothing(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    headers = bearer((await login(client))["access_token"])
    response = await client.post(ENDPOINT, json=_change(current="not my password"), headers=headers)
    assert response.status_code == 403
    assert response.json()["code"] == "invalid_current_password"
    await login(client)


async def test_guessing_the_current_password_is_limited(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    headers = bearer((await login(client))["access_token"])
    for _ in range(5):
        response = await client.post(ENDPOINT, json=_change(current="guess"), headers=headers)
        assert response.status_code == 403
    # A stolen session is not a password oracle: even the right one is refused now.
    response = await client.post(ENDPOINT, json=_change(), headers=headers)
    assert response.status_code == 429
    assert response.json()["code"] == "rate_limited"
    assert int(response.headers["Retry-After"]) > 0


@pytest.mark.parametrize(
    ("role", "new_password", "status", "code"),
    [
        (UserRole.USER, "short", 422, "validation_error"),
        (UserRole.USER, "twelve chars", 204, None),
        (UserRole.USER, "anna's new password", 422, "weak_password"),
        (UserRole.ADMIN, "fourteen chars", 422, "weak_password"),
        (UserRole.ADMIN, "fifteen chars!!", 204, None),
    ],
)
async def test_new_password_follows_the_policy(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    role: UserRole,
    new_password: str,
    status: int,
    code: str | None,
) -> None:
    await create_user(role=role)
    headers = bearer((await login(client))["access_token"])
    response = await client.post(ENDPOINT, json=_change(new=new_password), headers=headers)
    assert response.status_code == status, response.text
    if code:
        assert response.json()["code"] == code


async def test_cookie_sessions_need_the_csrf_header(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    signed_in = await client.post(
        "/api/v1/auth/login", json=login_body(platform="web", use_cookies=True)
    )
    csrf = signed_in.json()["csrf_token"]
    refused = await client.post(ENDPOINT, json=_change())
    assert refused.status_code == 403
    assert refused.json()["code"] == "csrf_failed"
    accepted = await client.post(ENDPOINT, json=_change(), headers={"X-CSRF-Token": csrf})
    assert accepted.status_code == 204


async def test_password_change_needs_a_session(client: httpx.AsyncClient) -> None:
    response = await client.post(ENDPOINT, json=_change())
    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"
