"""Connecting and authenticating ``/api/v1/events`` (BR-6, THREAT_MODEL WS-01, WS-03)."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Any

import httpx
import pytest
from redis.asyncio import Redis
from websockets.exceptions import InvalidStatus

from framehall.events import router as events_router
from framehall.events.bus import Audience, Event
from tests.accounts import UserFactory, execute, login_body
from tests.events.conftest import LiveServer, closed, receive, wait_until

UUID_TEXT = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$")
pytestmark = pytest.mark.usefixtures("clean_state")


async def _cookie_session(live: LiveServer) -> dict[str, str]:
    """Signs in like Studio; returns the cookies and the CSRF token."""
    response = await live.client.post(
        "/api/v1/auth/login", json=login_body(platform="web", use_cookies=True)
    )
    assert response.status_code == 200, response.text
    return {"csrf": response.json()["csrf_token"], **dict(response.cookies)}


async def _ticket(live: LiveServer, cookies: dict[str, str]) -> httpx.Response:
    return await live.client.post(
        "/api/v1/events/ticket",
        headers={
            "X-CSRF-Token": cookies["csrf"],
            "Origin": live.http_url,
            "Cookie": f"framehall_access={cookies['framehall_access']}",
        },
    )


async def test_an_access_token_authenticates_the_socket(
    live: LiveServer, create_user: UserFactory
) -> None:
    user = await create_user()
    token, _ = await live.sign_in()
    websocket, message = await live.socket(token)
    assert set(message) == {"type", "id", "ts", "data"}
    assert UUID_TEXT.match(message["id"])
    assert message["ts"].endswith("Z")
    assert message["data"] == {"user_id": str(user.id), "profile_id": None}
    await websocket.close()


async def test_a_ticket_authenticates_a_browser_socket(
    live: LiveServer, create_user: UserFactory
) -> None:
    await create_user()
    cookies = await _cookie_session(live)
    response = await _ticket(live, cookies)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ticket"].startswith("fhw_")
    assert body["expires_in"] == 30

    websocket = await live.connect(origin=live.http_url)
    await websocket.send(json.dumps({"type": "auth", "ticket": body["ticket"]}))
    assert (await receive(websocket))["type"] == "auth.ok"
    await websocket.close()

    # Single use.
    again = await live.connect(origin=live.http_url)
    await again.send(json.dumps({"type": "auth", "ticket": body["ticket"]}))
    assert await closed(again) == (4401, "invalid_ticket")


async def test_tickets_are_stored_hashed_and_expire(
    live: LiveServer, create_user: UserFactory, redis_url: str
) -> None:
    await create_user()
    ticket = (await _ticket(live, await _cookie_session(live))).json()["ticket"]
    redis = Redis.from_url(redis_url)
    try:
        keys = [key.decode() async for key in redis.scan_iter("framehall:events:ticket:*")]
        assert keys == ["framehall:events:ticket:" + hashlib.sha256(ticket.encode()).hexdigest()]
        assert 0 < await redis.ttl(keys[0]) <= 30
        stored = await redis.get(keys[0])
        assert isinstance(stored, bytes)
        assert ticket.encode() not in stored
    finally:
        await redis.aclose()


async def test_the_ticket_endpoint_needs_a_session_and_csrf(
    live: LiveServer, create_user: UserFactory
) -> None:
    await create_user()
    assert (await live.client.post("/api/v1/events/ticket")).status_code == 401
    cookies = await _cookie_session(live)
    response = await live.client.post(
        "/api/v1/events/ticket",
        headers={"Cookie": f"framehall_access={cookies['framehall_access']}"},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "csrf_failed"
    cross_site = await live.client.post(
        "/api/v1/events/ticket",
        headers={
            "X-CSRF-Token": cookies["csrf"],
            "Origin": "https://attacker.example",
            "Cookie": f"framehall_access={cookies['framehall_access']}",
        },
    )
    assert cross_site.status_code == 403


async def test_ticket_requests_are_rate_limited(live: LiveServer, create_user: UserFactory) -> None:
    await create_user()
    token, _ = await live.sign_in()
    statuses = [
        (await live.client.post("/api/v1/events/ticket", headers=live.headers(token))).status_code
        for _ in range(events_router.TICKETS_PER_SESSION.attempts + 1)
    ]
    assert statuses[:-1] == [200] * events_router.TICKETS_PER_SESSION.attempts
    assert statuses[-1] == 429


async def test_a_ticket_of_a_revoked_session_is_refused(
    live: LiveServer, create_user: UserFactory
) -> None:
    await create_user()
    cookies = await _cookie_session(live)
    ticket = (await _ticket(live, cookies)).json()["ticket"]
    await live.client.post(
        "/api/v1/auth/logout",
        headers={
            "X-CSRF-Token": cookies["csrf"],
            "Cookie": f"framehall_access={cookies['framehall_access']}",
        },
    )
    websocket = await live.connect(origin=live.http_url)
    await websocket.send(json.dumps({"type": "auth", "ticket": ticket}))
    assert await closed(websocket) == (4401, "session_revoked")


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://attacker.example"},
        {"Origin": "http://127.0.0.1:1"},  # same host, other port
        {"Origin": "null"},
        {"Sec-Fetch-Site": "cross-site"},
    ],
    ids=["other-site", "other-port", "null", "sec-fetch-site"],
)
async def test_cross_site_handshakes_are_refused(live: LiveServer, headers: dict[str, str]) -> None:
    with pytest.raises(InvalidStatus) as refused:
        await live.connect(headers=headers)
    assert refused.value.response.status_code == 403


async def test_same_origin_and_native_handshakes_are_accepted(
    live: LiveServer, create_user: UserFactory
) -> None:
    await create_user()
    token, _ = await live.sign_in()
    for origin in (live.http_url, None):  # Studio sends its origin; apps send none
        websocket = await live.connect(origin=origin)
        await websocket.send(json.dumps({"type": "auth", "token": token}))
        assert (await receive(websocket))["type"] == "auth.ok"
        await websocket.close()


async def test_invalid_and_expired_tokens_close_the_socket(
    live: LiveServer, create_user: UserFactory, db_engine: Any
) -> None:
    await create_user()
    token, body = await live.sign_in()
    websocket = await live.connect()
    await websocket.send(json.dumps({"type": "auth", "token": "fha_" + "x" * 43}))
    assert await closed(websocket) == (4401, "invalid_token")

    await execute(
        db_engine,
        "UPDATE auth_sessions SET access_expires_at = now() - interval '1 second' WHERE id = :id",
        id=uuid.UUID(body["session"]["id"]),
    )
    websocket = await live.connect()
    await websocket.send(json.dumps({"type": "auth", "token": token}))
    assert await closed(websocket) == (4401, "token_expired")


async def test_disabled_accounts_cannot_connect(
    live: LiveServer, create_user: UserFactory, db_engine: Any
) -> None:
    user = await create_user()
    token, _ = await live.sign_in()
    await execute(db_engine, "UPDATE users SET disabled_at = now() WHERE id = :id", id=user.id)
    websocket = await live.connect()
    await websocket.send(json.dumps({"type": "auth", "token": token}))
    assert await closed(websocket) == (4401, "invalid_token")


async def test_a_required_password_change_closes_with_4403(
    live: LiveServer, create_user: UserFactory, db_engine: Any
) -> None:
    user = await create_user()
    token, _ = await live.sign_in()
    await execute(
        db_engine, "UPDATE users SET password_change_required = true WHERE id = :id", id=user.id
    )
    websocket = await live.connect()
    await websocket.send(json.dumps({"type": "auth", "token": token}))
    assert await closed(websocket) == (4403, "password_change_required")


@pytest.mark.parametrize(
    "message",
    [
        "not json",
        json.dumps(["auth"]),
        json.dumps({"type": "hello", "token": "fha_x"}),
        json.dumps({"type": "auth"}),
        json.dumps({"type": "auth", "token": 5}),
        json.dumps({"type": "auth", "token": "fha_x", "ticket": "fhw_y"}),
        json.dumps({"type": "auth", "token": "fha_" + "x" * 5000}),
        b'{"type": "auth", "token": "fha_x"}',  # binary frame
    ],
    ids=["text", "list", "type", "no-credential", "number", "both", "too-long", "binary"],
)
async def test_malformed_auth_messages_close_with_4400(
    live: LiveServer, message: str | bytes
) -> None:
    websocket = await live.connect()
    await websocket.send(message)
    assert await closed(websocket) == (4400, "bad_auth_message")


async def test_sockets_that_do_not_authenticate_in_time_are_closed(
    live: LiveServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(events_router, "AUTH_TIMEOUT", 0.2)
    websocket = await live.connect()
    assert await closed(websocket) == (4408, "auth_timeout")


async def test_unauthenticated_sockets_are_capped(
    live: LiveServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(events_router, "MAX_PENDING_SOCKETS", 1)
    waiting = await live.connect()
    await wait_until(lambda: live.hub.pending == 1)
    refused = await live.connect()
    assert await closed(refused) == (1013, "server_busy")
    await waiting.close()


async def test_one_client_cannot_take_every_unauthenticated_slot(
    live: LiveServer, create_user: UserFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(events_router, "MAX_PENDING_SOCKETS_PER_CLIENT", 2)
    await create_user()
    token, _ = await live.sign_in()
    waiting = [await live.connect(), await live.connect()]
    await wait_until(lambda: live.hub.pending == 2)
    refused = await live.connect()
    assert await closed(refused) == (1013, "server_busy")

    other = await live.connect(source="127.0.0.2")  # another client still gets in
    await other.send(json.dumps({"type": "auth", "token": token}))
    assert (await receive(other))["type"] == "auth.ok"
    for websocket in (*waiting, other):
        await websocket.close()
    await wait_until(lambda: live.hub.pending == 0 and not live.hub.pending_by_client)


async def test_sockets_per_user_are_capped(
    live: LiveServer, create_user: UserFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(events_router, "MAX_SOCKETS_PER_USER", 2)
    await create_user()
    await create_user("ben")
    anna, body = await live.sign_in()
    anna_id = uuid.UUID(body["user"]["id"])
    ben, _ = await live.sign_in("ben")
    first, _ = await live.socket(anna)
    second, _ = await live.socket(anna)
    third = await live.connect()
    await third.send(json.dumps({"type": "auth", "token": anna}))
    assert await closed(third) == (4429, "too_many_sockets")
    other, _ = await live.socket(ben)  # other accounts are not affected
    await first.close()
    await wait_until(lambda: live.hub.sockets_of_user(anna_id) == 1)  # its place is free
    replacement, _ = await live.socket(anna)
    for websocket in (second, other, replacement):
        await websocket.close()


async def test_client_messages_after_auth_are_ignored(
    live: LiveServer, create_user: UserFactory
) -> None:
    user = await create_user()
    token, _ = await live.sign_in()
    websocket, _ = await live.socket(token)
    await websocket.send(json.dumps({"type": "subscribe", "topics": ["everything"]}))
    await websocket.send(b"\x00\x01")
    await live.publish(Event("test.ping", {}, Audience.for_users(user.id)))
    assert (await receive(websocket))["type"] == "test.ping"
    await websocket.close()


async def test_oversized_client_messages_close_the_socket(
    live: LiveServer, create_user: UserFactory
) -> None:
    await create_user()
    token, _ = await live.sign_in()
    websocket, _ = await live.socket(token)
    await websocket.send("x" * (events_router.WS_MAX_MESSAGE_BYTES + 1))
    code, _ = await closed(websocket)
    assert code == 1009
