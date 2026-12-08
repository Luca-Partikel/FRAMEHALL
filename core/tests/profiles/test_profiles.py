"""Profile management, selection and PIN lockout (WP-B4, AZ-4, PIN-1/2, RL-4, AU-1)."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall.db.ids import uuid7
from framehall.db.session import create_sessionmaker
from framehall.profiles import service
from framehall.profiles.models import Profile
from framehall.profiles.pins import verify_pin
from framehall.profiles.service import MAX_PROFILES_PER_ACCOUNT
from framehall.users.models import User, UserRole
from tests.accounts import PASSWORD, UserFactory, bearer, execute, fetch_value, login

PROFILES = "/api/v1/profiles"
PIN = "2468"
WRONG_PIN = "1357"

Headers = dict[str, str]


async def _audit(db_engine: AsyncEngine, action: str) -> list[Any]:
    async with db_engine.connect() as connection:
        rows = await connection.execute(
            text("SELECT details FROM audit_events WHERE action = :action ORDER BY id"),
            {"action": action},
        )
        return [row[0] for row in rows]


async def _sign_in(client: httpx.AsyncClient, username: str, **extra: Any) -> Headers:
    return bearer((await login(client, username, **extra))["access_token"])


async def _add_profile(
    db_engine: AsyncEngine,
    user: User,
    name: str,
    *,
    is_child: bool = False,
    max_age_rating: int | None = None,
) -> uuid.UUID:
    """Insert a profile directly, bypassing the service checks."""
    async with create_sessionmaker(db_engine)() as db:
        profile = Profile(
            id=uuid7(),
            user_id=user.id,
            display_name=name,
            is_child=is_child,
            max_age_rating=max_age_rating,
        )
        db.add(profile)
        await db.commit()
        return profile.id


async def _profiles(client: httpx.AsyncClient, headers: Headers) -> dict[str, dict[str, Any]]:
    response = await client.get(PROFILES, headers=headers)
    assert response.status_code == 200, response.text
    return {item["display_name"]: item for item in response.json()["items"]}


async def _select(
    client: httpx.AsyncClient, headers: Headers, profile_id: object, pin: str | None = None
) -> httpx.Response:
    body = {} if pin is None else {"pin": pin}
    return await client.post(f"{PROFILES}/{profile_id}/select", json=body, headers=headers)


async def _set_pin(
    client: httpx.AsyncClient, headers: Headers, profile_id: object, pin: str = PIN
) -> None:
    response = await client.put(f"{PROFILES}/{profile_id}/pin", json={"pin": pin}, headers=headers)
    assert response.status_code == 204, response.text


@pytest.fixture
async def anna(create_user: UserFactory) -> User:
    return await create_user("anna")


# Listing and managing own profiles


async def test_accounts_list_their_profiles_and_see_the_active_one(
    client: httpx.AsyncClient, anna: User
) -> None:
    headers = await _sign_in(client, "anna")
    listed = await _profiles(client, headers)
    assert list(listed) == ["Anna"]
    assert listed["Anna"]["active"] is False
    assert listed["Anna"]["has_pin"] is False
    assert listed["Anna"]["user_id"] == str(anna.id)

    selected = await _select(client, headers, listed["Anna"]["id"])
    assert selected.status_code == 200, selected.text
    assert selected.json()["active"] is True
    assert (await _profiles(client, headers))["Anna"]["active"] is True
    me = await client.get("/api/v1/auth/sessions", headers=headers)
    current = next(item for item in me.json()["items"] if item["current"])
    assert current["profile_id"] == listed["Anna"]["id"]


async def test_users_create_rename_and_delete_their_profiles(
    client: httpx.AsyncClient, anna: User, db_engine: AsyncEngine
) -> None:
    headers = await _sign_in(client, "anna")
    created = await client.post(
        PROFILES, json={"display_name": "Guest", "language": "de-AT"}, headers=headers
    )
    assert created.status_code == 201, created.text
    guest = created.json()
    assert (guest["display_name"], guest["language"], guest["is_child"]) == (
        "Guest",
        "de-AT",
        False,
    )

    taken = await client.post(PROFILES, json={"display_name": "Guest"}, headers=headers)
    assert taken.status_code == 409
    assert taken.json()["code"] == "profile_name_taken"

    renamed = await client.patch(
        f"{PROFILES}/{guest['id']}",
        json={"display_name": "Visitor", "language": None},
        headers=headers,
    )
    assert renamed.status_code == 200, renamed.text
    assert (renamed.json()["display_name"], renamed.json()["language"]) == ("Visitor", None)
    clash = await client.patch(
        f"{PROFILES}/{guest['id']}", json={"display_name": "Anna"}, headers=headers
    )
    assert clash.status_code == 409
    assert clash.json()["code"] == "profile_name_taken"

    deleted = await client.delete(f"{PROFILES}/{guest['id']}", headers=headers)
    assert deleted.status_code == 204
    assert list(await _profiles(client, headers)) == ["Anna"]
    assert [d["changed"] for d in await _audit(db_engine, "profile.updated")] == [
        ["display_name", "language"]
    ]
    assert len(await _audit(db_engine, "profile.created")) == 1
    assert len(await _audit(db_engine, "profile.deleted")) == 1


async def test_an_account_keeps_one_profile_and_has_at_most_twenty(
    client: httpx.AsyncClient, anna: User
) -> None:
    headers = await _sign_in(client, "anna")
    only = (await _profiles(client, headers))["Anna"]["id"]
    last = await client.delete(f"{PROFILES}/{only}", headers=headers)
    assert last.status_code == 409
    assert last.json()["code"] == "last_profile"

    for number in range(2, MAX_PROFILES_PER_ACCOUNT + 1):
        response = await client.post(PROFILES, json={"display_name": f"P{number}"}, headers=headers)
        assert response.status_code == 201, response.text
    too_many = await client.post(PROFILES, json={"display_name": "One more"}, headers=headers)
    assert too_many.status_code == 409
    assert too_many.json()["code"] == "too_many_profiles"


@pytest.mark.parametrize(
    "body",
    [
        {"display_name": ""},
        {"display_name": "x" * 51},
        {"display_name": "Ok", "language": "not a tag"},
        {"display_name": "Ok", "max_age_rating": 22},
        {"display_name": "Ok", "max_age_rating": -1},
    ],
)
async def test_invalid_profiles_are_rejected(
    client: httpx.AsyncClient, anna: User, body: dict[str, Any]
) -> None:
    headers = await _sign_in(client, "anna")
    response = await client.post(PROFILES, json=body, headers=headers)
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("field", ["display_name", "is_child"])
async def test_required_fields_cannot_be_cleared(
    client: httpx.AsyncClient, anna: User, field: str
) -> None:
    headers = await _sign_in(client, "anna")
    profile_id = (await _profiles(client, headers))["Anna"]["id"]
    response = await client.patch(f"{PROFILES}/{profile_id}", json={field: None}, headers=headers)
    assert response.status_code == 422, response.text


async def test_deleting_the_active_profile_clears_it_from_the_session(
    client: httpx.AsyncClient, anna: User, db_engine: AsyncEngine
) -> None:
    headers = await _sign_in(client, "anna")
    guest = (await client.post(PROFILES, json={"display_name": "Guest"}, headers=headers)).json()
    assert (await _select(client, headers, guest["id"])).status_code == 200
    assert (await client.delete(f"{PROFILES}/{guest['id']}", headers=headers)).status_code == 204
    active = await fetch_value(db_engine, "SELECT count(profile_id) FROM auth_sessions")
    assert active == 0


# Restrictions


@pytest.mark.parametrize(
    "change",
    [{"is_child": True, "max_age_rating": 6}, {"max_age_rating": 12}, {"is_child": False}],
)
async def test_users_cannot_change_restrictions(
    client: httpx.AsyncClient, anna: User, change: dict[str, Any]
) -> None:
    headers = await _sign_in(client, "anna")
    profile_id = (await _profiles(client, headers))["Anna"]["id"]
    patched = await client.patch(f"{PROFILES}/{profile_id}", json=change, headers=headers)
    assert patched.status_code == 403
    assert patched.json()["code"] == "permission_denied"
    created = await client.post(PROFILES, json={"display_name": "Kids", **change}, headers=headers)
    assert created.status_code == 403
    assert created.json()["code"] == "permission_denied"


async def test_administrators_restrict_profiles_and_the_change_is_audited(
    client: httpx.AsyncClient, create_user: UserFactory, anna: User, db_engine: AsyncEngine
) -> None:
    await create_user("adam", role=UserRole.ADMIN)
    admin = await _sign_in(client, "adam")
    listed = await client.get(f"/api/v1/users/{anna.id}/profiles", headers=admin)
    assert listed.status_code == 200, listed.text
    profile_id = listed.json()["items"][0]["id"]

    missing_rating = await client.patch(
        f"{PROFILES}/{profile_id}", json={"is_child": True}, headers=admin
    )
    assert missing_rating.status_code == 422
    assert missing_rating.json()["code"] == "invalid_restriction"

    patched = await client.patch(
        f"{PROFILES}/{profile_id}", json={"is_child": True, "max_age_rating": 12}, headers=admin
    )
    assert patched.status_code == 200, patched.text
    assert (patched.json()["is_child"], patched.json()["max_age_rating"]) == (True, 12)
    assert await _audit(db_engine, "profile.restrictions.changed") == [
        {
            "user_id": str(anna.id),
            "is_child": {"from": False, "to": True},
            "max_age_rating": {"from": None, "to": 12},
        }
    ]

    created = await client.post(
        f"/api/v1/users/{anna.id}/profiles",
        json={"display_name": "Teen", "max_age_rating": 16},
        headers=admin,
    )
    assert created.status_code == 201, created.text
    assert (created.json()["user_id"], created.json()["max_age_rating"]) == (str(anna.id), 16)


async def test_administrators_cannot_manage_profiles_of_higher_roles(
    client: httpx.AsyncClient, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    await create_user("adam", role=UserRole.ADMIN)
    root = await create_user("root", role=UserRole.SUPERADMIN)
    other_admin = await create_user("alma", role=UserRole.ADMIN)
    admin = await _sign_in(client, "adam")
    for target in (root, other_admin):
        listed = await client.get(f"/api/v1/users/{target.id}/profiles", headers=admin)
        assert listed.status_code == 403
        assert listed.json()["code"] == "cannot_manage_user"
        profile_id = await fetch_value(
            db_engine, "SELECT id FROM profiles WHERE user_id = :id", id=target.id
        )
        patched = await client.patch(
            f"{PROFILES}/{profile_id}", json={"max_age_rating": 6}, headers=admin
        )
        assert patched.status_code == 403
        assert patched.json()["code"] == "cannot_manage_user"
    unknown = await client.get(f"/api/v1/users/{uuid.uuid4()}/profiles", headers=admin)
    assert unknown.status_code == 404
    assert unknown.json()["code"] == "user_not_found"


async def test_profiles_of_other_accounts_are_not_found(
    client: httpx.AsyncClient, create_user: UserFactory, anna: User, db_engine: AsyncEngine
) -> None:
    """Without profiles.restrict, another account's profile looks like a missing one."""
    await create_user("tom")
    await create_user("adam", role=UserRole.ADMIN)
    tom_profile = await fetch_value(
        db_engine,
        "SELECT p.id FROM profiles p JOIN users u ON u.id = p.user_id WHERE u.username = 'tom'",
    )
    headers = await _sign_in(client, "anna")
    calls = [
        ("PATCH", f"{PROFILES}/{tom_profile}", {"display_name": "Mine"}),
        ("DELETE", f"{PROFILES}/{tom_profile}", None),
        ("PUT", f"{PROFILES}/{tom_profile}/pin", {"pin": PIN}),
        ("DELETE", f"{PROFILES}/{tom_profile}/pin", None),
        ("POST", f"{PROFILES}/{tom_profile}/select", {}),
        ("PATCH", f"{PROFILES}/{uuid.uuid4()}", {"display_name": "Mine"}),
    ]
    for method, path, body in calls:
        response = await client.request(method, path, json=body, headers=headers)
        assert response.status_code == 404, (method, path, response.text)
        assert response.json()["code"] == "profile_not_found"
    # Administrators manage other accounts' profiles but select only their own.
    admin = await _sign_in(client, "adam")
    response = await _select(client, admin, tom_profile)
    assert response.status_code == 404
    assert response.json()["code"] == "profile_not_found"


