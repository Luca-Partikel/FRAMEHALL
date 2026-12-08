"""``POST /api/v1/events/ticket`` and the ``/api/v1/events`` WebSocket (WP-B6).

A client opens the socket and authenticates with its first message, within
``AUTH_TIMEOUT`` seconds (AUTH_REQUIREMENTS BR-6):

- ``{"type": "auth", "token": "<access token>"}`` from native apps;
- ``{"type": "auth", "ticket": "<ticket>"}`` from Studio, which gets the
  ticket from ``POST /api/v1/events/ticket`` (cookie and CSRF protected).

The server answers ``auth.ok`` and then sends events in the envelope of
ADR-0007. Messages from the client after authentication are ignored.
Failures close the socket with the codes in ``CloseCode``; the close reason
is a short machine-readable word.
"""

from __future__ import annotations

import asyncio
import contextlib
import enum
import json
import time
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from framehall.api.errors import AppError, ProblemDetails
from framehall.auth.dependencies import (
    CurrentPrincipal,
    client_ip,
    get_rate_limiter,
    is_same_origin,
)
from framehall.auth.rate_limit import Limit, RateLimiter, RateLimiterUnavailableError
from framehall.auth.service import (
    InvalidTokenError,
    RequestOrigin,
    TokenExpiredError,
    authenticate,
)
from framehall.config import Settings
from framehall.db.ids import uuid7
from framehall.events.bus import Audience, Event
from framehall.events.hub import EventHub, EventSocket, SessionEnded, SocketState, load_state
from framehall.events.tickets import TICKET_SECONDS, issue_ticket, redeem_ticket
from framehall.events.types import AUTH_OK, REFRESHING, SESSION_REVOKED

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/events", tags=["events"])

AUTH_TIMEOUT = 5.0
# The authentication message; tokens and tickets are far shorter.
AUTH_MESSAGE_MAX_CHARS = 4096
# Largest WebSocket message the server reads (``framehall serve`` passes it to
# Uvicorn, which closes the socket with 1009 beyond it).
WS_MAX_MESSAGE_BYTES = 64 * 1024
# Per user and API process: enough for every tab and device of a household member.
MAX_SOCKETS_PER_USER = 16
# Sockets that have not authenticated yet, per API process (THREAT_MODEL WS-03),
# and of those per client (IPv4 address or IPv6 /64), so one client cannot
# take every slot.
MAX_PENDING_SOCKETS = 256
MAX_PENDING_SOCKETS_PER_CLIENT = 16
# A client that does not take an event within this time is disconnected.
SEND_TIMEOUT = 10.0
TICKETS_PER_SESSION = Limit("events-ticket", attempts=30, window_seconds=60)


class CloseCode(enum.IntEnum):
    """WebSocket close codes of ``/api/v1/events`` (documented in docs/API.md)."""

    NORMAL = 1000
    CROSS_SITE = 1008  # before the handshake completes: the client sees HTTP 403
    TRY_AGAIN_LATER = 1013
    BAD_MESSAGE = 4400
    NOT_AUTHENTICATED = 4401
    PASSWORD_CHANGE_REQUIRED = 4403
    AUTH_TIMEOUT = 4408
    TOO_MANY_SOCKETS = 4429


class EventTicket(BaseModel):
    ticket: str
    expires_in: int


class EventsUnavailableError(AppError):
    def __init__(self) -> None:
        super().__init__(
            503, "events_unavailable", "Live updates are temporarily unavailable. Try again."
        )


class _Closed(Exception):  # noqa: N818 - control flow: close the socket with ``code``
    def __init__(self, code: CloseCode, reason: str) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason


_PROBLEMS: dict[int | str, dict[str, Any]] = {
    code: {"model": ProblemDetails, "content": {"application/problem+json": {}}}
    for code in (401, 403, 429, 503)
}


