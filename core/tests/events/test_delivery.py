"""Who receives which event, and when sockets close (THREAT_MODEL WS-02, AUTHZ-05)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine
from websockets.asyncio.client import ClientConnection
from websockets.exceptions import ConnectionClosed

from framehall.db.ids import uuid7
from framehall.db.session import create_sessionmaker
from framehall.events import hub as events_hub
from framehall.events.bus import Audience, Event
from framehall.profiles.models import Profile
from framehall.users.models import UserRole
from tests.accounts import PASSWORD, UserFactory, execute
from tests.events.conftest import LiveFactory, LiveServer, closed, receive
from tests.library.catalogue import build

pytestmark = pytest.mark.usefixtures("clean_state")


async def _marker(live: LiveServer, websocket: ClientConnection, to: uuid.UUID | Audience) -> None:
    """Prove that nothing else is queued for ``websocket``: the next message is a marker.

    ``to`` is the socket's account, or an audience that reaches only this socket.
    """
    marker = str(uuid7())
    audience = to if isinstance(to, Audience) else Audience.for_users(to)
    await live.publish(Event("test.marker", {"marker": marker}, audience))
    message = await receive(websocket)
    assert message == {**message, "type": "test.marker", "data": {"marker": marker}}, message


async def _expect(websocket: ClientConnection, kind: str, **data: Any) -> dict[str, Any]:
    message = await receive(websocket)
    assert message["type"] == kind, message
    for key, value in data.items():
        assert message["data"][key] == value, message
    return message


async def _add_profile(
    db_engine: AsyncEngine, user_id: uuid.UUID, *, is_child: bool, max_age_rating: int | None
) -> uuid.UUID:
    async with create_sessionmaker(db_engine)() as db:
        profile = Profile(
            id=uuid7(),
            user_id=user_id,
            display_name="Kids" if is_child else "Grown-up",
            is_child=is_child,
            max_age_rating=max_age_rating,
        )
        db.add(profile)
        await db.commit()
        return profile.id


async def test_events_reach_only_their_accounts_and_sessions(
    live: LiveServer, create_user: UserFactory
) -> None:
    anna = await create_user()
    ben = await create_user("ben")
    first, first_login = await live.sign_in()
    second, second_login = await live.sign_in()
    ben_token, _ = await live.sign_in("ben")
    anna_1, _ = await live.socket(first)
    anna_2, _ = await live.socket(second)
    ben_socket, _ = await live.socket(ben_token)

    await live.publish(Event("test.account", {"n": 1}, Audience.for_users(anna.id)))
    await _expect(anna_1, "test.account", n=1)
    await _expect(anna_2, "test.account", n=1)
    await _marker(live, ben_socket, ben.id)

    session_id = uuid.UUID(first_login["session"]["id"])
    await live.publish(Event("test.session", {"n": 2}, Audience.for_sessions(session_id)))
    await _expect(anna_1, "test.session", n=2)
    other_session = uuid.UUID(second_login["session"]["id"])
    await _marker(live, anna_2, Audience.for_sessions(other_session))
    await _marker(live, ben_socket, ben.id)

    await live.publish(Event("test.everyone", {"n": 3}, Audience(signed_in=True)))
    for websocket in (anna_1, anna_2, ben_socket):
        await _expect(websocket, "test.everyone", n=3)
        await websocket.close()


async def test_user_events_reach_only_account_managers(
    live: LiveServer, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    accounts = {
        "root": await create_user("root", role=UserRole.SUPERADMIN),
        "adam": await create_user("adam", role=UserRole.ADMIN),
        "anna": await create_user("anna"),
        "kid": await create_user("kid", role=UserRole.CHILD),
    }
    tokens = {name: (await live.sign_in(name))[0] for name in accounts}
    sockets = {name: (await live.socket(token))[0] for name, token in tokens.items()}

    response = await live.client.post(
        "/api/v1/users",
        json={"username": "carl", "password": PASSWORD},
        headers=live.headers(tokens["adam"]),
    )
    assert response.status_code == 201, response.text
    carl = response.json()["id"]
    for name in ("root", "adam"):
        await _expect(sockets[name], "users.changed", user_id=carl, change="created")
    for name in ("anna", "kid"):
        await _marker(live, sockets[name], accounts[name].id)

    # An administrator on a child profile does not receive them either.
    kids = await _add_profile(db_engine, accounts["adam"].id, is_child=True, max_age_rating=6)
    selected = await live.client.post(
        f"/api/v1/profiles/{kids}/select", json={}, headers=live.headers(tokens["adam"])
    )
    assert selected.status_code == 200, selected.text
    await _expect(sockets["adam"], "profile.selected", profile_id=str(kids))
    response = await live.client.patch(
        f"/api/v1/users/{carl}", json={"disabled": True}, headers=live.headers(tokens["root"])
    )
    assert response.status_code == 200, response.text
    await _expect(sockets["root"], "users.changed", user_id=carl, change="updated")
    await _marker(live, sockets["adam"], accounts["adam"].id)
    for websocket in sockets.values():
        await websocket.close()


async def test_content_events_follow_the_active_profile(
    live: LiveServer, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    anna = await create_user()
    grown_up = await _add_profile(db_engine, anna.id, is_child=False, max_age_rating=None)
    kids = await _add_profile(db_engine, anna.id, is_child=True, max_age_rating=12)
    token, _ = await live.sign_in()
    websocket, hello = await live.socket(token)
    assert hello["data"]["profile_id"] is None

    # No profile yet and the account has a child profile: no content at all.
    await live.publish(Event("test.content", {"rating": 0}, Audience.for_content(0)))
    await _marker(live, websocket, anna.id)

    async def select(profile_id: uuid.UUID) -> None:
        response = await live.client.post(
            f"/api/v1/profiles/{profile_id}/select", json={}, headers=live.headers(token)
        )
        assert response.status_code == 200, response.text
        await _expect(websocket, "profile.selected", profile_id=str(profile_id))

    await select(grown_up)
    for rating in (None, 18):
        await live.publish(Event("test.content", {"rating": rating}, Audience.for_content(rating)))
        await _expect(websocket, "test.content", rating=rating)

    await select(kids)
    for rating in (None, 16, 12):
        await live.publish(Event("test.content", {"rating": rating}, Audience.for_content(rating)))
    await _expect(websocket, "test.content", rating=12)  # unrated and 16 were held back
    await _marker(live, websocket, anna.id)
    await websocket.close()


async def test_progress_reaches_only_the_profile_that_played(
    live: LiveServer, create_user: UserFactory, db_engine: AsyncEngine, tmp_path: Path
) -> None:
    """Security LIB-3: what one profile watched stays out of the other profiles' sockets."""
    anna = await create_user()
    grown_up = await _add_profile(db_engine, anna.id, is_child=False, max_age_rating=None)
    kids = await _add_profile(db_engine, anna.id, is_child=True, max_age_rating=16)
    hook = (await build(db_engine, tmp_path)).ids["hook"]  # rated 12
    tokens, only = {}, {}
    for profile_id in (grown_up, kids):
        tokens[profile_id], login = await live.sign_in()
        only[profile_id] = Audience.for_sessions(uuid.UUID(login["session"]["id"]))
    sockets = {}
    for profile_id, token in tokens.items():
        sockets[profile_id], _ = await live.socket(token)
        response = await live.client.post(
            f"/api/v1/profiles/{profile_id}/select", json={}, headers=live.headers(token)
        )
        assert response.status_code == 200, response.text
        await _expect(sockets[profile_id], "profile.selected", profile_id=str(profile_id))

    for player, other in ((grown_up, kids), (kids, grown_up)):
        response = await live.client.put(
            f"/api/v1/items/{hook}/progress",
            json={"position_seconds": 60},
            headers=live.headers(tokens[player]),
        )
        assert response.status_code == 200, response.text
        await _expect(
            sockets[player], "progress.updated", profile_id=str(player), item_id=str(hook)
        )
        # One bus message reaches every socket of the process at once: had the
        # other profile's socket been sent the update, it would come before the marker.
        await _marker(live, sockets[other], only[other])
        await _marker(live, sockets[player], only[player])
    for websocket in sockets.values():
        await websocket.close()


