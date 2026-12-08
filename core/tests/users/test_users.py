"""User administration through ``/api/v1/users`` (WP-B3)."""

from __future__ import annotations

import asyncio
import uuid
from functools import cache
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall.auth.passwords import hash_secret
from framehall.users.models import User, UserRole, validate_username
from tests.accounts import PASSWORD, UserFactory, bearer, fetch_value, login, login_body

NEW_PASSWORD = "another long passphrase 7"


@cache
def _password_hash() -> str:
    return hash_secret(PASSWORD)


async def _make(create_user: UserFactory, username: str, role: UserRole = UserRole.USER) -> User:
    return await create_user(username, role=role, password_hash=_password_hash())


async def _headers(client: httpx.AsyncClient, username: str) -> dict[str, str]:
    return bearer((await login(client, username))["access_token"])


async def _audit(db_engine: AsyncEngine, action: str) -> list[Any]:
    async with db_engine.connect() as connection:
        rows = await connection.execute(
            text("SELECT details FROM audit_events WHERE action = :action ORDER BY id"),
            {"action": action},
        )
        return [row[0] for row in rows]


@pytest.fixture
async def admin(client: httpx.AsyncClient, create_user: UserFactory) -> dict[str, str]:
    await _make(create_user, "adam", UserRole.ADMIN)
    return await _headers(client, "adam")


@pytest.fixture
async def root(client: httpx.AsyncClient, create_user: UserFactory) -> dict[str, str]:
    await _make(create_user, "root", UserRole.SUPERADMIN)
    return await _headers(client, "root")


# Creating accounts


async def test_admin_creates_a_user_with_a_first_profile(
    client: httpx.AsyncClient, db_engine: AsyncEngine, admin: dict[str, str]
) -> None:
    response = await client.post(
        "/api/v1/users",
        json={"username": "  Newcomer ", "password": PASSWORD, "display_name": "New One"},
        headers=admin,
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["username"] == "newcomer"
    assert body["role"] == "user"
    assert body["disabled"] is False
    assert body["last_login_at"] is None
    # The administrator chose the password: the owner must replace it.
    assert body["password_change_required"] is True
    assert PASSWORD not in str(body)
    assert "password_hash" not in body
    profile = await fetch_value(
        db_engine,
        "SELECT p.display_name FROM profiles p JOIN users u ON u.id = p.user_id "
        "WHERE u.username = 'newcomer'",
    )
    assert profile == "New One"
    assert await _audit(db_engine, "user.created") == [{"username": "newcomer", "role": "user"}]
    await login(client, "newcomer")


async def test_profile_name_defaults_to_the_username(
    client: httpx.AsyncClient, db_engine: AsyncEngine, admin: dict[str, str]
) -> None:
    response = await client.post(
        "/api/v1/users",
        json={"username": "kid", "password": PASSWORD, "role": "child"},
        headers=admin,
    )
    assert response.status_code == 201, response.text
    assert response.json()["role"] == "child"
    name = await fetch_value(
        db_engine,
        "SELECT p.display_name FROM profiles p JOIN users u ON u.id = p.user_id "
        "WHERE u.username = 'kid'",
    )
    assert name == "kid"


async def test_usernames_are_unique_regardless_of_case(
    client: httpx.AsyncClient, create_user: UserFactory, admin: dict[str, str]
) -> None:
    await _make(create_user, "anna")
    response = await client.post(
        "/api/v1/users", json={"username": "ANNA", "password": PASSWORD}, headers=admin
    )
    assert response.status_code == 409
    assert response.json()["code"] == "username_taken"


@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("Anna", "anna"),
        ("  anna  ", "anna"),
        ("\uff21\uff2e\uff2e\uff21", "anna"),  # full-width letters
        ("\u212aim", "kim"),  # Kelvin sign
        ("Stra\u00dfe", "strasse"),  # case folding, not just lower()
    ],
)
def test_usernames_are_nfkc_normalised_and_case_folded(raw: str, normalized: str) -> None:
    assert validate_username(raw) == normalized


@pytest.mark.parametrize("raw", ["an", "anna!", "\u00e4nna", "-anna", "a" * 33])
def test_usernames_outside_the_rule_are_rejected(raw: str) -> None:
    with pytest.raises(ValueError, match="3-32 characters"):
        validate_username(raw)


