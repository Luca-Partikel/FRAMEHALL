"""The audit log (``/api/v1/audit``) and diagnostics (``/api/v1/system/diagnostics``)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall import sandbox
from framehall.config import DATA_FOLDERS
from framehall.db.migrations import script_heads
from framehall.db.session import create_sessionmaker
from framehall.server import diagnostics
from framehall.server.audit import record_audit_event
from framehall.users.models import UserRole
from tests.accounts import PASSWORD, UserFactory, bearer, execute, login, login_body

AUDIT = "/api/v1/audit"
DIAGNOSTICS = "/api/v1/system/diagnostics"
Headers = dict[str, str]


@pytest.fixture
async def root(client: httpx.AsyncClient, create_user: UserFactory) -> Headers:
    await create_user("root", role=UserRole.SUPERADMIN)
    return bearer((await login(client, "root"))["access_token"])


@pytest.fixture
async def clean_jobs(db_engine: AsyncEngine) -> AsyncIterator[None]:
    await execute(db_engine, "TRUNCATE jobs CASCADE")
    yield
    await execute(db_engine, "TRUNCATE jobs CASCADE")


async def _record(db_engine: AsyncEngine, action: str, **fields: Any) -> uuid.UUID:
    async with create_sessionmaker(db_engine)() as db:
        event_id = record_audit_event(db, action, **fields).id
        await db.commit()
    return event_id


async def _actions(client: httpx.AsyncClient, headers: Headers, **params: Any) -> list[str]:
    response = await client.get(AUDIT, params=params, headers=headers)
    assert response.status_code == 200, response.text
    return [event["action"] for event in response.json()["items"]]


async def test_the_audit_log_shows_what_happened_newest_first(
    client: httpx.AsyncClient, root: Headers, create_user: UserFactory
) -> None:
    created = await client.post(
        "/api/v1/users",
        json={"username": "tom", "password": PASSWORD, "role": "user"},
        headers=root,
    )
    assert created.status_code == 201, created.text
    tom_id = created.json()["id"]
    failed = await client.post(
        "/api/v1/auth/login", json=login_body("tom", "not the password of tom")
    )
    assert failed.status_code == 401, failed.text

    response = await client.get(AUDIT, headers=root)
    assert response.status_code == 200, response.text
    events = response.json()["items"]
    assert [event["action"] for event in events] == [
        "auth.login.failed",
        "user.created",
        "auth.login.succeeded",
    ]
    login_failed, user_created, signed_in = events
    assert user_created["actor_username"] == "root"
    assert (user_created["target_type"], user_created["target_id"]) == ("user", tom_id)
    assert user_created["details"] == {"username": "tom", "role": "user"}
    assert user_created["ip_address"] is not None
    assert signed_in["actor_username"] == "root"
    assert "password" not in str(login_failed["details"])
    assert response.json()["next_cursor"] is None


async def test_the_audit_log_is_filtered_and_paged(
    client: httpx.AsyncClient, root: Headers, db_engine: AsyncEngine
) -> None:
    actor, target = uuid.uuid4(), uuid.uuid4()
    await _record(db_engine, "a_b.created", actor_user_id=actor)
    await _record(db_engine, "axb.created")
    await _record(db_engine, "item.updated", target_type="item", target_id=target)
    await _record(db_engine, "item.updated", target_type="item", target_id=uuid.uuid4())
    # The login of root is the newest event.
    assert await _actions(client, root, action="item.updated", target_id=str(target)) == [
        "item.updated"
    ]
    assert await _actions(client, root, action="item.*", target_type="item") == [
        "item.updated",
        "item.updated",
    ]
    assert await _actions(client, root, action="item.*", target_type="profile") == []
    assert await _actions(client, root, action="axb.created") == ["axb.created"]
    # "_" is a letter here, not a wildcard.
    assert await _actions(client, root, action="a_b.*") == ["a_b.created"]
    assert await _actions(client, root, actor_user_id=str(actor)) == ["a_b.created"]
    gone = await client.get(AUDIT, params={"actor_user_id": str(actor)}, headers=root)
    assert gone.json()["items"][0]["actor_username"] is None

    now = datetime.now(UTC)
    assert await _actions(client, root, since=(now + timedelta(minutes=1)).isoformat()) == []
    assert len(await _actions(client, root, until=(now + timedelta(minutes=1)).isoformat())) == 5
    assert await _actions(client, root, until=(now - timedelta(hours=1)).isoformat()) == []

    seen: list[str] = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        page = (await client.get(AUDIT, params=params, headers=root)).json()
        seen += [event["id"] for event in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    everything = (await client.get(AUDIT, headers=root)).json()["items"]
    assert seen == [event["id"] for event in everything]
    assert len(seen) == 5


@pytest.mark.parametrize(
    "params",
    [
        {"action": "Auth.*"},
        {"action": "auth.*.failed"},
        {"action": "auth%"},
        {"target_type": "Item"},
        {"since": "2026-12-08T10:00:00"},  # no time zone
        {"actor_user_id": "someone"},
    ],
)
async def test_bad_audit_filters_are_refused(
    client: httpx.AsyncClient, root: Headers, params: dict[str, str]
) -> None:
    response = await client.get(AUDIT, params=params, headers=root)
    assert (response.status_code, response.json()["code"]) == (422, "validation_error")


@pytest.mark.parametrize("role", [UserRole.ADMIN, UserRole.USER, UserRole.CHILD])
async def test_only_superadmins_read_the_audit_log(
    client: httpx.AsyncClient, create_user: UserFactory, role: UserRole
) -> None:
    await create_user("tom", role=role)
    tom = bearer((await login(client, "tom"))["access_token"])
    response = await client.get(AUDIT, headers=tom)
    assert (response.status_code, response.json()["code"]) == (403, "permission_denied")
    assert (await client.get(AUDIT)).status_code == 401


async def test_diagnostics_show_the_state_of_the_server(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    db_engine: AsyncEngine,
    clean_jobs: None,
) -> None:
    await create_user("adam", role=UserRole.ADMIN)
    adam = bearer((await login(client, "adam"))["access_token"])
    now = datetime.now(UTC)
    for queue, state, finished in (
        ("media", "queued", None),
        ("media", "retry_scheduled", None),
        ("media", "running", None),
        ("media", "failed", now),
        ("media", "failed", now - timedelta(days=2)),
        ("default", "paused", None),
        ("default", "succeeded", now),
    ):
        running = state == "running"
        async with db_engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO jobs (id, type, queue, state, priority, payload, max_attempts, "
                    "finished_at, lease_owner, lease_expires_at) VALUES (:id, 'test.job', :queue, "
                    ":state, 0, '{}', 1, :finished, :owner, :lease)"
                ),
                {
                    "id": uuid.uuid4(),
                    "queue": queue,
                    "state": state,
                    "finished": finished,
                    "owner": "worker-1" if running else None,
                    "lease": now + timedelta(minutes=1) if running else None,
                },
            )

    response = await client.get(DIAGNOSTICS, headers=adam)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["database"]["status"] == "ok"
    assert body["database"]["revisions"] == body["database"]["expected_revisions"]
    assert body["database"]["expected_revisions"] == sorted(script_heads())
    assert body["database"]["server_version"]
    assert uuid.UUID(body["server_id"])
    assert body["valkey"] == {"status": "ok"}
    assert body["profile_pictures"]["status"] == ("ok" if sandbox.available() else "unavailable")
    assert body["profile_pictures"]["landlock_abi"] == sandbox.landlock_abi()
    assert body["jobs"] == [
        {"queue": "default", "queued": 0, "running": 0, "paused": 1, "failed_last_day": 0},
        {"queue": "media", "queued": 2, "running": 1, "paused": 0, "failed_last_day": 1},
    ]
    folders = [space["folder"] for space in body["storage"]]
    assert set(folders) <= set(DATA_FOLDERS)
    assert all(space["total_bytes"] >= space["free_bytes"] >= 0 for space in body["storage"])
    assert "/" not in str(body["storage"])


async def test_a_failed_check_says_only_that_it_failed(
    client: httpx.AsyncClient, create_user: UserFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = uuid.uuid4().hex

    async def refused(*_: object) -> bool:
        msg = f"valkey refused the password {secret}"
        raise ConnectionError(msg)

    monkeypatch.setattr(diagnostics, "_ping", refused)
    await create_user("root", role=UserRole.SUPERADMIN)
    root = bearer((await login(client, "root"))["access_token"])
    response = await client.get(DIAGNOSTICS, headers=root)
    assert response.status_code == 200
    assert response.json()["valkey"] == {"status": "error"}
    assert secret not in response.text
    assert response.json()["database"]["status"] == "ok"


async def test_a_database_that_needs_migrating_is_an_error(
    client: httpx.AsyncClient, create_user: UserFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(diagnostics, "script_heads", lambda: {"ffffffffffff"})
    await create_user("root", role=UserRole.SUPERADMIN)
    root = bearer((await login(client, "root"))["access_token"])
    database = (await client.get(DIAGNOSTICS, headers=root)).json()["database"]
    assert database["status"] == "error"
    assert database["expected_revisions"] == ["ffffffffffff"]
    assert database["revisions"] == sorted(script_heads())


@pytest.mark.parametrize("role", [UserRole.USER, UserRole.CHILD])
async def test_only_administrators_see_diagnostics(
    client: httpx.AsyncClient, create_user: UserFactory, role: UserRole
) -> None:
    await create_user("tom", role=role)
    tom = bearer((await login(client, "tom"))["access_token"])
    response = await client.get(DIAGNOSTICS, headers=tom)
    assert (response.status_code, response.json()["code"]) == (403, "permission_denied")