async def test_a_restriction_change_applies_to_open_sockets(
    live: LiveServer, create_user: UserFactory, db_engine: AsyncEngine
) -> None:
    anna = await create_user()
    await create_user("adam", role=UserRole.ADMIN)
    kids = await _add_profile(db_engine, anna.id, is_child=True, max_age_rating=12)
    token, _ = await live.sign_in()
    admin, _ = await live.sign_in("adam")
    await live.client.post(f"/api/v1/profiles/{kids}/select", json={}, headers=live.headers(token))
    websocket, hello = await live.socket(token)
    assert hello["data"]["profile_id"] == str(kids)

    response = await live.client.patch(
        f"/api/v1/profiles/{kids}", json={"max_age_rating": 16}, headers=live.headers(admin)
    )
    assert response.status_code == 200, response.text
    await _expect(
        websocket, "profiles.changed", user_id=str(anna.id), profile_id=str(kids), change="updated"
    )
    await live.publish(Event("test.content", {"rating": 16}, Audience.for_content(16)))
    await _expect(websocket, "test.content", rating=16)
    await websocket.close()


async def test_role_changes_apply_to_open_sockets(
    live: LiveServer, create_user: UserFactory
) -> None:
    anna = await create_user()
    await create_user("root", role=UserRole.SUPERADMIN)
    token, _ = await live.sign_in()
    root, _ = await live.sign_in("root")
    websocket, _ = await live.socket(token)

    async def set_role(role: str) -> None:
        response = await live.client.patch(
            f"/api/v1/users/{anna.id}", json={"role": role}, headers=live.headers(root)
        )
        assert response.status_code == 200, response.text

    await set_role("admin")
    await _expect(websocket, "account.updated", user_id=str(anna.id))
    # Re-read before delivery: the promoted account receives the change itself.
    await _expect(websocket, "users.changed", user_id=str(anna.id), change="updated")

    await set_role("user")
    await _expect(websocket, "account.updated", user_id=str(anna.id))
    await _marker(live, websocket, anna.id)
    await websocket.close()


