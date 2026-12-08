"""Hints: job processes announce changes without the event bus, and Core makes
the events from the database (framehall.events.hints, Security CONT-06)."""

from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace
from typing import Any, cast

import pytest
from redis.asyncio import Redis
from redis.exceptions import NoPermissionError
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall.config import Settings
from framehall.db.session import create_sessionmaker
from framehall.events import hints
from framehall.events.bus import Audience, Event, channel_for
from framehall.events.hints import HintPublisher, HintResolver, parse_hint
from framehall.events.hub import EventHub, EventSocket, SocketState
from framehall.events.types import ITEMS_CHANGED, JOBS_CHANGED, LIBRARY_UPDATED
from framehall.jobs.service import JOBS_PERMISSION
from framehall.library.models import Library, ScanState
from framehall.logging import configure_logging
from framehall.profiles.restrictions import UNRESTRICTED
from framehall.users.models import UserRole
from tests.playback.conftest import Movies

ID = str(uuid.uuid4())


def _hint(**fields: Any) -> str:
    return json.dumps(fields, default=str)


@pytest.mark.parametrize(
    "raw",
    [
        _hint(kind="jobs", ids=[ID], extra=1),
        _hint(kind="jobs", ids=["not-a-uuid"]),
        _hint(kind="jobs", ids=[]),
        _hint(kind="jobs", ids=[str(uuid.uuid4()) for _ in range(201)]),
        _hint(kind="jobs"),
        _hint(kind="events", ids=[ID]),
        _hint(kind="items", library_id=ID, change="updated", ids=[ID], rating=22),
        _hint(kind="items", library_id=ID, change="updated", ids=[ID], rating=-1),
        _hint(kind="items", library_id=ID, change="moved", ids=[ID], rating=None),
        _hint(kind="items", library_id=ID, change="added", ids=[ID]),
        _hint(kind="library", ids=[ID], library_id=ID),
        '{"kind": "jobs", "ids": ["' + ID + '"]',
        "[" * 5000,
        b"\xff\xfe",
        _hint(kind="jobs", ids=[ID], padding="x" * hints.MAX_HINT_BYTES),
        # Well formed, but longer than the limit: refused before it is read.
        _hint(kind="jobs", ids=[ID]).ljust(hints.MAX_HINT_BYTES + 1),
    ],
)
def test_a_hint_is_kinds_and_ids_and_nothing_else(raw: str | bytes) -> None:
    """Security WR-3: strict shape, at most 200 ids, at most 16 KiB."""
    assert parse_hint(raw) is None