async def test_equivalent_usernames_are_the_same_account(
    client: httpx.AsyncClient, create_user: UserFactory, admin: dict[str, str]
) -> None:
    await _make(create_user, "anna")
    full_width = "\uff21\uff2e\uff2e\uff21"
    response = await client.post(
        "/api/v1/users", json={"username": full_width, "password": PASSWORD}, headers=admin
    )
    assert response.status_code == 409
    assert response.json()["code"] == "username_taken"
    await login(client, full_width)


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({"username": "bob", "password": "short"}, 422, "validation_error"),
        ({"username": "x", "password": PASSWORD}, 422, "validation_error"),
        ({"username": "bob!", "password": PASSWORD}, 422, "validation_error"),
        ({"username": "bob", "password": PASSWORD, "role": "owner"}, 422, "validation_error"),
        ({"username": "bob", "password": "bob-the-builder-1"}, 422, "weak_password"),
        ({"username": "bob", "password": "my framehall pw!"}, 422, "weak_password"),
        ({"username": "bob", "password": "Unbelievable"}, 422, "weak_password"),
        ({"username": "bob", "password": "Password1234!"}, 422, "weak_password"),
        ({"username": "bob", "password": "abcabcabcabcabc"}, 422, "weak_password"),
        ({"username": "bob", "password": "123456789012345"}, 422, "weak_password"),
        # 12 characters are enough for a USER, not for an ADMIN.
        ({"username": "bob", "password": "twelve chars"}, 201, None),
        ({"username": "bob", "password": "twelve chars", "role": "admin"}, 422, "weak_password"),
    ],
)
async def test_new_accounts_are_validated(
    client: httpx.AsyncClient,
    root: dict[str, str],
    body: dict[str, Any],
    status: int,
    code: str | None,
) -> None:
    response = await client.post("/api/v1/users", json=body, headers=root)
    assert response.status_code == status, response.text
    if code:
        assert response.json()["code"] == code


@pytest.mark.parametrize("role", ["admin", "superadmin"])
async def test_admins_cannot_create_administrators(
    client: httpx.AsyncClient, admin: dict[str, str], role: str
) -> None:
    response = await client.post(
        "/api/v1/users",
        json={"username": "climber", "password": PASSWORD, "role": role},
        headers=admin,
    )
    assert response.status_code == 403
    assert response.json()["code"] == "role_not_assignable"


async def test_superadmins_create_administrators(
    client: httpx.AsyncClient, root: dict[str, str]
) -> None:
    for role in ("admin", "superadmin"):
        response = await client.post(
            "/api/v1/users",
            json={"username": f"new-{role}", "password": PASSWORD, "role": role},
            headers=root,
        )
        assert response.status_code == 201, response.text
        assert response.json()["role"] == role


# Reading accounts


async def test_list_is_paginated_and_filtered_by_role(
    client: httpx.AsyncClient, create_user: UserFactory, admin: dict[str, str]
) -> None:
    for name in ("anna", "ben", "carl"):
        await _make(create_user, name)
    await _make(create_user, "kid", UserRole.CHILD)

    first = await client.get("/api/v1/users", params={"limit": 3}, headers=admin)
    assert first.status_code == 200
    assert [user["username"] for user in first.json()["items"]] == ["adam", "anna", "ben"]
    cursor = first.json()["next_cursor"]
    second = await client.get("/api/v1/users", params={"limit": 3, "cursor": cursor}, headers=admin)
    assert [user["username"] for user in second.json()["items"]] == ["carl", "kid"]
    assert second.json()["next_cursor"] is None

    children = await client.get("/api/v1/users", params={"role": "child"}, headers=admin)
    assert [user["username"] for user in children.json()["items"]] == ["kid"]

    broken = await client.get("/api/v1/users", params={"cursor": "%%%"}, headers=admin)
    assert broken.status_code == 400
    assert broken.json()["code"] == "invalid_cursor"


async def test_one_account(
    client: httpx.AsyncClient, create_user: UserFactory, admin: dict[str, str]
) -> None:
    anna = await _make(create_user, "anna")
    response = await client.get(f"/api/v1/users/{anna.id}", headers=admin)
    assert response.status_code == 200
    assert response.json()["username"] == "anna"


