"""Access tokens, refresh rotation with reuse detection, logout and the session list."""

from __future__ import annotations

import asyncio
import uuid

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.accounts import UserFactory, bearer, execute, fetch_value, login


async def _refresh(client: httpx.AsyncClient, token: str) -> httpx.Response:
    return await client.post("/api/v1/auth/refresh", json={"refresh_token": token})


# --- access tokens -------------------------------------------------------------------------


async def test_me_requires_authentication(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/auth/me")
    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"
    assert response.headers["WWW-Authenticate"] == "Bearer"


async def test_unknown_token_is_rejected(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/auth/me", headers=bearer("fha_made-up"))
    assert response.status_code == 401
    assert response.json()["code"] == "invalid_token"


async def test_expired_access_token_asks_for_refresh(
    client: httpx.AsyncClient, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    await create_user()
    body = await login(client)
    await execute(
        db_engine, "UPDATE auth_sessions SET access_expires_at = now() - interval '1 second'"
    )
    response = await client.get("/api/v1/auth/me", headers=bearer(body["access_token"]))
    assert response.status_code == 401
    assert response.json()["code"] == "token_expired"


async def test_disabling_the_account_rejects_its_tokens(
    client: httpx.AsyncClient, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    await create_user()
    body = await login(client)
    await execute(db_engine, "UPDATE users SET disabled_at = now()")
    me = await client.get("/api/v1/auth/me", headers=bearer(body["access_token"]))
    assert me.status_code == 401
    refreshed = await _refresh(client, body["refresh_token"])
    assert refreshed.status_code == 401


async def test_last_seen_is_updated_on_use(
    client: httpx.AsyncClient, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    await create_user()
    body = await login(client)
    await execute(
        db_engine,
        "UPDATE auth_sessions SET last_seen_at = now() - interval '10 minutes', ip_address = NULL",
    )
    me = await client.get("/api/v1/auth/me", headers=bearer(body["access_token"]))
    assert me.status_code == 200
    assert await fetch_value(
        db_engine, "SELECT last_seen_at > now() - interval '1 minute' FROM auth_sessions"
    )
    assert str(await fetch_value(db_engine, "SELECT ip_address FROM auth_sessions")) == "127.0.0.1"


# --- refresh -------------------------------------------------------------------------------


async def test_refresh_rotates_both_tokens(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    first = await login(client)
    response = await _refresh(client, first["refresh_token"])
    assert response.status_code == 200, response.text
    second = response.json()
    assert second["access_token"] != first["access_token"]
    assert second["refresh_token"] != first["refresh_token"]
    assert second["session"]["id"] == first["session"]["id"]

    old = await client.get("/api/v1/auth/me", headers=bearer(first["access_token"]))
    assert old.status_code == 401
    new = await client.get("/api/v1/auth/me", headers=bearer(second["access_token"]))
    assert new.status_code == 200


async def test_reuse_right_after_rotation_is_a_conflict_not_theft(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    first = await login(client)
    second = (await _refresh(client, first["refresh_token"])).json()
    again = await _refresh(client, first["refresh_token"])
    assert again.status_code == 409
    assert again.json()["code"] == "refresh_token_rotated"
    # The session survives.
    me = await client.get("/api/v1/auth/me", headers=bearer(second["access_token"]))
    assert me.status_code == 200


async def test_reuse_after_the_successor_was_used_is_theft_even_within_the_grace(
    client: httpx.AsyncClient, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    await create_user()
    first = await login(client)
    second = (await _refresh(client, first["refresh_token"])).json()
    third = (await _refresh(client, second["refresh_token"])).json()
    # Seconds later, but the token that replaced ``first`` was already exchanged:
    # no client race explains this, so the session ends.
    reused = await _refresh(client, first["refresh_token"])
    assert reused.status_code == 401
    assert reused.json()["code"] == "refresh_token_reused"
    me = await client.get("/api/v1/auth/me", headers=bearer(third["access_token"]))
    assert me.status_code == 401
    reason = await fetch_value(db_engine, "SELECT revoked_reason FROM auth_sessions")
    assert reason == "refresh_token_reuse"


async def test_reuse_of_a_rotated_token_revokes_the_session(
    client: httpx.AsyncClient, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    await create_user()
    first = await login(client)
    second = (await _refresh(client, first["refresh_token"])).json()
    # Leave the grace window.
    await execute(
        db_engine,
        "UPDATE auth_rotated_refresh_tokens SET created_at = created_at - interval '1 minute'",
    )

    reused = await _refresh(client, first["refresh_token"])
    assert reused.status_code == 401
    assert reused.json()["code"] == "refresh_token_reused"

    # The whole family is dead: the newest access and refresh tokens too.
    me = await client.get("/api/v1/auth/me", headers=bearer(second["access_token"]))
    assert me.status_code == 401
    latest = await _refresh(client, second["refresh_token"])
    assert latest.status_code == 401
    assert latest.json()["code"] == "invalid_refresh_token"
    assert (
        await fetch_value(db_engine, "SELECT revoked_reason FROM auth_sessions")
        == "refresh_token_reuse"
    )
    assert (
        await fetch_value(
            db_engine,
            "SELECT count(*) FROM audit_events WHERE action = 'auth.refresh_token.reused'",
        )
        == 1
    )


async def test_concurrent_refreshes_keep_the_session(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    first = await login(client)
    responses = await asyncio.gather(
        _refresh(client, first["refresh_token"]), _refresh(client, first["refresh_token"])
    )
    assert sorted(response.status_code for response in responses) == [200, 409]
    winner = next(response for response in responses if response.status_code == 200).json()
    me = await client.get("/api/v1/auth/me", headers=bearer(winner["access_token"]))
    assert me.status_code == 200


async def test_unknown_missing_and_expired_refresh_tokens(
    client: httpx.AsyncClient, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    unknown = await _refresh(client, "fhr_made-up")
    assert unknown.status_code == 401
    assert unknown.json()["code"] == "invalid_refresh_token"

    missing = await client.post("/api/v1/auth/refresh")
    assert missing.status_code == 401
    assert missing.json()["code"] == "invalid_refresh_token"

    await create_user()
    body = await login(client)
    await execute(
        db_engine, "UPDATE auth_sessions SET refresh_expires_at = now() - interval '1 second'"
    )
    expired = await _refresh(client, body["refresh_token"])
    assert expired.status_code == 401


async def test_refresh_is_rate_limited(client: httpx.AsyncClient) -> None:
    for _ in range(60):
        await _refresh(client, "fhr_made-up")
    response = await _refresh(client, "fhr_made-up")
    assert response.status_code == 429


# --- logout and session management --------------------------------------------------------


async def test_logout_ends_the_session(
    client: httpx.AsyncClient, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    await create_user()
    body = await login(client)
    response = await client.post("/api/v1/auth/logout", headers=bearer(body["access_token"]))
    assert response.status_code == 204
    me = await client.get("/api/v1/auth/me", headers=bearer(body["access_token"]))
    assert me.status_code == 401
    refreshed = await _refresh(client, body["refresh_token"])
    assert refreshed.status_code == 401
    assert await fetch_value(db_engine, "SELECT revoked_reason FROM auth_sessions") == "logout"


async def test_session_list_is_paginated_and_marks_the_current_session(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    sessions = [await login(client, device_name=f"Device {n}") for n in range(3)]
    token = sessions[1]["access_token"]

    first = await client.get("/api/v1/auth/sessions?limit=2", headers=bearer(token))
    assert first.status_code == 200
    page = first.json()
    assert [item["device_name"] for item in page["items"]] == ["Device 0", "Device 1"]
    assert [item["current"] for item in page["items"]] == [False, True]
    assert page["next_cursor"]

    second = await client.get(
        f"/api/v1/auth/sessions?limit=2&cursor={page['next_cursor']}", headers=bearer(token)
    )
    assert [item["device_name"] for item in second.json()["items"]] == ["Device 2"]
    assert second.json()["next_cursor"] is None

    bad = await client.get("/api/v1/auth/sessions?cursor=not-a-cursor", headers=bearer(token))
    assert bad.status_code == 400
    assert bad.json()["code"] == "invalid_cursor"
    too_big = await client.get("/api/v1/auth/sessions?limit=500", headers=bearer(token))
    assert too_big.status_code == 422


async def test_user_can_sign_out_another_own_session(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    phone = await login(client, device_name="Phone")
    tv = await login(client, device_name="TV")
    response = await client.delete(
        f"/api/v1/auth/sessions/{tv['session']['id']}", headers=bearer(phone["access_token"])
    )
    assert response.status_code == 204
    gone = await client.get("/api/v1/auth/me", headers=bearer(tv["access_token"]))
    assert gone.status_code == 401
    listed = await client.get("/api/v1/auth/sessions", headers=bearer(phone["access_token"]))
    assert [item["device_name"] for item in listed.json()["items"]] == ["Phone"]

    again = await client.delete(
        f"/api/v1/auth/sessions/{tv['session']['id']}", headers=bearer(phone["access_token"])
    )
    assert again.status_code == 404


async def test_other_users_sessions_are_invisible(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user("anna")
    await create_user("ben")
    anna = await login(client, "anna")
    ben = await login(client, "ben")

    listed = await client.get("/api/v1/auth/sessions", headers=bearer(anna["access_token"]))
    assert [item["id"] for item in listed.json()["items"]] == [anna["session"]["id"]]

    response = await client.delete(
        f"/api/v1/auth/sessions/{ben['session']['id']}", headers=bearer(anna["access_token"])
    )
    assert response.status_code == 404
    assert response.json()["code"] == "session_not_found"
    still = await client.get("/api/v1/auth/me", headers=bearer(ben["access_token"]))
    assert still.status_code == 200

    missing = await client.delete(
        f"/api/v1/auth/sessions/{uuid.uuid4()}", headers=bearer(anna["access_token"])
    )
    assert missing.status_code == 404


async def test_recent_use_does_not_rewrite_last_seen(
    client: httpx.AsyncClient, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    await create_user()
    body = await login(client)
    await execute(db_engine, "UPDATE auth_sessions SET last_seen_at = now() - interval '1 minute'")
    before = await fetch_value(db_engine, "SELECT last_seen_at FROM auth_sessions")
    await client.get("/api/v1/auth/me", headers=bearer(body["access_token"]))
    assert await fetch_value(db_engine, "SELECT last_seen_at FROM auth_sessions") == before


async def test_api_responses_are_not_cached(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    body = await login(client)
    me = await client.get("/api/v1/auth/me", headers=bearer(body["access_token"]))
    denied = await client.get("/api/v1/auth/me")
    assert me.headers["Cache-Control"] == "no-store"
    assert denied.headers["Cache-Control"] == "no-store"
    health = await client.get("/health/live")
    assert "Cache-Control" not in health.headers
