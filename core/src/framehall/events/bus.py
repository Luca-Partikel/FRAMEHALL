"""The event bus: events, their audience, and publishing through Redis pub/sub.

Every API process subscribes to the bus channel and passes each event to its own
sockets (``framehall.events.hub``). Redis holds no authority: the audience
travels with the event, and every socket checks it against the session,
role and profile it read from the database (THREAT_MODEL WS-02, DATA-04).
Losing Redis loses events, never access control.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import structlog
from redis.asyncio import Redis
from redis.exceptions import NoPermissionError, RedisError
from sqlalchemy import event as sa_event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from framehall.db.ids import uuid7

log = structlog.get_logger(__name__)

CHANNEL_PREFIX = "framehall:events:"
EVENT_TYPE_PATTERN = r"^[a-z][a-z_]*(\.[a-z][a-z_]*)+$"
_EVENT_TYPE = re.compile(EVENT_TYPE_PATTERN)
_PENDING = "framehall.events.pending"
PUBLISHER = "framehall.events.publisher"


@dataclass(frozen=True, slots=True)
class Audience:
    """Who receives an event.

    A socket is *addressed* when it belongs to one of ``users`` or
    ``sessions``, or when ``signed_in`` is set. It then receives the event
    only if it also passes every filter: ``permission`` (its role has it and
    no child profile is active), ``profiles`` (when set, its active profile is
    one of them) and ``content`` (its active profile may see content rated
    ``age_rating``; ``None`` is unrated).
    """

    users: frozenset[uuid.UUID] = frozenset()
    sessions: frozenset[uuid.UUID] = frozenset()
    signed_in: bool = False
    permission: str | None = None
    profiles: frozenset[uuid.UUID] = frozenset()
    content: bool = False
    age_rating: int | None = None

    @classmethod
    def for_users(cls, *user_ids: uuid.UUID) -> Audience:
        return cls(users=frozenset(user_ids))

    @classmethod
    def for_sessions(cls, *session_ids: uuid.UUID) -> Audience:
        return cls(sessions=frozenset(session_ids))

    @classmethod
    def with_permission(cls, permission: str) -> Audience:
        """Every signed-in socket whose role holds ``permission`` (administrators)."""
        return cls(signed_in=True, permission=permission)

    @classmethod
    def for_profile(
        cls, user_id: uuid.UUID, profile_id: uuid.UUID, age_rating: int | None
    ) -> Audience:
        """The sockets of ``user_id`` whose active profile is ``profile_id``, if that
        profile may still see content with ``age_rating``."""
        return cls(
            users=frozenset({user_id}),
            profiles=frozenset({profile_id}),
            content=True,
            age_rating=age_rating,
        )

    @classmethod
    def for_content(cls, age_rating: int | None) -> Audience:
        """Every signed-in socket whose active profile may see content with ``age_rating``."""
        return cls(signed_in=True, content=True, age_rating=age_rating)

    def to_json(self) -> dict[str, Any]:
        return {
            "users": sorted(str(user) for user in self.users),
            "sessions": sorted(str(session) for session in self.sessions),
            "signed_in": self.signed_in,
            "permission": self.permission,
            "profiles": sorted(str(profile) for profile in self.profiles),
            "content": self.content,
            "age_rating": self.age_rating,
        }

    @classmethod
    def from_json(cls, value: Mapping[str, Any]) -> Audience:
        return cls(
            users=frozenset(uuid.UUID(user) for user in value.get("users", ())),
            sessions=frozenset(uuid.UUID(session) for session in value.get("sessions", ())),
            signed_in=bool(value.get("signed_in", False)),
            permission=value.get("permission"),
            profiles=frozenset(uuid.UUID(profile) for profile in value.get("profiles", ())),
            content=bool(value.get("content", False)),
            age_rating=value.get("age_rating"),
        )


@dataclass(frozen=True, slots=True)
class Event:
    """One server event. ``data`` must be JSON-serialisable (UUIDs and datetimes are fine)."""

    type: str
    data: Mapping[str, Any]
    audience: Audience
    id: uuid.UUID = field(default_factory=uuid7)
    ts: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        if not _EVENT_TYPE.fullmatch(self.type):
            msg = f"invalid event type {self.type!r}: dot-separated lowercase words"
            raise ValueError(msg)

    def envelope(self) -> dict[str, Any]:
        """What clients receive: ``{"type", "id", "ts", "data"}`` (ADR-0007)."""
        return {
            "type": self.type,
            "id": str(self.id),
            "ts": self.ts.astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "data": json.loads(json.dumps(self.data, default=_json_default)),
        }

    def to_wire(self) -> str:
        return json.dumps({"event": self.envelope(), "audience": self.audience.to_json()})


def _json_default(value: object) -> str:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    msg = f"{type(value).__name__} is not JSON serialisable"
    raise TypeError(msg)


def channel_for(redis: Redis) -> str:
    """The bus channel. Pub/sub ignores Redis database numbers, so the number is
    part of the name: servers that keep their data in different databases of
    one Redis never see each other's events."""
    database = redis.connection_pool.connection_kwargs.get("db", 0)
    return f"{CHANNEL_PREFIX}{database}"


def parse_wire(raw: str | bytes) -> tuple[dict[str, Any], Audience]:
    message = json.loads(raw)
    return message["event"], Audience.from_json(message["audience"])


class EventPublisher:
    """Publishes events on the bus channel in the background; one per process."""

    def __init__(self, redis: Redis) -> None:
        self._redis = redis
        self._channel = channel_for(redis)
        self._tasks: set[asyncio.Task[None]] = set()
        self._failing = False
        self._not_permitted = False

    def submit(self, events: Iterable[Event]) -> None:
        batch = list(events)
        if not batch or self._not_permitted:
            return
        task = asyncio.get_running_loop().create_task(self.publish(batch))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def publish(self, events: Iterable[Event]) -> None:
        for event in events:
            try:
                await self._redis.publish(self._channel, event.to_wire())
            except NoPermissionError:
                # A process whose Valkey user may not publish events (the
                # downloader, Security DR-5): its events are hints only.
                if not self._not_permitted:
                    log.info("event_publishing_not_permitted")
                self._not_permitted = True
                return
            except RedisError as exc:
                if not self._failing:  # once per outage
                    log.warning("event_publish_failed", error=type(exc).__name__)
                self._failing = True
                return
            self._failing = False

    async def drain(self) -> None:
        """Wait for events submitted so far (shutdown, tests).

        Waits only for tasks that are not done yet. A finished task stays in
        ``_tasks`` until its done callback runs, and ``gather`` over finished
        tasks completes without yielding to the event loop, so looping until
        the set is empty would spin forever.
        """
        while pending := [task for task in self._tasks if not task.done()]:
            await asyncio.wait(pending)


def publish_after_commit(db: AsyncSession | Session, event: Event) -> None:
    """Send ``event`` once ``db`` commits; a rollback discards it.

    Sessions of API requests carry the process's publisher. Elsewhere (CLI,
    workers without one) the event is dropped: sockets still notice changes
    when they revalidate their session.
    """
    db.info.setdefault(_PENDING, []).append(event)


@sa_event.listens_for(Session, "after_commit")
def _send_pending(session: Session) -> None:
    pending: list[Event] = session.info.pop(_PENDING, [])
    if not pending:
        return
    publisher: EventPublisher | None = session.info.get(PUBLISHER)
    if publisher is None:
        log.debug("events_without_publisher", count=len(pending))
        return
    publisher.submit(pending)


@sa_event.listens_for(Session, "after_rollback")
def _discard_pending(session: Session) -> None:
    session.info.pop(_PENDING, None)