@pytest.mark.parametrize(
    ("method", "suffix", "body"),
    [
        ("GET", "", None),
        ("PATCH", "", {"disabled": True}),
        ("DELETE", "", None),
        ("GET", "/sessions", None),
        ("DELETE", f"/sessions/{uuid.uuid4()}", None),
    ],
)
async def test_unknown_account_is_404(
    client: httpx.AsyncClient, root: dict[str, str], method: str, suffix: str, body: Any
) -> None:
    response = await client.request(
        method, f"/api/v1/users/{uuid.uuid4()}{suffix}", json=body, headers=root
    )
    assert response.status_code == 404
    assert response.json()["code"] == "user_not_found"


# Who may change whom


@pytest.mark.parametrize("target_role", [UserRole.ADMIN, UserRole.SUPERADMIN])
@pytest.mark.parametrize(
    ("method", "suffix", "body"),
    [
        ("PATCH", "", {"disabled": True}),
        ("PATCH", "", {"password": NEW_PASSWORD}),
        ("DELETE", "", None),
        ("GET", "/sessions", None),
    ],
)
async def test_admins_cannot_change_administrators(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    admin: dict[str, str],
    target_role: UserRole,
    method: str,
    suffix: str,
    body: Any,
) -> None:
    target = await _make(create_user, "boss", target_role)
    response = await client.request(
        method, f"/api/v1/users/{target.id}{suffix}", json=body, headers=admin
    )
    assert response.status_code == 403
    assert response.json()["code"] == "cannot_manage_user"


async def test_admins_cannot_promote(
    client: httpx.AsyncClient, create_user: UserFactory, admin: dict[str, str]
) -> None:
    anna = await _make(create_user, "anna")
    response = await client.patch(f"/api/v1/users/{anna.id}", json={"role": "admin"}, headers=admin)
    assert response.status_code == 403
    assert response.json()["code"] == "role_not_assignable"


async def test_role_changes_apply_to_running_sessions(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    db_engine: AsyncEngine,
    root: dict[str, str],
) -> None:
    anna = await _make(create_user, "anna")
    anna_headers = await _headers(client, "anna")
    assert (await client.get("/api/v1/users", headers=anna_headers)).status_code == 403

    response = await client.patch(f"/api/v1/users/{anna.id}", json={"role": "admin"}, headers=root)
    assert response.status_code == 200
    assert response.json()["role"] == "admin"
    # No new sign-in needed: permissions follow the account's current role.
    assert (await client.get("/api/v1/users", headers=anna_headers)).status_code == 200
    assert await _audit(db_engine, "user.updated") == [{"role": {"from": "user", "to": "admin"}}]

    await client.patch(f"/api/v1/users/{anna.id}", json={"role": "user"}, headers=root)
    assert (await client.get("/api/v1/users", headers=anna_headers)).status_code == 403


# Disabling and password resets


async def test_disabling_signs_the_account_out(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    db_engine: AsyncEngine,
    admin: dict[str, str],
) -> None:
    anna = await _make(create_user, "anna")
    phone = await _headers(client, "anna")
    laptop = await _headers(client, "anna")

    response = await client.patch(
        f"/api/v1/users/{anna.id}", json={"disabled": True}, headers=admin
    )
    assert response.status_code == 200
    assert response.json()["disabled"] is True
    assert response.json()["disabled_at"] is not None
    for headers in (phone, laptop):
        assert (await client.get("/api/v1/auth/me", headers=headers)).status_code == 401
    refused = await client.post("/api/v1/auth/login", json=login_body("anna"))
    assert refused.status_code == 403
    assert refused.json()["code"] == "account_disabled"
    reasons = await fetch_value(
        db_engine,
        "SELECT array_agg(DISTINCT revoked_reason) FROM auth_sessions WHERE user_id = :id",
        id=anna.id,
    )
    assert reasons == ["user_disabled"]
    assert await _audit(db_engine, "user.updated") == [{"disabled": True, "sessions_revoked": 2}]

    enabled = await client.patch(
        f"/api/v1/users/{anna.id}", json={"disabled": False}, headers=admin
    )
    assert enabled.json()["disabled"] is False
    await login(client, "anna")


async def test_password_reset_signs_the_account_out(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    db_engine: AsyncEngine,
    admin: dict[str, str],
) -> None:
    anna = await _make(create_user, "anna")
    old_session = await _headers(client, "anna")

    response = await client.patch(
        f"/api/v1/users/{anna.id}", json={"password": NEW_PASSWORD}, headers=admin
    )
    assert response.status_code == 200
    assert (await client.get("/api/v1/auth/me", headers=old_session)).status_code == 401
    old = await client.post("/api/v1/auth/login", json=login_body("anna"))
    assert old.status_code == 401
    await login(client, "anna", password=NEW_PASSWORD)
    assert await _audit(db_engine, "user.password.reset") == [{"sessions_revoked": 1}]
    assert await _audit(db_engine, "user.updated") == []
    stored = await fetch_value(db_engine, "SELECT details::text FROM audit_events")
    assert NEW_PASSWORD not in str(stored)


