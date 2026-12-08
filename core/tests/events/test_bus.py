"""The event bus without a server: audiences, envelopes, publishing after commit."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime

import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from framehall.config import Settings
from framehall.db.session import create_sessionmaker
from framehall.events import Audience, Event, publish_after_commit
from framehall.events.bus import PUBLISHER, EventPublisher, channel_for, parse_wire
from framehall.events.hub import EventHub, EventSocket, SocketState
from framehall.events.tickets import redeem_ticket
from framehall.logging import configure_logging
from framehall.profiles.restrictions import STRICTEST, UNRESTRICTED, ContentRestriction
from framehall.users.models import UserRole

USER, SESSION = uuid.uuid4(), uuid.uuid4()


class RecordingPublisher(EventPublisher):
    def __init__(self) -> None:
        self.submitted: list[list[Event]] = []

    def submit(self, events: Iterable[Event]) -> None:
        self.submitted.append(list(events))


def test_audiences_survive_the_wire() -> None:
    audience = Audience(
        users=frozenset({uuid.uuid4()}),
        sessions=frozenset({uuid.uuid4(), uuid.uuid4()}),
        signed_in=True,
        permission="users.read",
        profiles=frozenset({uuid.uuid4()}),
        content=True,
        age_rating=12,
    )
    event = Event("library.item.added", {"id": uuid.uuid4()}, audience)
    envelope, parsed = parse_wire(event.to_wire())
    assert parsed == audience
    assert envelope == event.envelope()


def test_envelopes_are_plain_json() -> None:
    item = uuid.uuid4()
    when = datetime(2026, 12, 8, 9, 30, tzinfo=UTC)
    event = Event("job.progress", {"job_id": item, "at": when, "done": 0.5}, Audience())
    envelope = event.envelope()
    assert envelope["data"] == {"job_id": str(item), "at": "2026-12-08T09:30:00Z", "done": 0.5}
    assert envelope["ts"].endswith("Z")
    assert uuid.UUID(envelope["id"]).version == 7
    assert json.loads(json.dumps(envelope)) == envelope


@pytest.mark.parametrize("kind", ["revoked", "Session.revoked", "session.", "session revoked"])
def test_event_types_are_dotted_lowercase_words(kind: str) -> None:
    with pytest.raises(ValueError, match="invalid event type"):
        Event(kind, {}, Audience())


def test_the_channel_names_the_redis_database() -> None:
    assert channel_for(Redis.from_url("redis://127.0.0.1:6379/3")) == "framehall:events:3"
    assert channel_for(Redis.from_url("redis://127.0.0.1:6379")) == "framehall:events:0"


async def test_events_go_out_only_after_commit(db_engine: AsyncEngine) -> None:
    publisher = RecordingPublisher()
    sessionmaker = create_sessionmaker(db_engine, info={PUBLISHER: publisher})
    first = Event("test.first", {}, Audience())
    second = Event("test.second", {}, Audience())
    async with sessionmaker() as db:
        await db.execute(text("SELECT 1"))
        publish_after_commit(db, first)
        publish_after_commit(db, second)
        assert publisher.submitted == []
        await db.commit()
    assert publisher.submitted == [[first, second]]


async def test_a_rollback_discards_events(db_engine: AsyncEngine) -> None:
    publisher = RecordingPublisher()
    sessionmaker = create_sessionmaker(db_engine, info={PUBLISHER: publisher})
    async with sessionmaker() as db:
        await db.execute(text("SELECT 1"))
        publish_after_commit(db, Event("test.gone", {}, Audience()))
        await db.rollback()
        await db.commit()
    async with sessionmaker() as db:  # closing without commit is a rollback too
        await db.execute(text("SELECT 1"))
        publish_after_commit(db, Event("test.gone", {}, Audience()))
    assert publisher.submitted == []


async def test_sessions_without_a_publisher_drop_events(db_engine: AsyncEngine) -> None:
    async with create_sessionmaker(db_engine)() as db:
        await db.execute(text("SELECT 1"))
        publish_after_commit(db, Event("test.nowhere", {}, Audience()))
        await db.commit()
        assert "framehall.events.pending" not in db.info


async def test_publishing_survives_a_redis_outage(
    settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging(settings.model_copy(update={"log_level": "INFO"}))
    redis = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.5)
    publisher = EventPublisher(redis)
    try:
        for _ in range(3):
            publisher.submit([Event("test.lost", {}, Audience())])
            await publisher.drain()
    finally:
        await redis.aclose()
    assert capsys.readouterr().err.count("event_publish_failed") == 1  # once per outage


async def test_a_process_that_may_not_publish_stops_trying_quietly(
    settings: Settings, redis_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """The downloader's Valkey user may not publish events (Security DR-5)."""
    configure_logging(settings.model_copy(update={"log_level": "INFO"}))
    admin = Redis.from_url(redis_url)
    user, password = "framehall-test-no-events", uuid.uuid4().hex
    await admin.acl_setuser(
        user,
        enabled=True,
        reset=True,
        passwords=[f"+{password}"],
        keys=["~*"],
        channels=["&*"],
        commands=["+@all", "-publish"],
    )
    limited = Redis.from_url(redis_url, username=user, password=password)
    publisher = EventPublisher(limited)
    try:
        for _ in range(3):
            publisher.submit([Event("test.refused", {}, Audience())])
            await publisher.drain()
        assert not publisher._tasks  # nothing more is attempted
    finally:
        await limited.aclose()
        await admin.acl_deluser(user)
        await admin.aclose()
    err = capsys.readouterr().err
    assert err.count("event_publishing_not_permitted") == 1
    assert "event_publish_failed" not in err