# CHILD accounts and child profiles


async def test_child_accounts_get_child_profiles(
    client: httpx.AsyncClient, create_user: UserFactory, anna: User, db_engine: AsyncEngine
) -> None:
    root = await create_user("root", role=UserRole.SUPERADMIN)
    assert root
    admin = await _sign_in(client, "root")
    created = await client.post(
        "/api/v1/users",
        json={"username": "kiddo", "password": PASSWORD, "role": "child"},
        headers=admin,
    )
    assert created.status_code == 201, created.text
    kiddo = created.json()["id"]
    first = (await client.get(f"/api/v1/users/{kiddo}/profiles", headers=admin)).json()["items"]
    assert [(p["is_child"], p["max_age_rating"]) for p in first] == [(True, 0)]

    # A new profile of a CHILD account is a child profile; it cannot be made otherwise.
    second = await client.post(
        f"/api/v1/users/{kiddo}/profiles", json={"display_name": "Two"}, headers=admin
    )
    assert second.status_code == 201, second.text
    assert (second.json()["is_child"], second.json()["max_age_rating"]) == (True, 0)
    refused = await client.patch(
        f"{PROFILES}/{second.json()['id']}", json={"is_child": False}, headers=admin
    )
    assert refused.status_code == 422
    assert refused.json()["code"] == "invalid_restriction"

    # Turning an account into a CHILD account turns its profiles into child profiles.
    await _add_profile(db_engine, anna, "Teen", max_age_rating=16)
    demoted = await client.patch(f"/api/v1/users/{anna.id}", json={"role": "child"}, headers=admin)
    assert demoted.status_code == 200, demoted.text
    rows = (await client.get(f"/api/v1/users/{anna.id}/profiles", headers=admin)).json()["items"]
    assert sorted((p["display_name"], p["is_child"], p["max_age_rating"]) for p in rows) == [
        ("Anna", True, 0),
        ("Teen", True, 16),
    ]
    assert (await _audit(db_engine, "user.updated"))[-1]["child_profiles"] == 2