async def test_password_reset_hashes_without_holding_the_account(
    app: FastAPI,
    client: httpx.AsyncClient,
    create_user: UserFactory,
    db_engine: AsyncEngine,
    admin: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from framehall.auth.passwords import hash_password

    anna = await _make(create_user, "anna")
    checked_out: list[int] = []

    async def observed(password: str) -> str:
        checked_out.append(app.state.engine.pool.checkedout())
        # The row is not locked while Argon2 runs: another request promotes anna.
        async with db_engine.begin() as connection:
            await connection.execute(text("SET LOCAL lock_timeout = '2s'"))
            await connection.execute(
                update(User).where(User.id == anna.id).values(role=UserRole.ADMIN)
            )
        return await hash_password(password)

    monkeypatch.setattr("framehall.users.service.hash_password", observed)
    response = await client.patch(
        f"/api/v1/users/{anna.id}", json={"password": NEW_PASSWORD}, headers=admin
    )
    assert checked_out == [0]
    # The checks run again on the locked row: an ADMIN cannot manage an ADMIN.
    assert response.status_code == 403
    assert response.json()["code"] == "cannot_manage_user"
    await login(client, "anna")  # the old password still works


async def test_password_reset_follows_the_policy_of_the_role(
    client: httpx.AsyncClient, create_user: UserFactory, root: dict[str, str]
) -> None:
    adam = await _make(create_user, "adam", UserRole.ADMIN)
    anna = await _make(create_user, "anna")

    short_for_admin = await client.patch(
        f"/api/v1/users/{adam.id}", json={"password": "twelve chars"}, headers=root
    )
    assert short_for_admin.status_code == 422
    assert short_for_admin.json()["code"] == "weak_password"
    # The policy of the role the account gets in the same request applies.
    promoted = await client.patch(
        f"/api/v1/users/{anna.id}",
        json={"role": "admin", "password": "twelve chars"},
        headers=root,
    )
    assert promoted.status_code == 422
    assert promoted.json()["code"] == "weak_password"
    with_name = await client.patch(
        f"/api/v1/users/{anna.id}", json={"password": "Anna is my name"}, headers=root
    )
    assert with_name.status_code == 422
    assert (await client.get(f"/api/v1/users/{anna.id}", headers=root)).json()["role"] == "user"


async def test_nobody_disables_resets_or_deletes_their_own_account(
    client: httpx.AsyncClient, create_user: UserFactory, root: dict[str, str]
) -> None:
    await _make(create_user, "second", UserRole.SUPERADMIN)
    me = (await client.get("/api/v1/auth/me", headers=root)).json()["user"]["id"]
    for body in ({"disabled": True}, {"password": NEW_PASSWORD}):
        response = await client.patch(f"/api/v1/users/{me}", json=body, headers=root)
        assert response.status_code == 409
        assert response.json()["code"] == "own_account"
    deleted = await client.delete(f"/api/v1/users/{me}", headers=root)
    assert deleted.status_code == 409
    assert deleted.json()["code"] == "cannot_delete_self"
    assert (await client.get("/api/v1/auth/me", headers=root)).status_code == 200


# The last SUPERADMIN


async def test_last_superadmin_cannot_be_demoted(
    client: httpx.AsyncClient, create_user: UserFactory, root: dict[str, str]
) -> None:
    me = (await client.get("/api/v1/auth/me", headers=root)).json()["user"]["id"]
    response = await client.patch(f"/api/v1/users/{me}", json={"role": "admin"}, headers=root)
    assert response.status_code == 409
    assert response.json()["code"] == "last_superadmin"

    # A disabled SUPERADMIN does not count.
    other = await _make(create_user, "other", UserRole.SUPERADMIN)
    await client.patch(f"/api/v1/users/{other.id}", json={"disabled": True}, headers=root)
    response = await client.patch(f"/api/v1/users/{me}", json={"role": "admin"}, headers=root)
    assert response.json()["code"] == "last_superadmin"

    # With a second active SUPERADMIN the demotion works.
    await client.patch(f"/api/v1/users/{other.id}", json={"disabled": False}, headers=root)
    response = await client.patch(f"/api/v1/users/{me}", json={"role": "admin"}, headers=root)
    assert response.status_code == 200
    assert response.json()["role"] == "admin"


async def test_superadmins_cannot_demote_each_other_at_the_same_time(
    client: httpx.AsyncClient, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    first = await _make(create_user, "first", UserRole.SUPERADMIN)
    second = await _make(create_user, "second", UserRole.SUPERADMIN)
    first_headers = await _headers(client, "first")
    second_headers = await _headers(client, "second")

    responses = await asyncio.gather(
        client.patch(f"/api/v1/users/{second.id}", json={"role": "user"}, headers=first_headers),
        client.patch(f"/api/v1/users/{first.id}", json={"role": "user"}, headers=second_headers),
    )
    statuses = sorted(response.status_code for response in responses)
    # The loser either still counts as SUPERADMIN and is stopped by the
    # last-SUPERADMIN check, or was already demoted when its request started.
    assert statuses[0] == 200
    assert statuses[1] in {403, 409}
    active = await fetch_value(
        db_engine,
        "SELECT count(*) FROM users WHERE role = 'superadmin' AND disabled_at IS NULL",
    )
    assert active == 1


# Deleting


async def test_delete_removes_the_account_its_profiles_and_sessions(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    db_engine: AsyncEngine,
    admin: dict[str, str],
) -> None:
    anna = await _make(create_user, "anna")
    anna_headers = await _headers(client, "anna")

    response = await client.delete(f"/api/v1/users/{anna.id}", headers=admin)
    assert response.status_code == 204
    assert (await client.get("/api/v1/auth/me", headers=anna_headers)).status_code == 401
    assert (await client.get(f"/api/v1/users/{anna.id}", headers=admin)).status_code == 404
    for statement in (
        "SELECT count(*) FROM profiles WHERE user_id = :id",
        "SELECT count(*) FROM auth_sessions WHERE user_id = :id",
    ):
        assert await fetch_value(db_engine, statement, id=anna.id) == 0
    assert await _audit(db_engine, "user.deleted") == [{"username": "anna", "role": "user"}]


async def test_superadmin_deletes_another_superadmin(
    client: httpx.AsyncClient, create_user: UserFactory, root: dict[str, str]
) -> None:
    other = await _make(create_user, "other", UserRole.SUPERADMIN)
    response = await client.delete(f"/api/v1/users/{other.id}", headers=root)
    assert response.status_code == 204


# Sessions of other accounts


async def test_admin_lists_and_signs_out_sessions_of_a_user(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    db_engine: AsyncEngine,
    admin: dict[str, str],
) -> None:
    anna = await _make(create_user, "anna")
    ben = await _make(create_user, "ben")
    phone = await login(client, "anna", device_name="Phone")
    laptop = await login(client, "anna", device_name="Laptop")
    ben_session = (await login(client, "ben"))["session"]["id"]

    listed = await client.get(f"/api/v1/users/{anna.id}/sessions", headers=admin)
    assert listed.status_code == 200
    items = listed.json()["items"]
    assert [item["device_name"] for item in items] == ["Phone", "Laptop"]
    assert not any(item["current"] for item in items)

    path = f"/api/v1/users/{anna.id}/sessions/{phone['session']['id']}"
    assert (await client.delete(path, headers=admin)).status_code == 204
    me = "/api/v1/auth/me"
    assert (await client.get(me, headers=bearer(phone["access_token"]))).status_code == 401
    assert (await client.get(me, headers=bearer(laptop["access_token"]))).status_code == 200
    reason = await fetch_value(
        db_engine,
        "SELECT revoked_reason FROM auth_sessions WHERE id = :id",
        id=uuid.UUID(phone["session"]["id"]),
    )
    assert reason == "revoked_by_admin"

    again = await client.delete(path, headers=admin)
    assert again.status_code == 404
    assert again.json()["code"] == "session_not_found"
    # Another account's session under this account's path does not exist.
    foreign = await client.delete(f"/api/v1/users/{anna.id}/sessions/{ben_session}", headers=admin)
    assert foreign.status_code == 404
    assert (await client.get(f"/api/v1/users/{ben.id}/sessions", headers=admin)).json()["items"]