async def test_signing_out_closes_only_that_sessions_sockets(
    live: LiveServer, create_user: UserFactory
) -> None:
    anna = await create_user()
    first, _ = await live.sign_in()
    second, _ = await live.sign_in()
    leaving, _ = await live.socket(first)
    staying, _ = await live.socket(second)

    response = await live.client.post("/api/v1/auth/logout", headers=live.headers(first))
    assert response.status_code == 204
    await _expect(leaving, "session.revoked", reason="logout")
    assert await closed(leaving) == (4401, "session_revoked")
    await _marker(live, staying, anna.id)
    await staying.close()


async def test_revoking_a_session_closes_its_sockets(
    live: LiveServer, create_user: UserFactory
) -> None:
    await create_user()
    first, _ = await live.sign_in()
    second, second_login = await live.sign_in()
    websocket, _ = await live.socket(second)
    response = await live.client.delete(
        f"/api/v1/auth/sessions/{second_login['session']['id']}", headers=live.headers(first)
    )
    assert response.status_code == 204
    await _expect(websocket, "session.revoked", reason="revoked_by_user")
    assert await closed(websocket) == (4401, "session_revoked")


async def test_a_password_change_closes_the_other_sessions(
    live: LiveServer, create_user: UserFactory
) -> None:
    anna = await create_user()
    current, _ = await live.sign_in()
    other, _ = await live.sign_in()
    here, _ = await live.socket(current)
    there, _ = await live.socket(other)
    response = await live.client.post(
        "/api/v1/auth/password",
        json={"current_password": PASSWORD, "new_password": "a brand new passphrase 2026"},
        headers=live.headers(current),
    )
    assert response.status_code == 204, response.text
    await _expect(there, "session.revoked", reason="password_changed")
    assert await closed(there) == (4401, "session_revoked")
    await _marker(live, here, anna.id)
    await here.close()


async def test_refresh_token_reuse_closes_the_socket(
    live: LiveServer, create_user: UserFactory
) -> None:
    await create_user()
    token, body = await live.sign_in()
    websocket, _ = await live.socket(token)
    stolen = body["refresh_token"]
    refreshed = await live.client.post("/api/v1/auth/refresh", json={"refresh_token": stolen})
    assert refreshed.status_code == 200, refreshed.text
    again = await live.client.post(
        "/api/v1/auth/refresh", json={"refresh_token": refreshed.json()["refresh_token"]}
    )
    assert again.status_code == 200, again.text
    reused = await live.client.post("/api/v1/auth/refresh", json={"refresh_token": stolen})
    assert reused.status_code == 401
    await _expect(websocket, "session.revoked", reason="refresh_token_reuse")
    assert await closed(websocket) == (4401, "session_revoked")