async def test_drain_returns_once_every_publish_is_done() -> None:
    """A finished task whose done callback has not run yet must not keep drain busy."""
    publisher = EventPublisher(Redis.from_url("redis://127.0.0.1:1/0"))

    async def nothing() -> None:
        return None

    finished = asyncio.ensure_future(nothing())
    await finished
    publisher._tasks.add(finished)  # as if its discard callback were still queued
    await asyncio.wait_for(publisher.drain(), 1)


def _state(
    role: UserRole = UserRole.USER,
    *,
    child_profile_active: bool = False,
    restriction: ContentRestriction | None = UNRESTRICTED,
    profile_id: uuid.UUID | None = None,
) -> SocketState:
    return SocketState(
        user_id=USER,
        session_id=SESSION,
        role=role,
        profile_id=profile_id,
        child_profile_active=child_profile_active,
        restriction=restriction,
    )


def test_sockets_see_only_what_addresses_them() -> None:
    state = _state()
    assert state.visible(Audience.for_users(USER))
    assert state.visible(Audience.for_sessions(SESSION))
    assert state.visible(Audience(signed_in=True))
    assert not state.visible(Audience.for_users(uuid.uuid4()))
    assert not state.visible(Audience.for_sessions(uuid.uuid4()))
    assert not state.visible(Audience())


def test_permission_audiences_follow_role_and_profile() -> None:
    audience = Audience.with_permission("users.read")
    assert _state(UserRole.ADMIN).visible(audience)
    assert _state(UserRole.SUPERADMIN).visible(audience)
    assert not _state(UserRole.USER).visible(audience)
    assert not _state(UserRole.CHILD).visible(audience)
    assert not _state(UserRole.ADMIN, child_profile_active=True).visible(audience)
    # An unknown permission reaches nobody, administrators included.
    assert not _state(UserRole.SUPERADMIN).visible(Audience.with_permission("no.such"))
    # Permission filters apply to addressed accounts too.
    targeted = Audience(users=frozenset({USER}), permission="users.read")
    assert not _state(UserRole.USER).visible(targeted)


def test_content_audiences_follow_the_restriction() -> None:
    teen = ContentRestriction(max_age_rating=12, hide_unrated=True)
    assert _state(restriction=UNRESTRICTED).visible(Audience.for_content(18))
    assert _state(restriction=UNRESTRICTED).visible(Audience.for_content(None))
    assert _state(restriction=teen).visible(Audience.for_content(12))
    assert not _state(restriction=teen).visible(Audience.for_content(16))
    assert not _state(restriction=teen).visible(Audience.for_content(None))
    assert _state(restriction=STRICTEST).visible(Audience.for_content(0))
    assert not _state(restriction=STRICTEST).visible(Audience.for_content(6))
    # No profile selected on an account that needs one: no content at all.
    assert not _state(restriction=None).visible(Audience.for_content(0))
    assert not _state(restriction=None).visible(Audience.for_content(None))


def test_profile_audiences_reach_only_that_active_profile() -> None:
    profile, other = uuid.uuid4(), uuid.uuid4()
    teen = ContentRestriction(max_age_rating=12, hide_unrated=True)
    audience = Audience.for_profile(USER, profile, 12)
    assert _state(profile_id=profile).visible(audience)
    assert _state(profile_id=profile, restriction=teen).visible(audience)
    assert not _state(profile_id=other).visible(audience)
    assert not _state(profile_id=None).visible(audience)
    # Still only the account's sockets, and still only content the profile may see.
    assert not _state(profile_id=profile).visible(
        Audience(users=frozenset({uuid.uuid4()}), profiles=frozenset({profile}))
    )
    assert not _state(profile_id=profile, restriction=teen).visible(
        Audience.for_profile(USER, profile, 16)
    )
    assert not _state(profile_id=profile, restriction=teen).visible(
        Audience.for_profile(USER, profile, None)
    )


def test_full_sockets_are_marked_and_malformed_events_skipped() -> None:
    hub = EventHub(Redis.from_url("redis://127.0.0.1:1/0"), async_sessionmaker())
    socket = EventSocket(_state())
    hub.add(socket)
    event = Event("test.one", {}, Audience.for_users(USER))
    hub.dispatch(b"not json")
    hub.dispatch(json.dumps({"event": {}}))
    for _ in range(socket.queue.maxsize):
        hub.dispatch(event.to_wire())
    assert socket.queue.full()
    assert not socket.overflowed
    hub.dispatch(event.to_wire())
    assert socket.overflowed
    other = EventSocket(_state())
    hub.add(other)
    hub.dispatch(Event("test.two", {}, Audience.for_users(uuid.uuid4())).to_wire())
    assert other.queue.empty()  # not addressed: never queued


class NoRedis:
    async def getdel(self, key: str) -> bytes:
        raise AssertionError("looked up a ticket that cannot be valid")


@pytest.mark.parametrize("ticket", ["", "fha_access-token", "x" * 40, "fhw_" + "x" * 200])
async def test_malformed_tickets_are_refused_without_a_lookup(ticket: str) -> None:
    assert await redeem_ticket(NoRedis(), ticket) is None  # type: ignore[arg-type]
