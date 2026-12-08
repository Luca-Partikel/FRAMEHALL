"""Server settings (``/api/v1/settings``, WP-B7): validated, versioned, audited."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall.events.bus import Event
from framehall.events.types import SETTINGS_UPDATED
from framehall.server import settings as server_settings
from framehall.users.models import User, UserRole
from tests.accounts import PASSWORD, UserFactory, bearer, execute, fetch_value, login

SETTINGS = "/api/v1/settings"
ALL_ROLES = ["superadmin", "admin", "user", "child"]
Headers = dict[str, str]


@pytest.fixture
async def admin(create_user: UserFactory) -> User:
    return await create_user("adam", role=UserRole.ADMIN)


@pytest.fixture
async def adam(client: httpx.AsyncClient, admin: User) -> Headers:
    return bearer((await login(client, "adam"))["access_token"])


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[Event]:
    events: list[Event] = []
    monkeypatch.setattr(
        server_settings, "publish_after_commit", lambda _, event: events.append(event)
    )
    return events


async def _change(
    client: httpx.AsyncClient, headers: Headers, version: int, **settings: Any
) -> httpx.Response:
    return await client.patch(
        SETTINGS, json={"version": version, "settings": settings}, headers=headers
    )


async def _audit(db_engine: AsyncEngine) -> list[dict[str, Any]]:
    rows = await fetch_value(
        db_engine,
        "SELECT coalesce(jsonb_agg(jsonb_build_object('action', action, 'actor', actor_user_id, "
        "'target_type', target_type, 'details', details) ORDER BY id), '[]') "
        "FROM audit_events WHERE action = 'settings.changed'",
    )
    return json.loads(rows) if isinstance(rows, str) else list(rows)


async def test_settings_start_at_their_defaults(client: httpx.AsyncClient, adam: Headers) -> None:
    response = await client.get(SETTINGS, headers=adam)
    assert response.status_code == 200, response.text
    body = response.json()
    defaults = {"server_name": "FRAMEHALL", "download_roles": ALL_ROLES}
    assert body["version"] == 1
    assert body["updated_by"] is None
    assert body["settings"] == body["defaults"] == defaults
    assert body["customised"] == []


async def test_a_change_is_versioned_audited_announced_and_shown(
    client: httpx.AsyncClient,
    adam: Headers,
    admin: User,
    db_engine: AsyncEngine,
    sent: list[Event],
) -> None:
    changed = await _change(client, adam, 1, server_name="  Wohnzimmer   Kino ")
    assert changed.status_code == 200, changed.text
    body = changed.json()
    assert body["version"] == 2
    assert body["updated_by"] == str(admin.id)
    assert body["settings"] == {"server_name": "Wohnzimmer Kino", "download_roles": ALL_ROLES}
    assert body["defaults"]["server_name"] == "FRAMEHALL"
    assert body["customised"] == ["server_name"]
    assert (await client.get(SETTINGS, headers=adam)).json() == body

    # Every client sees the new name, also before signing in.
    info = await client.get("/api/v1/system/info")
    assert info.json()["server_name"] == "Wohnzimmer Kino"

    [audit] = await _audit(db_engine)
    assert audit["actor"] == str(admin.id)
    assert audit["target_type"] == "server_settings"
    assert audit["details"] == {
        "version": 2,
        "changes": {"server_name": {"old": "FRAMEHALL", "new": "Wohnzimmer Kino"}},
        "customised": ["server_name"],
    }
    assert [(event.type, event.data) for event in sent] == [
        (SETTINGS_UPDATED, {"version": 2, "settings": ["server_name"]})
    ]
    assert sent[0].audience.signed_in

    # The same value again changes nothing: no new version, record or event.
    same = await _change(client, adam, 2, server_name="Wohnzimmer Kino")
    assert same.json()["version"] == 2
    assert len(await _audit(db_engine)) == 1
    assert len(sent) == 1


async def test_a_change_based_on_an_old_version_is_refused(
    client: httpx.AsyncClient, adam: Headers, db_engine: AsyncEngine
) -> None:
    assert (await _change(client, adam, 1, server_name="Erste")).status_code == 200
    stale = await _change(client, adam, 1, server_name="Zweite")
    assert stale.status_code == 409
    assert (stale.json()["code"], stale.json()["version"]) == ("settings_version_conflict", 2)
    assert (await client.get(SETTINGS, headers=adam)).json()["settings"]["server_name"] == "Erste"
    assert len(await _audit(db_engine)) == 1


async def test_null_returns_a_setting_to_its_default(
    client: httpx.AsyncClient, adam: Headers, db_engine: AsyncEngine
) -> None:
    await _change(client, adam, 1, server_name="Kino", download_roles=["user", "admin"])
    reset = await _change(client, adam, 2, server_name=None)
    body = reset.json()
    assert body["version"] == 3
    assert body["settings"] == {"server_name": "FRAMEHALL", "download_roles": ["admin", "user"]}
    assert body["customised"] == ["download_roles"]
    stored = await fetch_value(db_engine, "SELECT document FROM server_settings")
    assert stored == {"download_roles": ["admin", "user"]}


@pytest.mark.parametrize(
    "changes",
    [
        {"server_name": ""},
        {"server_name": "   "},
        {"server_name": "x" * 101},
        {"server_name": "Kino\u202e"},
        {"server_name": "Kino\nKeller"},
        {"server_name": "Kino\tKeller"},
        {"download_roles": ["guest"]},
        {"download_roles": "user"},
        {"theme": "dark"},
    ],
)
async def test_invalid_settings_are_refused(
    client: httpx.AsyncClient, adam: Headers, changes: dict[str, Any]
) -> None:
    response = await client.patch(SETTINGS, json={"version": 1, "settings": changes}, headers=adam)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "validation_error"
    assert (await client.get(SETTINGS, headers=adam)).json()["version"] == 1


async def test_roles_are_kept_once_in_role_order(client: httpx.AsyncClient, adam: Headers) -> None:
    response = await _change(client, adam, 1, download_roles=["child", "user", "child", "admin"])
    assert response.json()["settings"]["download_roles"] == ["admin", "user", "child"]
    nobody = await _change(client, adam, 2, download_roles=[])
    assert nobody.json()["settings"]["download_roles"] == []


@pytest.mark.parametrize("role", [UserRole.USER, UserRole.CHILD])
async def test_only_administrators_see_and_change_settings(
    client: httpx.AsyncClient, create_user: UserFactory, role: UserRole
) -> None:
    await create_user("tom", role=role)
    tom = bearer((await login(client, "tom"))["access_token"])
    for response in (
        await client.get(SETTINGS, headers=tom),
        await _change(client, tom, 1, server_name="Meins"),
    ):
        assert (response.status_code, response.json()["code"]) == (403, "permission_denied")
    assert (await client.get(SETTINGS)).status_code == 401


async def test_settings_this_version_cannot_read_are_kept_but_ignored(
    client: httpx.AsyncClient, adam: Headers, db_engine: AsyncEngine
) -> None:
    """Written by a newer FRAMEHALL, say: defaults apply until someone sets them."""
    await execute(
        db_engine,
        "UPDATE server_settings SET document = CAST(:document AS jsonb)",
        document=json.dumps({"server_name": ["Kino"], "dimmer": 3}),
    )
    body = (await client.get(SETTINGS, headers=adam)).json()
    assert body["settings"]["server_name"] == "FRAMEHALL"
    assert body["customised"] == []
    await _change(client, adam, 1, download_roles=["admin"])
    stored = await fetch_value(db_engine, "SELECT document FROM server_settings")
    assert stored == {"server_name": ["Kino"], "dimmer": 3, "download_roles": ["admin"]}


async def test_passwords_may_not_contain_the_server_name_in_effect(
    client: httpx.AsyncClient, adam: Headers, create_user: UserFactory
) -> None:
    await _change(client, adam, 1, server_name="Lindenhof")
    weak = "lindenhof winter garten"
    tom = await create_user("tom", role=UserRole.USER)
    for response in (
        await client.post(
            "/api/v1/users",
            json={"username": "tina", "password": weak, "role": "user"},
            headers=adam,
        ),
        await client.patch(f"/api/v1/users/{tom.id}", json={"password": weak}, headers=adam),
        await client.post(
            "/api/v1/auth/password",
            json={"current_password": PASSWORD, "new_password": weak},
            headers=adam,
        ),
    ):
        assert (response.status_code, response.json()["code"]) == (422, "weak_password")


async def test_system_info_names_the_configured_server_without_a_database(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def unreachable(*_: object) -> str:
        raise OperationalError("SELECT", {}, OSError("connection refused"))

    monkeypatch.setattr(server_settings, "server_name", unreachable)
    info = await client.get("/api/v1/system/info")
    assert (info.status_code, info.json()["server_name"]) == (200, "FRAMEHALL")