async def test_disabling_and_deleting_accounts_close_their_sockets(
    live: LiveServer, create_user: UserFactory
) -> None:
    anna = await create_user()
    ben = await create_user("ben")
    await create_user("adam", role=UserRole.ADMIN)
    admin, _ = await live.sign_in("adam")
    admin_socket, _ = await live.socket(admin)
    anna_socket, _ = await live.socket((await live.sign_in())[0])
    ben_socket, _ = await live.socket((await live.sign_in("ben"))[0])

    response = await live.client.patch(
        f"/api/v1/users/{anna.id}", json={"disabled": True}, headers=live.headers(admin)
    )
    assert response.status_code == 200, response.text
    await _expect(anna_socket, "session.revoked", reason="user_disabled")
    assert await closed(anna_socket) == (4401, "session_revoked")

    response = await live.client.delete(f"/api/v1/users/{ben.id}", headers=live.headers(admin))
    assert response.status_code == 204, response.text
    await _expect(ben_socket, "session.revoked", reason="account_deleted")
    assert await closed(ben_socket) == (4401, "session_revoked")

    await _expect(admin_socket, "users.changed", user_id=str(anna.id), change="updated")
    await _expect(admin_socket, "users.changed", user_id=str(ben.id), change="deleted")
    await admin_socket.close()


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        (
            "UPDATE auth_sessions SET revoked_at = now(), revoked_reason = 'revoked_by_admin'"
            " WHERE user_id = :id",
            (4401, "session_revoked"),
        ),
        (
            # Idle past the refresh token; the absolute lifetime (expires_at) is never
            # earlier than that (ck_auth_sessions_tokens_within_lifetime).
            "UPDATE auth_sessions SET refresh_expires_at = now() WHERE user_id = :id",
            (4401, "session_revoked"),
        ),
        ("UPDATE users SET disabled_at = now() WHERE id = :id", (4401, "session_revoked")),
        ("DELETE FROM users WHERE id = :id", (4401, "session_revoked")),
        (
            "UPDATE users SET password_change_required = true WHERE id = :id",
            (4403, "password_change_required"),
        ),
    ],
    ids=["revoked", "idle", "disabled", "deleted", "password-change"],
)
async def test_sockets_notice_changes_without_an_event(
    start_live: LiveFactory,
    create_user: UserFactory,
    db_engine: AsyncEngine,
    statement: str,
    expected: tuple[int, str],
) -> None:
    """Changes made while Redis was away (or from outside the API) still close sockets."""
    live = await start_live(events_revalidate_seconds=0.3)
    anna = await create_user()
    websocket, _ = await live.socket((await live.sign_in())[0])
    await execute(db_engine, statement, id=anna.id)
    assert await closed(websocket, within=3) == expected


async def test_the_hub_resubscribes_after_losing_redis(
    live: LiveServer, create_user: UserFactory, redis_url: str
) -> None:
    anna = await create_user()
    websocket, _ = await live.socket((await live.sign_in())[0])
    redis = Redis.from_url(redis_url)
    try:
        assert await redis.client_kill_filter(_type="pubsub") >= 1
    finally:
        await redis.aclose()
    async with asyncio.timeout(10):
        while True:  # events published while it reconnects are lost; keep trying
            await live.publish(Event("test.back", {}, Audience.for_users(anna.id)))
            try:
                message = json.loads(await asyncio.wait_for(websocket.recv(), 0.25))
            except TimeoutError:
                continue
            assert message["type"] == "test.back"
            break
    await websocket.close()


async def test_a_socket_that_falls_behind_is_closed(
    live: LiveServer, create_user: UserFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(events_hub, "QUEUE_SIZE", 2)
    anna = await create_user()
    websocket, _ = await live.socket((await live.sign_in())[0])
    wire = Event("test.flood", {}, Audience.for_users(anna.id)).to_wire()
    for _ in range(3):  # no await in between: the socket cannot take any of them yet
        live.hub.dispatch(wire)
    received = 0
    with contextlib.suppress(ConnectionClosed):  # raised once the server closes it
        async with asyncio.timeout(3):
            async for _ in websocket:
                received += 1
    assert received <= 2
    assert (websocket.close_code, websocket.close_reason) == (1013, "too_slow")