@pytest.mark.parametrize(
    "raw",
    [
        " " * (hints.MAX_HINT_BYTES + 1),
        b" " * (hints.MAX_HINT_BYTES + 1),
        # Fewer characters than the limit, more bytes.
        "\u00e9" * (hints.MAX_HINT_BYTES // 2 + 1),
    ],
)
def test_a_long_hint_is_refused_before_it_is_read(
    monkeypatch: pytest.MonkeyPatch, raw: str | bytes
) -> None:
    class Unread:
        def validate_json(self, raw: object) -> None:
            raise AssertionError("read")

    monkeypatch.setattr(hints, "_HINT", Unread())
    assert parse_hint(raw) is None


def test_well_formed_hints_are_read() -> None:
    parsed = parse_hint(_hint(kind="jobs", ids=[ID, ID]))
    assert parsed is not None
    assert parsed.ids == [uuid.UUID(ID), uuid.UUID(ID)]
    items = parse_hint(_hint(kind="items", library_id=ID, change="updated", ids=[ID], rating=None))
    assert isinstance(items, hints.ItemsHint)
    assert items.rating is None
    assert parse_hint(_hint(kind="jobs", ids=[ID]).ljust(hints.MAX_HINT_BYTES)) is not None


def _resolver(db_engine: AsyncEngine) -> tuple[HintResolver, list[Event]]:
    delivered: list[Event] = []
    return HintResolver(create_sessionmaker(db_engine), delivered.append), delivered


async def _resolve(db_engine: AsyncEngine, queue: str, *raw: str) -> list[Event]:
    resolver, delivered = _resolver(db_engine)
    try:
        for message in raw:
            assert resolver.receive(queue, message)
        await resolver.flush()
    finally:
        await resolver.close()
    return delivered


def _shown(events: list[Event]) -> list[tuple[str, dict[str, Any], Audience]]:
    return [(event.type, event.envelope()["data"], event.audience) for event in events]


async def test_each_queue_sends_only_its_kinds(db_engine: AsyncEngine) -> None:
    resolver, _ = _resolver(db_engine)
    items = _hint(kind="items", library_id=ID, change="added", ids=[ID], rating=None)
    try:
        assert not resolver.receive("transcode", items)  # FFmpeg writes no ratings
        assert not resolver.receive("copies", _hint(kind="library", ids=[ID]))
        assert not resolver.receive("default", _hint(kind="downloads", ids=[ID]))
        assert not resolver.receive("sources", _hint(kind="jobs", ids=[ID]))  # DR-5
        assert not resolver.receive("media", "not json")
        assert resolver.receive("media", items)
        assert resolver.receive("metadata", items)
        assert resolver.receive("transcode", _hint(kind="playback_sessions", ids=[ID]))
    finally:
        await resolver.close()


async def test_pending_ids_are_capped_and_repeats_cost_nothing(
    db_engine: AsyncEngine, settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging(settings.model_copy(update={"log_level": "INFO"}))
    resolver, _ = _resolver(db_engine)
    same = [ID] * hints.MAX_HINT_IDS
    try:
        for _ in range(20):
            assert resolver.receive("media", _hint(kind="jobs", ids=same))
        for _ in range(hints.MAX_PENDING_IDS // hints.MAX_HINT_IDS - 1):
            fresh = [str(uuid.uuid4()) for _ in range(hints.MAX_HINT_IDS)]
            assert resolver.receive("media", _hint(kind="jobs", ids=fresh))
        last = [str(uuid.uuid4()) for _ in range(hints.MAX_HINT_IDS - 1)]
        assert resolver.receive("media", _hint(kind="jobs", ids=last))  # 2000 now
        for _ in range(3):
            assert not resolver.receive("media", _hint(kind="jobs", ids=[str(uuid.uuid4())]))
        # Other kinds have room of their own.
        assert resolver.receive("media", _hint(kind="library", ids=[ID]))
    finally:
        await resolver.close()
    assert capsys.readouterr().err.count("hints_dropped") == 1  # rate-limited


async def _job(db_engine: AsyncEngine, queue: str, job_type: str) -> uuid.UUID:
    job_id = uuid.uuid4()
    async with db_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO jobs (id, type, queue, state, priority, payload, max_attempts,"
                " progress) VALUES (:id, :type, :queue, 'queued', 0, '{}', 1,"
                " CAST(:progress AS jsonb))"
            ),
            {
                "id": job_id,
                "type": job_type,
                "queue": queue,
                "progress": '{"current": 3, "total": 4, "message": "secret"}',
            },
        )
    return job_id


async def test_job_hints_announce_only_jobs_of_their_queue(db_engine: AsyncEngine) -> None:
    media = await _job(db_engine, "media", "library.scan")
    transcode = await _job(db_engine, "transcode", "media.stream")
    events = await _resolve(
        db_engine, "media", _hint(kind="jobs", ids=[media, transcode, uuid.uuid4()])
    )
    assert _shown(events) == [
        (
            JOBS_CHANGED,
            {
                "jobs": [
                    {
                        "id": str(media),
                        "type": "library.scan",
                        "queue": "media",
                        "state": "queued",
                        "progress": {"current": 3, "total": 4},
                        "cancel_requested": False,
                        "pause_requested": False,
                    }
                ]
            },
            Audience.with_permission(JOBS_PERMISSION),
        )
    ]


async def test_jobs_queued_elsewhere_are_announced_by_the_queue_that_queued_them(
    db_engine: AsyncEngine,
) -> None:
    """A scan's metadata job comes on the media channel, the cycle's download
    jobs on the default channel; no other queue may announce them (WR-4)."""
    metadata = await _job(db_engine, "metadata", "library.metadata")
    download = await _job(db_engine, "sources", "sources.download")
    lookup = await _job(db_engine, "sources", "sources.lookup")
    stream = await _job(db_engine, "transcode", "media.stream")
    everything = [metadata, download, lookup, stream]

    async def announced(queue: str) -> set[uuid.UUID]:
        events = await _resolve(db_engine, queue, _hint(kind="jobs", ids=everything))
        return {uuid.UUID(job["id"]) for event in events for job in event.data["jobs"]}

    assert await announced("media") == {metadata}
    assert await announced("default") == {download}
    assert await announced("metadata") == {metadata}
    assert await announced("transcode") == {stream}
    assert await announced("copies") == set()


async def test_a_job_named_on_two_channels_is_announced_once(db_engine: AsyncEngine) -> None:
    metadata = await _job(db_engine, "metadata", "library.metadata")
    resolver, delivered = _resolver(db_engine)
    try:
        assert resolver.receive("media", _hint(kind="jobs", ids=[metadata]))
        assert resolver.receive("metadata", _hint(kind="jobs", ids=[metadata]))
        await resolver.flush()
    finally:
        await resolver.close()
    assert [[job["id"] for job in event.data["jobs"]] for event in delivered] == [[str(metadata)]]


async def test_library_hints_take_the_change_from_the_scan_state(
    db_engine: AsyncEngine, movies: Movies
) -> None:
    raw = _hint(kind="library", ids=[movies.library_id, uuid.uuid4()])
    events = await _resolve(db_engine, "media", raw)
    assert _shown(events) == [
        (
            LIBRARY_UPDATED,
            {"library_id": str(movies.library_id), "change": "scan_finished"},
            Audience(signed_in=True),
        )
    ]
    async with create_sessionmaker(db_engine)() as db:
        await db.execute(
            update(Library)
            .where(Library.id == movies.library_id)
            .values(scan_state=ScanState.RUNNING)
        )
        await db.commit()
    [started] = await _resolve(db_engine, "media", raw)
    assert started.data["change"] == "scan_started"


async def test_item_hints_take_ratings_and_libraries_from_the_rows(
    db_engine: AsyncEngine, movies: Movies
) -> None:
    library = str(movies.library_id)
    ghost = uuid.uuid4()
    added = await _resolve(
        db_engine,
        "media",
        # The sender's rating does not matter for added items.
        _hint(
            kind="items",
            library_id=library,
            change="added",
            ids=[movies.alien, movies.hook, ghost],
            rating=0,
        ),
        # Another library's id: nothing.
        _hint(kind="items", library_id=uuid.uuid4(), change="added", ids=[movies.alien], rating=0),
    )
    assert _shown(added) == [
        (
            ITEMS_CHANGED,
            {"library_id": library, "item_ids": [str(movies.alien)], "change": "added"},
            Audience.for_content(16),
        ),
        (
            ITEMS_CHANGED,
            {"library_id": library, "item_ids": [str(movies.hook)], "change": "added"},
            Audience.for_content(None),
        ),
    ]


async def test_an_earlier_rating_from_a_hint_sends_ids_only(
    db_engine: AsyncEngine, movies: Movies
) -> None:
    """Security WR-2: profiles that saw the item under its earlier rating hear
    that it changed, with ids and the change, nothing else of the row."""
    library = str(movies.library_id)
    events = await _resolve(
        db_engine,
        "metadata",
        _hint(kind="items", library_id=library, change="updated", ids=[movies.alien], rating=6),
        _hint(kind="items", library_id=library, change="updated", ids=[movies.alien], rating=16),
    )
    shown = {(event.audience.age_rating, json.dumps(event.envelope()["data"])) for event in events}
    data = json.dumps({"library_id": library, "item_ids": [str(movies.alien)], "change": "updated"})
    assert shown == {(6, data), (16, data)}
    assert all(event.audience.content and event.audience.signed_in for event in events)


async def test_removed_items_must_be_gone(db_engine: AsyncEngine, movies: Movies) -> None:
    library = str(movies.library_id)
    gone = uuid.uuid4()
    events = await _resolve(
        db_engine,
        "media",
        _hint(kind="items", library_id=library, change="removed", ids=[movies.alien], rating=0),
        _hint(kind="items", library_id=library, change="removed", ids=[gone], rating=12),
    )
    assert _shown(events) == [
        (
            ITEMS_CHANGED,
            {"library_id": library, "item_ids": [str(gone)], "change": "removed"},
            Audience.for_content(12),
        )
    ]


def test_job_events_become_hints_on_their_own_queues() -> None:
    media, transcode = str(uuid.uuid4()), str(uuid.uuid4())
    event = Event(
        JOBS_CHANGED,
        {"jobs": [{"id": media, "queue": "media"}, {"id": transcode, "queue": "transcode"}]},
        Audience.with_permission(JOBS_PERMISSION),
    )
    # The worker itself announces each job on its queue's channel ...
    assert hints.hints_for(event, None) == [
        ("media", {"kind": "jobs", "ids": [media]}),
        ("transcode", {"kind": "jobs", "ids": [transcode]}),
    ]
    # ... a job every job on its own: the only channel its Valkey user may use.
    assert hints.hints_for(event, "media") == [
        ("media", {"kind": "jobs", "ids": [media, transcode]}),
    ]
    items = Event(
        ITEMS_CHANGED,
        {"library_id": ID, "item_ids": [ID], "change": "updated"},
        Audience.for_content(12),
    )
    assert hints.hints_for(items, "metadata") == [
        (
            "metadata",
            {"kind": "items", "library_id": ID, "change": "updated", "ids": [ID], "rating": 12},
        )
    ]
    # Outside a job (no queue) only job announcements leave.
    assert hints.hints_for(items, None) == []
    assert hints.hints_for(Event("settings.updated", {}, Audience(signed_in=True)), "media") == []


class _Recorder:
    """Enough of a Redis client for :class:`HintPublisher`."""

    def __init__(self) -> None:
        self.connection_pool = SimpleNamespace(connection_kwargs={"db": 3})
        self.published: list[tuple[str, dict[str, Any]]] = []

    async def publish(self, name: str, message: str) -> int:
        self.published.append((name, json.loads(message)))
        return 1


async def test_a_worker_sends_only_what_core_takes_from_its_queue() -> None:
    redis = _Recorder()
    publisher = HintPublisher(cast("Redis", redis))
    sources_job = Event(
        JOBS_CHANGED,
        {"jobs": [{"id": ID, "queue": "sources"}]},
        Audience.with_permission(JOBS_PERMISSION),
    )
    library = Event(LIBRARY_UPDATED, {"library_id": ID}, Audience(signed_in=True))
    publisher.submit([sources_job])  # the downloader's own jobs
    publisher.for_queue("sources").submit([sources_job, library])
    publisher.for_queue("metadata").submit([library])  # not a metadata kind
    publisher.for_queue("media").submit([library, sources_job])
    await publisher.drain()
    assert redis.published == [
        ("framehall:hints:media:3", {"kind": "library", "ids": [ID]}),
        ("framehall:hints:media:3", {"kind": "jobs", "ids": [ID]}),
    ]


async def test_a_worker_s_valkey_user_reaches_core_only_through_its_hint_channels(
    db_engine: AsyncEngine, redis_url: str, settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    """With the media worker's Valkey rights (docs/DEPLOYMENT.md): no event bus,
    no other queue's channel; Core turns its hints into events for sockets."""
    configure_logging(settings.model_copy(update={"log_level": "INFO"}))
    admin = Redis.from_url(redis_url)
    user, password = f"framehall-test-worker-{uuid.uuid4().hex[:8]}", uuid.uuid4().hex
    await admin.acl_setuser(
        user,
        enabled=True,
        reset=True,
        passwords=[f"+{password}"],
        channels=["framehall:jobs:wake", "framehall:hints:media:*"],  # redis-py adds the &
        # SELECT: tests use another database than 0, production does not.
        commands=[
            "-@all",
            "+subscribe",
            "+unsubscribe",
            "+publish",
            "+ping",
            "+client|setinfo",
            "+select",
        ],
    )
    worker = Redis.from_url(redis_url, username=user, password=password)
    hub = EventHub(admin, create_sessionmaker(db_engine))
    socket = EventSocket(
        SocketState(
            user_id=uuid.uuid4(),
            session_id=uuid.uuid4(),
            role=UserRole.ADMIN,
            profile_id=uuid.uuid4(),
            child_profile_active=False,
            restriction=UNRESTRICTED,
        )
    )
    hub.add(socket)
    running = asyncio.create_task(hub.run())
    publisher = HintPublisher(worker)
    try:
        await asyncio.wait_for(hub.subscribed.wait(), 5)
        with pytest.raises(NoPermissionError):
            await worker.publish(channel_for(worker), "{}")
        job = await _job(db_engine, "media", "library.keyframes")
        other = await _job(db_engine, "transcode", "media.stream")
        publisher.submit(
            [
                Event(
                    JOBS_CHANGED,
                    {"jobs": [{"id": str(job), "queue": "media"}]},
                    Audience.with_permission(JOBS_PERMISSION),
                ),
                # Not this user's queue: Valkey refuses, the worker logs it once.
                Event(
                    JOBS_CHANGED,
                    {"jobs": [{"id": str(other), "queue": "transcode"}]},
                    Audience.with_permission(JOBS_PERMISSION),
                ),
            ]
        )
        await publisher.drain()
        envelope, audience = await asyncio.wait_for(socket.queue.get(), 5)
        assert envelope["type"] == JOBS_CHANGED
        assert [job_["id"] for job_ in envelope["data"]["jobs"]] == [str(job)]
        assert audience == Audience.with_permission(JOBS_PERMISSION)
        await asyncio.sleep(hints.COLLECT_SECONDS * 2)
        assert socket.queue.empty()
    finally:
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
        await hub.hints.close()
        await worker.aclose()
        await admin.acl_deluser(user)
        await admin.aclose()
    assert capsys.readouterr().err.count("hint_publishing_not_permitted") == 1