@router.post(
    "/ticket",
    summary="A one-time ticket to authenticate the events WebSocket",
    responses=_PROBLEMS,
)
async def create_event_ticket(
    principal: CurrentPrincipal,
    request: Request,
    limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> EventTicket:
    """For browsers, which cannot read their access cookie. Open the WebSocket
    `/api/v1/events` and send `{"type": "auth", "ticket": "..."}` as the first
    message. A ticket works once, only for this session, for `expires_in` seconds."""
    redis: Redis = request.app.state.redis
    try:
        await limiter.hit(TICKETS_PER_SESSION, str(principal.session.id))
        ticket = await issue_ticket(redis, principal.session.id)
    except (RateLimiterUnavailableError, RedisError) as exc:
        log.error("event_ticket_unavailable", error=type(exc).__name__)
        raise EventsUnavailableError from None
    return EventTicket(ticket=ticket, expires_in=TICKET_SECONDS)


@router.websocket("")
async def events_socket(websocket: WebSocket) -> None:
    if not is_same_origin(websocket):
        await websocket.close(code=CloseCode.CROSS_SITE, reason="cross_site")
        return
    await websocket.accept()
    hub: EventHub = websocket.app.state.event_hub
    settings: Settings = websocket.app.state.settings
    socket: EventSocket | None = None
    client = RequestOrigin(ip_address=client_ip(websocket)).rate_limit_subject
    try:
        if (
            hub.pending >= MAX_PENDING_SOCKETS
            or hub.pending_by_client[client] >= MAX_PENDING_SOCKETS_PER_CLIENT
        ):
            raise _Closed(CloseCode.TRY_AGAIN_LATER, "server_busy")
        hub.start_pending(client)
        try:
            state = await _authenticate(websocket, hub)
        finally:
            hub.end_pending(client)
        if hub.sockets_of_user(state.user_id) >= MAX_SOCKETS_PER_USER:
            raise _Closed(CloseCode.TOO_MANY_SOCKETS, "too_many_sockets")
        socket = EventSocket(state)
        hub.add(socket)
        # Read the state again now that the socket receives events: a change
        # committed between the first read and ``add`` has no event left to come.
        await _reload(hub, socket)
        await _send(websocket, _auth_ok(socket.state))
        await _serve(websocket, hub, socket, settings.events_revalidate_seconds)
    except _Closed as closed:
        await _close(websocket, closed.code, closed.reason)
    except WebSocketDisconnect:
        pass
    finally:
        if socket is not None:
            hub.remove(socket)


async def _close(websocket: WebSocket, code: CloseCode, reason: str) -> None:
    with contextlib.suppress(WebSocketDisconnect, RuntimeError, OSError):
        await websocket.close(code=code, reason=reason)


async def _send(websocket: WebSocket, envelope: dict[str, Any]) -> None:
    try:
        await asyncio.wait_for(websocket.send_text(json.dumps(envelope)), SEND_TIMEOUT)
    except TimeoutError:
        raise _Closed(CloseCode.TRY_AGAIN_LATER, "too_slow") from None


def _auth_ok(state: SocketState) -> dict[str, Any]:
    data = {"user_id": state.user_id, "profile_id": state.profile_id}
    return Event(AUTH_OK, data, Audience.for_sessions(state.session_id), id=uuid7()).envelope()


# --- authentication ------------------------------------------------------------------------


async def _first_message(websocket: WebSocket) -> dict[str, Any]:
    try:
        message = await asyncio.wait_for(websocket.receive(), AUTH_TIMEOUT)
    except TimeoutError:
        raise _Closed(CloseCode.AUTH_TIMEOUT, "auth_timeout") from None
    if message["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(message.get("code", CloseCode.NORMAL))
    text = message.get("text")
    if text is None or len(text) > AUTH_MESSAGE_MAX_CHARS:
        raise _Closed(CloseCode.BAD_MESSAGE, "bad_auth_message")
    try:
        body = json.loads(text)
    except ValueError:
        raise _Closed(CloseCode.BAD_MESSAGE, "bad_auth_message") from None
    if not isinstance(body, dict) or body.get("type") != "auth":
        raise _Closed(CloseCode.BAD_MESSAGE, "bad_auth_message")
    credentials = [name for name in ("token", "ticket") if name in body]
    if len(credentials) != 1 or not isinstance(body[credentials[0]], str):
        raise _Closed(CloseCode.BAD_MESSAGE, "bad_auth_message")
    return body


async def _authenticate(websocket: WebSocket, hub: EventHub) -> SocketState:
    body = await _first_message(websocket)
    try:
        async with hub.sessionmaker() as db:
            if "ticket" in body:
                session_id = await redeem_ticket(websocket.app.state.redis, body["ticket"])
                if session_id is None:
                    raise _Closed(CloseCode.NOT_AUTHENTICATED, "invalid_ticket")
            else:
                try:
                    auth_session, _ = await authenticate(db, body["token"], client_ip(websocket))
                except TokenExpiredError:
                    raise _Closed(CloseCode.NOT_AUTHENTICATED, "token_expired") from None
                except InvalidTokenError:
                    raise _Closed(CloseCode.NOT_AUTHENTICATED, "invalid_token") from None
                session_id = auth_session.id
            return await load_state(db, session_id)
    except SessionEnded as ended:
        raise _closed_for(ended) from None
    except (SQLAlchemyError, RedisError, OSError) as exc:
        log.error("event_socket_auth_failed", error=type(exc).__name__)
        raise _Closed(CloseCode.TRY_AGAIN_LATER, "unavailable") from None


def _closed_for(ended: SessionEnded) -> _Closed:
    if ended.reason == "password_change_required":
        return _Closed(CloseCode.PASSWORD_CHANGE_REQUIRED, ended.reason)
    return _Closed(CloseCode.NOT_AUTHENTICATED, ended.reason)


# --- delivery ------------------------------------------------------------------------------


async def _serve(
    websocket: WebSocket, hub: EventHub, socket: EventSocket, revalidate_seconds: float
) -> None:
    """Deliver events until the client leaves or the session ends."""
    sender = asyncio.ensure_future(_deliver(websocket, hub, socket, revalidate_seconds))
    receiver = asyncio.ensure_future(_drain_client(websocket))
    try:
        done, _ = await asyncio.wait({sender, receiver}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in (sender, receiver):
            task.cancel()
        await asyncio.gather(sender, receiver, return_exceptions=True)
    if sender in done:
        sender.result()  # raises _Closed


async def _drain_client(websocket: WebSocket) -> None:
    """Read and ignore client messages; return when the client disconnects."""
    while True:
        message = await websocket.receive()
        if message["type"] == "websocket.disconnect":
            return


async def _deliver(
    websocket: WebSocket, hub: EventHub, socket: EventSocket, revalidate_seconds: float
) -> None:
    next_check = time.monotonic() + revalidate_seconds
    while True:
        if socket.overflowed:
            raise _Closed(CloseCode.TRY_AGAIN_LATER, "too_slow")
        try:
            envelope, audience = await asyncio.wait_for(
                socket.queue.get(), max(next_check - time.monotonic(), 0)
            )
        except TimeoutError:
            await _reload(hub, socket)
            next_check = time.monotonic() + revalidate_seconds
            continue
        kind = envelope["type"]
        if kind in REFRESHING:
            await _reload(hub, socket)
            next_check = time.monotonic() + revalidate_seconds
        if not socket.state.visible(audience):
            continue
        await _send(websocket, envelope)
        if kind == SESSION_REVOKED:
            raise _Closed(CloseCode.NOT_AUTHENTICATED, "session_revoked")


async def _reload(hub: EventHub, socket: EventSocket) -> None:
    try:
        async with hub.sessionmaker() as db:
            socket.state = await load_state(db, socket.state.session_id)
    except SessionEnded as ended:
        raise _closed_for(ended) from None
    except (SQLAlchemyError, OSError) as exc:
        log.error("event_socket_revalidation_failed", error=type(exc).__name__)
        raise _Closed(CloseCode.TRY_AGAIN_LATER, "unavailable") from None
