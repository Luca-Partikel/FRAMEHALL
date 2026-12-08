"""Fan-out of bus events to the WebSockets of this process.

One subscription to the bus channel per API process feeds every open socket. A
socket keeps the state that decides what it may receive (account, role,
active profile and its restriction) and re-reads it from the database:

- on events that change it (``events.types.REFRESHING``), before delivering them;
- every ``events_revalidate_seconds`` in any case, so a missed event
  (Redis was away) cannot keep a revoked session or a lifted restriction.

``session.revoked`` addressed to a socket is delivered and the socket is
closed (THREAT_MODEL AUTHZ-05).
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from framehall.auth.dependencies import Principal
from framehall.auth.models import AuthSession
from framehall.auth.permissions import Permission, has_permission
from framehall.events import hints
from framehall.events.bus import Audience, Event, channel_for, parse_wire
from framehall.profiles.restrictions import (
    ContentRestriction,
    ProfileRequiredError,
    active_profile,
    restriction_for,
)
from framehall.users.models import User, UserRole

log = structlog.get_logger(__name__)

QUEUE_SIZE = 256
_RECONNECT_DELAYS = (0.5, 1.0, 2.0, 5.0)


class SessionEnded(Exception):  # noqa: N818 - a state, not an error
    """The socket's session is no longer valid."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class SocketState:
    user_id: uuid.UUID
    session_id: uuid.UUID
    role: UserRole
    profile_id: uuid.UUID | None
    child_profile_active: bool
    # None: content needs a profile selection first (ProfileRequiredError).
    restriction: ContentRestriction | None

    def visible(self, audience: Audience) -> bool:
        if not addressed(audience, self.user_id, self.session_id):
            return False
        if audience.permission is not None:
            try:
                permission = Permission(audience.permission)
            except ValueError:
                return False
            if self.child_profile_active or not has_permission(self.role, permission):
                return False
        if audience.profiles and self.profile_id not in audience.profiles:
            return False
        return not audience.content or (
            self.restriction is not None and self.restriction.allows(audience.age_rating)
        )


def addressed(audience: Audience, user_id: uuid.UUID, session_id: uuid.UUID) -> bool:
    return audience.signed_in or user_id in audience.users or session_id in audience.sessions


async def load_state(db: AsyncSession, session_id: uuid.UUID) -> SocketState:
    """The current state of a socket's session; raises ``SessionEnded`` if it is over."""
    row = (
        await db.execute(
            select(AuthSession, User)
            .join(User, User.id == AuthSession.user_id)
            .where(AuthSession.id == session_id)
        )
    ).first()
    if row is None:
        raise SessionEnded("session_revoked")
    auth_session, user = row
    now = datetime.now(UTC)
    # A socket outlives its access token, but not its session: revoked, idle
    # past the refresh token, or past the absolute lifetime.
    if (
        auth_session.is_revoked
        or user.is_disabled
        or auth_session.refresh_expires_at <= now
        or auth_session.expires_at <= now
    ):
        raise SessionEnded("session_revoked")
    if user.password_change_required:
        raise SessionEnded("password_change_required")
    principal = Principal(user=user, session=auth_session, via_cookie=False)
    profile = await active_profile(db, principal)
    try:
        restriction: ContentRestriction | None = await restriction_for(db, principal)
    except ProfileRequiredError:
        restriction = None
    return SocketState(
        user_id=user.id,
        session_id=auth_session.id,
        role=user.role,
        profile_id=profile.id if profile else None,
        child_profile_active=bool(profile and profile.is_child),
        restriction=restriction,
    )


class EventSocket:
    """The server side of one authenticated socket: a bounded queue of events."""

    def __init__(self, state: SocketState) -> None:
        self.state = state
        self.queue: asyncio.Queue[tuple[dict[str, Any], Audience]] = asyncio.Queue(QUEUE_SIZE)
        self.overflowed = False

    def offer(self, envelope: dict[str, Any], audience: Audience) -> None:
        if not addressed(audience, self.state.user_id, self.state.session_id):
            return
        try:
            self.queue.put_nowait((envelope, audience))
        except asyncio.QueueFull:
            self.overflowed = True  # a client that cannot keep up is disconnected


class EventHub:
    """Subscribes to the bus and hands each event to this process's sockets."""

    def __init__(self, redis: Redis, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._redis = redis
        self.sessionmaker = sessionmaker
        self._sockets: set[EventSocket] = set()
        # What job processes announce: hints, turned into events from the
        # database (framehall.events.hints, Security CONT-06).
        self.hints = hints.HintResolver(sessionmaker, self.deliver)
        database = hints.database_of(redis)
        self._hint_queues = {
            hints.channel(queue, database): queue for queue in sorted(hints.KINDS_BY_QUEUE)
        }
        self.subscribed = asyncio.Event()
        # Sockets that have not authenticated yet, in total and per client
        # (THREAT_MODEL WS-03, Security B6-1).
        self.pending = 0
        self.pending_by_client: Counter[str] = Counter()

    def start_pending(self, client: str) -> None:
        self.pending += 1
        self.pending_by_client[client] += 1

    def end_pending(self, client: str) -> None:
        self.pending -= 1
        self.pending_by_client[client] -= 1
        if self.pending_by_client[client] <= 0:
            del self.pending_by_client[client]

    def add(self, socket: EventSocket) -> None:
        self._sockets.add(socket)

    def remove(self, socket: EventSocket) -> None:
        self._sockets.discard(socket)

    def sockets_of_user(self, user_id: uuid.UUID) -> int:
        return sum(1 for socket in self._sockets if socket.state.user_id == user_id)

    @property
    def socket_count(self) -> int:
        return len(self._sockets)

    def dispatch(self, raw: str | bytes) -> None:
        try:
            envelope, audience = parse_wire(raw)
        except (ValueError, KeyError, TypeError):
            log.warning("event_malformed")
            return
        for socket in list(self._sockets):
            socket.offer(envelope, audience)

    def deliver(self, event: Event) -> None:
        """An event Core made in this process, for this process's sockets."""
        envelope = event.envelope()
        for socket in list(self._sockets):
            socket.offer(envelope, event.audience)

    def _received(self, message: dict[str, Any]) -> None:
        name = message.get("channel")
        if isinstance(name, bytes):
            name = name.decode("utf-8", "replace")
        queue = self._hint_queues.get(name) if isinstance(name, str) else None
        if queue is None:
            self.dispatch(message["data"])
        else:
            self.hints.receive(queue, message["data"])

    async def run(self) -> None:
        """Listen until cancelled; reconnects after Redis failures."""
        failures = 0
        while True:
            pubsub = self._redis.pubsub()
            try:
                # Exact channel names, never patterns (Security WR-3).
                await pubsub.subscribe(channel_for(self._redis), *self._hint_queues)
                self.subscribed.set()
                if failures:
                    log.info("event_bus_reconnected")
                failures = 0
                while True:
                    message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                    if message is not None and message.get("type") == "message":
                        self._received(message)
            except (RedisError, OSError) as exc:
                self.subscribed.clear()
                if failures == 0:
                    log.warning("event_bus_unavailable", error=type(exc).__name__)
                delay = _RECONNECT_DELAYS[min(failures, len(_RECONNECT_DELAYS) - 1)]
                failures += 1
                await asyncio.sleep(delay)
            finally:
                with contextlib.suppress(RedisError, OSError):
                    await pubsub.aclose()