async def test_child_accounts_select_only_child_profiles(
    client: httpx.AsyncClient, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    kid = await create_user("kid", role=UserRole.CHILD)
    # A non-child profile on a CHILD account can only come from outside the API.
    grown_up = await _add_profile(db_engine, kid, "Grown-up")
    headers = await _sign_in(client, "kid")
    profiles = await _profiles(client, headers)
    assert (await _select(client, headers, profiles["Kid"]["id"])).status_code == 200
    refused = await _select(client, headers, grown_up)
    assert refused.status_code == 403
    assert refused.json()["code"] == "profile_not_allowed"
    # CHILD accounts manage no profiles at all.
    created = await client.post(PROFILES, json={"display_name": "Mine"}, headers=headers)
    assert created.status_code == 403
    assert created.json()["code"] == "permission_denied"


async def test_nothing_is_managed_while_a_child_profile_is_active(
    client: httpx.AsyncClient, anna: User, db_engine: AsyncEngine
) -> None:
    kids = await _add_profile(db_engine, anna, "Kids", is_child=True, max_age_rating=6)
    headers = await _sign_in(client, "anna")
    own = (await _profiles(client, headers))["Anna"]["id"]
    await _set_pin(client, headers, own)
    assert (await _select(client, headers, kids)).status_code == 200

    calls = [
        ("POST", PROFILES, {"display_name": "Sneaky"}),
        ("PATCH", f"{PROFILES}/{kids}", {"display_name": "Big kids"}),
        ("DELETE", f"{PROFILES}/{kids}", None),
        ("PUT", f"{PROFILES}/{own}/pin", {"pin": "0482"}),
        ("DELETE", f"{PROFILES}/{own}/pin", None),
    ]
    for method, path, body in calls:
        response = await client.request(method, path, json=body, headers=headers)
        assert response.status_code == 403, (method, path, response.text)
        assert response.json()["code"] == "child_profile_active"
    # Switching back still works, with the PIN.
    assert (await _select(client, headers, own)).json()["code"] == "pin_required"
    assert (await _select(client, headers, own, PIN)).status_code == 200


async def test_administration_is_blocked_while_a_child_profile_is_active(
    client: httpx.AsyncClient, create_user: UserFactory, anna: User, db_engine: AsyncEngine
) -> None:
    """A child at an administrator's device cannot create an unrestricted account."""
    adam = await create_user("adam", role=UserRole.ADMIN)
    kids = await _add_profile(db_engine, adam, "Kids", is_child=True, max_age_rating=6)
    headers = await _sign_in(client, "adam")
    assert (await _select(client, headers, kids)).status_code == 200
    calls = [
        ("GET", "/api/v1/users", None),
        ("POST", "/api/v1/users", {"username": "escape", "password": PASSWORD}),
        ("PATCH", f"/api/v1/users/{anna.id}", {"disabled": True}),
        ("GET", f"/api/v1/users/{anna.id}/sessions", None),
        ("GET", f"/api/v1/users/{anna.id}/profiles", None),
        ("POST", f"/api/v1/users/{anna.id}/profiles", {"display_name": "Free"}),
    ]
    for method, path, body in calls:
        response = await client.request(method, path, json=body, headers=headers)
        assert response.status_code == 403, (method, path, response.text)
        assert response.json()["code"] == "child_profile_active"
    own = (await _profiles(client, headers))["Adam"]["id"]
    assert (await _select(client, headers, own)).status_code == 200
    assert (await client.get("/api/v1/users", headers=headers)).status_code == 200


# PINs


async def test_pins_protect_selection(
    client: httpx.AsyncClient, anna: User, db_engine: AsyncEngine
) -> None:
    headers = await _sign_in(client, "anna")
    profile_id = (await _profiles(client, headers))["Anna"]["id"]
    await _set_pin(client, headers, profile_id)
    stored = await fetch_value(
        db_engine, "SELECT pin_hash FROM profiles WHERE id = :id", id=uuid.UUID(profile_id)
    )
    assert stored.startswith("$argon2id$")
    assert PIN not in stored
    assert (await _profiles(client, headers))["Anna"]["has_pin"] is True
    assert await _audit(db_engine, "profile.pin.set") == [{"user_id": str(anna.id)}]

    missing = await _select(client, headers, profile_id)
    assert missing.status_code == 403
    assert missing.json()["code"] == "pin_required"
    wrong = await _select(client, headers, profile_id, WRONG_PIN)
    assert wrong.status_code == 403
    assert wrong.json()["code"] == "invalid_pin"
    assert (await _select(client, headers, profile_id, PIN)).status_code == 200
    # The active profile needs no PIN again in this session.
    assert (await _select(client, headers, profile_id)).status_code == 200

    removed = await client.delete(f"{PROFILES}/{profile_id}/pin", headers=headers)
    assert removed.status_code == 204
    other_session = await _sign_in(client, "anna", device_name="Tablet")
    assert (await _select(client, other_session, profile_id)).status_code == 200
    assert len(await _audit(db_engine, "profile.pin.removed")) == 1


@pytest.mark.parametrize(
    "pin", ["123", "12345", "123456789", "12a4", " 1234", "\uff11\uff12\uff13\uff14"]
)
async def test_pins_have_four_digits(client: httpx.AsyncClient, anna: User, pin: str) -> None:
    headers = await _sign_in(client, "anna")
    profile_id = (await _profiles(client, headers))["Anna"]["id"]
    response = await client.put(f"{PROFILES}/{profile_id}/pin", json={"pin": pin}, headers=headers)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "validation_error"


async def test_weak_pins_are_refused(client: httpx.AsyncClient, anna: User) -> None:
    headers = await _sign_in(client, "anna")
    profile_id = (await _profiles(client, headers))["Anna"]["id"]
    for pin in ("0000", "1234", "4321"):
        response = await client.put(
            f"{PROFILES}/{profile_id}/pin", json={"pin": pin}, headers=headers
        )
        assert response.status_code == 422, response.text
        assert response.json()["code"] == "weak_pin"
    assert (await _profiles(client, headers))["Anna"]["has_pin"] is False


async def test_changing_a_pin_needs_a_recent_password(
    client: httpx.AsyncClient, anna: User, db_engine: AsyncEngine
) -> None:
    signed_in = await login(client, "anna")
    headers = bearer(signed_in["access_token"])
    profile_id = (await _profiles(client, headers))["Anna"]["id"]
    await execute(
        db_engine,
        "UPDATE auth_sessions SET password_verified_at = now() - interval '11 minutes'",
    )
    for method in ("PUT", "DELETE"):
        response = await client.request(
            method, f"{PROFILES}/{profile_id}/pin", json={"pin": PIN}, headers=headers
        )
        assert response.status_code == 403
        assert response.json()["code"] == "reauthentication_required"
    confirmed = await client.post(
        "/api/v1/auth/reauthenticate", json={"password": PASSWORD}, headers=headers
    )
    assert confirmed.status_code == 204
    await _set_pin(client, headers, profile_id)


async def test_five_wrong_pins_lock_the_profile_in_that_session(
    client: httpx.AsyncClient, anna: User, db_engine: AsyncEngine
) -> None:
    owner = await _sign_in(client, "anna")
    profile_id = (await _profiles(client, owner))["Anna"]["id"]
    await _set_pin(client, owner, profile_id)
    shared = await _sign_in(client, "anna", device_name="Living room TV")

    for _ in range(5):
        response = await _select(client, shared, profile_id, WRONG_PIN)
        assert response.json()["code"] == "invalid_pin"
    locked = await _select(client, shared, profile_id, PIN)
    assert locked.status_code == 429
    assert locked.json()["code"] == "rate_limited"
    assert int(locked.headers["Retry-After"]) > 14 * 60
    assert await _audit(db_engine, "profile.pin.locked") == [
        {"user_id": str(anna.id), "scope": "session"}
    ]
    # Other sessions are not affected.
    assert (await _select(client, owner, profile_id, PIN)).status_code == 200


async def test_ten_wrong_pins_a_day_lock_the_profile_until_the_password_is_entered(
    client: httpx.AsyncClient, anna: User, db_engine: AsyncEngine
) -> None:
    owner = await _sign_in(client, "anna")
    profile_id = (await _profiles(client, owner))["Anna"]["id"]
    await _set_pin(client, owner, profile_id)
    for device in ("TV", "Tablet"):
        session = await _sign_in(client, "anna", device_name=device)
        for _ in range(5):
            assert (await _select(client, session, profile_id, WRONG_PIN)).status_code == 403

    fresh = await _sign_in(client, "anna", device_name="Phone")
    # Signing in on the phone entered the password, which lifts the lock: lock again.
    for device in ("TV 2", "Tablet 2"):
        session = await _sign_in(client, "anna", device_name=device)
        for _ in range(5):
            await _select(client, session, profile_id, WRONG_PIN)
    locked = await _select(client, fresh, profile_id, PIN)
    assert locked.status_code == 423
    assert locked.json()["code"] == "profile_locked"
    assert (await _profiles(client, fresh))["Anna"]["pin_locked"] is True
    scopes = [details["scope"] for details in await _audit(db_engine, "profile.pin.locked")]
    assert scopes.count("account_password") == 2
    assert len(await _audit(db_engine, "profile.pin.unlocked")) == 1  # by the phone sign-in

    confirmed = await client.post(
        "/api/v1/auth/reauthenticate", json={"password": PASSWORD}, headers=fresh
    )
    assert confirmed.status_code == 204
    assert (await _profiles(client, fresh))["Anna"]["pin_locked"] is False
    assert (await _select(client, fresh, profile_id, PIN)).status_code == 200
    assert (
        await _audit(db_engine, "profile.pin.unlocked")
        == [{"user_id": str(anna.id), "via": "account_password"}] * 2
    )


async def test_setting_a_new_pin_lifts_the_lock(
    client: httpx.AsyncClient, anna: User, db_engine: AsyncEngine
) -> None:
    headers = await _sign_in(client, "anna")
    profile_id = (await _profiles(client, headers))["Anna"]["id"]
    await _set_pin(client, headers, profile_id)
    await execute(
        db_engine,
        "UPDATE profiles SET pin_locked_at = now() WHERE id = :id",
        id=uuid.UUID(profile_id),
    )
    assert (await _select(client, headers, profile_id, PIN)).status_code == 423
    await _set_pin(client, headers, profile_id, "8642")
    assert (await _select(client, headers, profile_id, "8642")).status_code == 200


async def test_parallel_guesses_are_counted_before_they_are_verified(
    client: httpx.AsyncClient,
    anna: User,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A burst of PINs in one session gets at most 5 verifications (Security B4-1)."""
    owner = await _sign_in(client, "anna")
    profile_id = (await _profiles(client, owner))["Anna"]["id"]
    await _set_pin(client, owner, profile_id)
    shared = await _sign_in(client, "anna", device_name="Living room TV")

    verified = 0
    five_running = asyncio.Event()
    real_verify = verify_pin

    async def slow_verify(pepper: bytes, stored: str, pin: str) -> bool:
        nonlocal verified
        verified += 1
        if verified >= 5:
            five_running.set()
        await asyncio.sleep(0.25)  # about the cost of Argon2 in production
        return await real_verify(pepper, stored, pin)

    monkeypatch.setattr(service, "verify_pin", slow_verify)
    guesses = [f"{number:04d}" for number in range(39) if f"{number:04d}" != PIN]
    burst = [asyncio.create_task(_select(client, shared, profile_id, pin)) for pin in guesses]
    await asyncio.wait_for(five_running.wait(), timeout=10)
    right = await _select(client, shared, profile_id, PIN)  # the 40th guess, while 5 still verify
    answers = await asyncio.gather(*burst)

    assert right.status_code in {423, 429}, right.text
    assert verified == 5
    codes = sorted(response.json()["code"] for response in answers)
    assert codes.count("invalid_pin") == 5
    assert set(codes) <= {"invalid_pin", "rate_limited", "profile_locked"}
    # More than 10 attempts counted for the profile: locked until the password is entered.
    assert (await _select(client, owner, profile_id, PIN)).json()["code"] == "profile_locked"
    scopes = [details["scope"] for details in await _audit(db_engine, "profile.pin.locked")]
    assert scopes.count("account_password") == 1
    assert scopes.count("session") == 1


async def test_correct_pins_do_not_count_towards_the_daily_limit(
    client: httpx.AsyncClient, anna: User, db_engine: AsyncEngine
) -> None:
    headers = await _sign_in(client, "anna")
    profiles = await _profiles(client, headers)
    protected = profiles["Anna"]["id"]
    await _set_pin(client, headers, protected)
    other = (await client.post(PROFILES, json={"display_name": "Guest"}, headers=headers)).json()
    for _ in range(12):  # switching back and forth enters the PIN every time
        assert (await _select(client, headers, protected, PIN)).status_code == 200
        assert (await _select(client, headers, other["id"])).status_code == 200
    assert await _audit(db_engine, "profile.pin.locked") == []


async def test_an_administrator_setting_a_new_pin_clears_the_failure_count(
    client: httpx.AsyncClient, create_user: UserFactory, anna: User
) -> None:
    await create_user("adam", role=UserRole.ADMIN)
    owner = await _sign_in(client, "anna")  # signed in before the lock
    profile_id = (await _profiles(client, owner))["Anna"]["id"]
    await _set_pin(client, owner, profile_id)
    for device in ("TV", "Tablet"):
        session = await _sign_in(client, "anna", device_name=device)
        for _ in range(5):
            await _select(client, session, profile_id, WRONG_PIN)
    assert (await _select(client, owner, profile_id, PIN)).json()["code"] == "profile_locked"

    admin = await _sign_in(client, "adam")
    await _set_pin(client, admin, profile_id, "9753")
    assert (await _select(client, owner, profile_id, "9753")).status_code == 200
