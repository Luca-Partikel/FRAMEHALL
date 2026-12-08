"""Login: credentials, disabled accounts, brute-force limits, rehashing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from argon2 import PasswordHasher
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall.app import create_app
from tests.accounts import PASSWORD, UserFactory, bearer, fetch_value, login, login_body
from tests.conftest import SettingsFactory, open_client

UNREACHABLE_REDIS = "redis://127.0.0.1:1/0"


async def test_login_issues_tokens_and_a_session(
    client: httpx.AsyncClient, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    user = await create_user()
    before = datetime.now(UTC)
    body = await login(client)

    assert body["token_type"] == "Bearer"
    assert body["access_token"].startswith("fha_")
    assert body["refresh_token"].startswith("fhr_")
    access_expires = datetime.fromisoformat(body["access_expires_at"])
    refresh_expires = datetime.fromisoformat(body["refresh_expires_at"])
    assert timedelta(minutes=14) < access_expires - before <= timedelta(minutes=16)
    assert timedelta(days=29) < refresh_expires - before <= timedelta(days=31)
    assert body["user"] == {
        "id": str(user.id),
        "username": "anna",
        "role": "user",
        "password_change_required": False,
    }
    session = body["session"]
    assert session["device_name"] == "Test phone"
    assert session["platform"] == "ios"
    assert session["client_version"] == "1.0"
    assert session["ip_address"] == "127.0.0.1"
    assert session["current"] is True

    # Only hashes are stored.
    stored = await fetch_value(
        db_engine, "SELECT access_token_hash FROM auth_sessions WHERE id = :id", id=session["id"]
    )
    assert len(stored) == 32
    assert body["access_token"].encode() not in stored
    assert await fetch_value(db_engine, "SELECT last_login_at IS NOT NULL FROM users")
    assert (
        await fetch_value(
            db_engine,
            "SELECT count(*) FROM audit_events WHERE action = :a",
            a="auth.login.succeeded",
        )
        == 1
    )


async def test_username_is_case_insensitive(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user("anna")
    body = await login(client, " ANNA ")
    assert body["user"]["username"] == "anna"


async def test_wrong_password_and_unknown_user_look_the_same(
    client: httpx.AsyncClient, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    await create_user()
    wrong = await client.post("/api/v1/auth/login", json=login_body(password="wrong password"))
    unknown = await client.post("/api/v1/auth/login", json=login_body("nobody"))
    for response in (wrong, unknown):
        assert response.status_code == 401
        assert response.headers["content-type"] == "application/problem+json"
    assert wrong.json() == unknown.json()
    assert wrong.json()["code"] == "invalid_credentials"
    assert (
        await fetch_value(
            db_engine, "SELECT count(*) FROM audit_events WHERE action = 'auth.login.failed'"
        )
        == 2
    )
    # The password never reaches the audit log.
    assert not await fetch_value(
        db_engine, "SELECT bool_or(details::text LIKE '%wrong password%') FROM audit_events"
    )


async def test_disabled_account_cannot_sign_in(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user(disabled=True)
    right = await client.post("/api/v1/auth/login", json=login_body())
    assert right.status_code == 403
    assert right.json()["code"] == "account_disabled"
    wrong = await client.post("/api/v1/auth/login", json=login_body(password="nope"))
    assert wrong.status_code == 401


async def test_brute_force_on_an_account_is_limited(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    for _ in range(10):
        response = await client.post("/api/v1/auth/login", json=login_body(password="guess"))
        assert response.status_code == 401
    # Locked for the window, even with the right password.
    response = await client.post("/api/v1/auth/login", json=login_body())
    assert response.status_code == 429
    assert response.json()["code"] == "rate_limited"
    assert 0 < int(response.headers["Retry-After"]) <= 15 * 60


async def test_failures_elsewhere_do_not_lock_the_owner_out(
    app: FastAPI, client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    for _ in range(10):
        response = await client.post("/api/v1/auth/login", json=login_body(password="guess"))
        assert response.status_code == 401
    assert (await client.post("/api/v1/auth/login", json=login_body())).status_code == 429

    # The owner on another address still gets in.
    transport = httpx.ASGITransport(app=app, client=("192.0.2.44", 50000))
    async with httpx.AsyncClient(transport=transport, base_url="http://framehall.test") as other:
        response = await other.post("/api/v1/auth/login", json=login_body())
    assert response.status_code == 200


def _client_at(app: FastAPI, address: str) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(address, 50000))
    return httpx.AsyncClient(transport=transport, base_url="http://framehall.test")


async def test_ipv6_clients_are_limited_per_64_network(
    app: FastAPI, client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    # ``client`` runs the app lifespan; the requests come from other addresses.
    await create_user()
    # A new address from the same /64 for every guess does not reset the count.
    for host in range(1, 11):
        async with _client_at(app, f"2001:db8:1:2::{host:x}") as guesser:
            response = await guesser.post("/api/v1/auth/login", json=login_body(password="guess"))
        assert response.status_code == 401
    async with _client_at(app, "2001:db8:1:2:ffff::1") as same_network:
        response = await same_network.post("/api/v1/auth/login", json=login_body())
    assert response.status_code == 429

    # Another /64 (the owner's own connection) is not affected.
    async with _client_at(app, "2001:db8:1:3::1") as owner:
        assert (await owner.post("/api/v1/auth/login", json=login_body())).status_code == 200


async def test_ipv6_clients_share_the_per_client_limit_of_their_network(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    for number in range(20):
        async with _client_at(app, f"2001:db8:5:6::{number + 1:x}") as neighbour:
            response = await neighbour.post("/api/v1/auth/login", json=login_body(f"user{number}"))
        assert response.status_code == 401
    async with _client_at(app, "2001:db8:5:6::abcd") as neighbour:
        response = await neighbour.post("/api/v1/auth/login", json=login_body("another"))
    assert response.status_code == 429


async def test_login_releases_its_database_connection_while_hashing(
    app: FastAPI, client: httpx.AsyncClient, create_user: UserFactory, monkeypatch: Any
) -> None:
    from framehall.auth.passwords import verify_password

    await create_user()
    checked_out: list[int] = []

    async def observed(stored_hash: str | None, password: str) -> Any:
        checked_out.append(app.state.engine.pool.checkedout())
        return await verify_password(stored_hash, password)

    monkeypatch.setattr("framehall.auth.service.verify_password", observed)
    await login(client)
    response = await client.post("/api/v1/auth/login", json=login_body(password="guess"))
    assert response.status_code == 401
    response = await client.post("/api/v1/auth/login", json=login_body("nobody"))
    assert response.status_code == 401
    # Success, wrong password and unknown user: no connection held while hashing.
    assert checked_out == [0, 0, 0]


async def test_successful_login_resets_the_failure_count(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    for _ in range(9):
        await client.post("/api/v1/auth/login", json=login_body(password="guess"))
    await login(client)
    for _ in range(9):
        response = await client.post("/api/v1/auth/login", json=login_body(password="guess"))
        assert response.status_code == 401


async def test_many_attempts_from_one_client_are_limited(client: httpx.AsyncClient) -> None:
    for number in range(20):
        response = await client.post("/api/v1/auth/login", json=login_body(f"user{number}"))
        assert response.status_code == 401
    response = await client.post("/api/v1/auth/login", json=login_body("another"))
    assert response.status_code == 429
    assert "Retry-After" in response.headers


async def test_login_fails_closed_without_redis(
    make_settings: SettingsFactory, create_user: UserFactory
) -> None:
    await create_user()
    app = create_app(make_settings(redis_url=UNREACHABLE_REDIS))
    async for client in open_client(app):
        response = await client.post("/api/v1/auth/login", json=login_body())
    assert response.status_code == 503
    assert response.json()["code"] == "rate_limiter_unavailable"


async def test_outdated_hash_parameters_are_upgraded_on_login(
    client: httpx.AsyncClient, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    weak = PasswordHasher(time_cost=1, memory_cost=8 * 1024, parallelism=1).hash(PASSWORD)
    await create_user(password_hash=weak)
    body = await login(client)
    stored = await fetch_value(db_engine, "SELECT password_hash FROM users")
    assert stored != weak
    assert stored.startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    me = await client.get("/api/v1/auth/me", headers=bearer(body["access_token"]))
    assert me.status_code == 200


async def test_login_validates_the_request(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/login", json=login_body(device_name="  ", platform="toaster")
    )
    assert response.status_code == 422
    fields = {error["field"] for error in response.json()["errors"]}
    assert {"body.device_name", "body.platform"} <= fields
