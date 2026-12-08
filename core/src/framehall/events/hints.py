"""Hints: how job processes announce changes without the event bus (CONT-06).

A message on the event bus names its own audience, and every socket believes
it (``framehall.events.bus``). So only Core publishes there. The processes
that run jobs connect to Valkey as users that may not, and to PostgreSQL as
restricted roles (``framehall.db.roles``). They send *hints* instead: a kind
and ids, nothing else, on a channel of the job's queue,
``framehall:hints:{queue}:{db}``. Valkey lets each process's user publish only
on its own queues' channels (docs/DEPLOYMENT.md).

Each API process's event hub reads the hint channels of the queues below,
checks every hint strictly (:func:`parse_hint`), collects ids for a moment,
then reads the rows itself and builds each event's data and audience from
them (:class:`HintResolver`). A hint can make Core look again at rows of its
queue, nothing more. A job that queues jobs on another queue announces them
on its own queue's channel, and Core accepts there only the types its role
may queue elsewhere (:data:`JOBS_QUEUED_ELSEWHERE`).

Two values cannot be read back and come from the hint: the earlier rating of
an updated item, so that a profile that saw it hears it changed, and the
rating of a removed item. Only the queues whose roles write
ratings themselves may send items, and such an event carries ids only.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Annotated, Any, Final, Literal

import structlog
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from redis.asyncio import Redis
from redis.exceptions import NoPermissionError, RedisError
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from framehall.events.bus import PUBLISHER, Audience, Event
from framehall.events.types import (
    DOWNLOAD_UPDATED,
    ITEMS_CHANGED,
    JOBS_CHANGED,
    LIBRARY_UPDATED,
    PLAYBACK_SESSION_ENDED,
)
from framehall.profiles.models import MAX_AGE_RATING_LIMIT

log = structlog.get_logger(__name__)

CHANNEL_PREFIX: Final = "framehall:hints:"
MAX_HINT_BYTES: Final = 16 * 1024
MAX_HINT_IDS: Final = 200
# Ids waiting per kind until the next look at the database; more are dropped.
MAX_PENDING_IDS: Final = 2000
COLLECT_SECONDS: Final = 0.25
WARN_EVERY_SECONDS: Final = 60.0
EVENT_ID_LIMIT: Final = 100


class HintKind(StrEnum):
    JOBS = "jobs"
    LIBRARY = "library"
    ITEMS = "items"
    DOWNLOADS = "downloads"
    PLAYBACK_SESSIONS = "playback_sessions"


# What each queue's jobs may announce. The sources queue sends nothing: the
# downloader's Valkey user may not publish hints either (Security DR-5).
KINDS_BY_QUEUE: Final[Mapping[str, frozenset[HintKind]]] = {
    "default": frozenset({HintKind.JOBS}),
    "media": frozenset({HintKind.JOBS, HintKind.LIBRARY, HintKind.ITEMS}),
    "metadata": frozenset({HintKind.JOBS, HintKind.ITEMS}),
    "transcode": frozenset({HintKind.JOBS, HintKind.DOWNLOADS, HintKind.PLAYBACK_SESSIONS}),
    "copies": frozenset({HintKind.JOBS, HintKind.DOWNLOADS}),
}

# The job types a queue's jobs queue on other queues: the same list as the
# roles' row rules (migration 5e1d7c0b9a42, docs/DATABASE.md; Security WR-4).
# A job announces them on its own queue's channel, the only one its Valkey
# user may publish on.
JOBS_QUEUED_ELSEWHERE: Final[Mapping[str, Mapping[str, frozenset[str]]]] = {
    "media": {"metadata": frozenset({"library.metadata"})},
    "default": {"sources": frozenset({"sources.download", "sources.monitor", "sources.tick"})},
}

_Ids = Annotated[list[uuid.UUID], Field(min_length=1, max_length=MAX_HINT_IDS)]
_Rating = Annotated[int, Field(ge=0, le=MAX_AGE_RATING_LIMIT)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class IdsHint(_Strict):
    kind: Literal[HintKind.JOBS, HintKind.LIBRARY, HintKind.DOWNLOADS, HintKind.PLAYBACK_SESSIONS]
    ids: _Ids


class ItemsHint(_Strict):
    """Items of one library changed. ``rating`` is the rating the sender's
    event was for: for ``updated`` possibly the one the items had before,
    for ``removed`` the one they had."""

    kind: Literal[HintKind.ITEMS]
    library_id: uuid.UUID
    change: Literal["added", "updated", "removed"]
    ids: _Ids
    rating: _Rating | None


_HINT: Final = TypeAdapter(Annotated[IdsHint | ItemsHint, Field(discriminator="kind")])


def channel(queue: str, database: int) -> str:
    """The hint channel of ``queue``; like the bus, it names the Redis database."""
    return f"{CHANNEL_PREFIX}{queue}:{database}"


def database_of(redis: Redis) -> int:
    return int(redis.connection_pool.connection_kwargs.get("db", 0))


def parse_hint(raw: str | bytes) -> IdsHint | ItemsHint | None:
    """A hint, or ``None`` for anything else: too long, not JSON, unknown or
    missing keys, ids that are not UUIDs, too many ids, ratings out of range.
    The length is checked before the JSON is read (Security WR-3)."""
    if len(raw) > MAX_HINT_BYTES:
        return None
    if isinstance(raw, str) and len(raw.encode("utf-8", "surrogatepass")) > MAX_HINT_BYTES:
        return None
    try:
        return _HINT.validate_json(raw)
    except ValidationError:
        return None


# Worker side ---------------------------------------------------------------


def hints_for(event: Event, queue: str | None) -> list[tuple[str, dict[str, Any]]]:
    """``(queue, hint)`` pairs for an event made in a session of ``queue``'s job
    (``None`` outside a job); none for other events."""
    data = event.data
    if event.type == JOBS_CHANGED:
        # A job announces every job on its own queue's channel, also the jobs
        # it queued elsewhere; the worker itself (claiming, finishing,
        # recovering) each job on the channel of the job's queue.
        by_queue: dict[str, list[str]] = defaultdict(list)
        for summary in data.get("jobs", ()):
            by_queue[queue or str(summary["queue"])].append(str(summary["id"]))
        return [
            (job_queue, {"kind": HintKind.JOBS.value, "ids": ids[first : first + MAX_HINT_IDS]})
            for job_queue, ids in by_queue.items()
            for first in range(0, len(ids), MAX_HINT_IDS)
        ]
    if queue is None:
        return []
    if event.type == LIBRARY_UPDATED:
        return [(queue, {"kind": HintKind.LIBRARY.value, "ids": [str(data["library_id"])]})]
    if event.type == ITEMS_CHANGED:
        ids = [str(item_id) for item_id in data["item_ids"]]
        return [
            (
                queue,
                {
                    "kind": HintKind.ITEMS.value,
                    "library_id": str(data["library_id"]),
                    "change": data["change"],
                    "ids": ids[first : first + MAX_HINT_IDS],
                    "rating": event.audience.age_rating,
                },
            )
            for first in range(0, len(ids), MAX_HINT_IDS)
        ]
    if event.type == DOWNLOAD_UPDATED:
        return [(queue, {"kind": HintKind.DOWNLOADS.value, "ids": [str(data["download_id"])]})]
    if event.type == PLAYBACK_SESSION_ENDED:
        return [
            (queue, {"kind": HintKind.PLAYBACK_SESSIONS.value, "ids": [str(data["session_id"])]})
        ]
    return []


class HintPublisher:
    """A job process's stand-in for ``EventPublisher``: turns the events its jobs
    make into hints on their queues' channels. One per process; sessions of a
    job carry :meth:`for_queue`, which knows the job's queue."""

    def __init__(self, redis: Redis) -> None:
        self._redis = redis
        self._database = database_of(redis)
        self._tasks: set[asyncio.Task[None]] = set()
        self._queues: dict[str, _QueueHints] = {}
        self._failing = False
        self._refused: set[str] = set()

    def for_queue(self, queue: str) -> _QueueHints:
        if queue not in self._queues:
            self._queues[queue] = _QueueHints(self, queue)
        return self._queues[queue]

    def submit(self, events: Iterable[Event]) -> None:
        self._submit(events, None)

    def _submit(self, events: Iterable[Event], queue: str | None) -> None:
        hints: list[tuple[str, str]] = []
        for event in events:
            # Only what Core takes from that queue: the downloader's queue and
            # kinds another queue's jobs change stay unsent.
            found = [
                (job_queue, hint)
                for job_queue, hint in hints_for(event, queue)
                if hint["kind"] in KINDS_BY_QUEUE.get(job_queue, ())
            ]
            if not found:
                log.debug("event_without_hint", type=event.type, queue=queue)
            hints.extend((job_queue, json.dumps(hint)) for job_queue, hint in found)
        if not hints:
            return
        task = asyncio.get_running_loop().create_task(self._publish(hints))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _publish(self, hints: list[tuple[str, str]]) -> None:
        for queue, hint in hints:
            if queue in self._refused:
                continue
            try:
                await self._redis.publish(channel(queue, self._database), hint)
            except NoPermissionError:
                # This process's Valkey user may not announce that queue.
                log.warning("hint_publishing_not_permitted", queue=queue)
                self._refused.add(queue)
                continue
            except RedisError as exc:
                if not self._failing:  # once per outage
                    log.warning("hint_publish_failed", error=type(exc).__name__)
                self._failing = True
                return
            self._failing = False

    async def drain(self) -> None:
        """Wait for hints submitted so far (shutdown, tests)."""
        while pending := [task for task in self._tasks if not task.done()]:
            await asyncio.wait(pending)


@dataclass(eq=False)
class _QueueHints:
    """The publisher as the sessions of one job see it."""

    publisher: HintPublisher
    queue: str

    def submit(self, events: Iterable[Event]) -> None:
        self.publisher._submit(events, self.queue)


def sessions_for_queue(
    sessions: async_sessionmaker[AsyncSession], queue: str
) -> async_sessionmaker[AsyncSession]:
    """``sessions`` whose hints name ``queue``, when they publish hints at all."""
    options: dict[str, Any] = dict(sessions.kw)
    info: dict[str, Any] = dict(options.pop("info", None) or {})
    publisher = info.get(PUBLISHER)
    if not isinstance(publisher, HintPublisher):
        return sessions
    info[PUBLISHER] = publisher.for_queue(queue)
    return async_sessionmaker(class_=sessions.class_, info=info, **options)


# Core side -----------------------------------------------------------------


@dataclass
class _Pending:
    jobs: dict[str, set[uuid.UUID]] = field(default_factory=lambda: defaultdict(set))
    libraries: set[uuid.UUID] = field(default_factory=set)
    downloads: set[uuid.UUID] = field(default_factory=set)
    playback_sessions: set[uuid.UUID] = field(default_factory=set)
    # (library, change) -> item -> ratings named by hints
    items: dict[tuple[uuid.UUID, str], dict[uuid.UUID, set[int | None]]] = field(
        default_factory=lambda: defaultdict(lambda: defaultdict(set))
    )

    def count(self, kind: HintKind) -> int:
        if kind is HintKind.JOBS:
            return sum(len(ids) for ids in self.jobs.values())
        if kind is HintKind.LIBRARY:
            return len(self.libraries)
        if kind is HintKind.DOWNLOADS:
            return len(self.downloads)
        if kind is HintKind.PLAYBACK_SESSIONS:
            return len(self.playback_sessions)
        return sum(len(items) for items in self.items.values())

    def __bool__(self) -> bool:
        return any(self.count(kind) for kind in HintKind)


class HintResolver:
    """Core's side: checks hints, collects their ids and turns them into events
    built from the database. ``deliver`` hands each event to this process's
    sockets."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        deliver: Any,
        *,
        collect_seconds: float = COLLECT_SECONDS,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._deliver = deliver
        self._collect_seconds = collect_seconds
        self._pending = _Pending()
        self._flush: asyncio.Task[None] | None = None
        self._warned: dict[str, float] = {}

    def _warn(self, what: str, **fields: Any) -> None:
        now = time.monotonic()
        if now - self._warned.get(what, -WARN_EVERY_SECONDS) >= WARN_EVERY_SECONDS:
            self._warned[what] = now
            log.warning(what, **fields)

    def receive(self, queue: str, raw: str | bytes) -> bool:
        """Take one message from ``queue``'s channel; False if it was refused."""
        kinds = KINDS_BY_QUEUE.get(queue)
        hint = parse_hint(raw) if kinds is not None else None
        if hint is None or kinds is None:
            self._warn("hint_malformed", queue=queue)
            return False
        if hint.kind not in kinds:
            self._warn("hint_not_allowed", queue=queue, kind=hint.kind.value)
            return False
        room = MAX_PENDING_IDS - self._pending.count(hint.kind)
        ids = hint.ids[: max(room, 0)]
        if len(ids) < len(hint.ids):
            self._warn("hints_dropped", queue=queue, kind=hint.kind.value)
        if not ids:
            return False
        pending = self._pending
        if isinstance(hint, ItemsHint):
            items = pending.items[(hint.library_id, hint.change)]
            for item_id in ids:
                items[item_id].add(hint.rating)
        elif hint.kind is HintKind.JOBS:
            pending.jobs[queue].update(ids)
        elif hint.kind is HintKind.LIBRARY:
            pending.libraries.update(ids)
        elif hint.kind is HintKind.DOWNLOADS:
            pending.downloads.update(ids)
        else:
            pending.playback_sessions.update(ids)
        if self._flush is None or self._flush.done():
            self._flush = asyncio.get_running_loop().create_task(self._flush_later())
        return True

    async def _flush_later(self) -> None:
        await asyncio.sleep(self._collect_seconds)
        await self.flush()

    async def flush(self) -> None:
        """Read what the pending hints name and deliver the events."""
        pending, self._pending = self._pending, _Pending()
        if not pending:
            return
        try:
            async with self._sessionmaker() as db:
                events = [
                    *await _job_events(db, pending.jobs),
                    *await _library_events(db, pending.libraries),
                    *await _item_events(db, pending.items),
                    *await _download_events(db, pending.downloads),
                    *await _ended_session_events(db, pending.playback_sessions),
                ]
        except Exception as exc:
            log.warning("hints_not_resolved", error=type(exc).__name__)
            return
        for event in events:
            self._deliver(event)

    async def close(self) -> None:
        if self._flush is not None:
            self._flush.cancel()
            await asyncio.gather(self._flush, return_exceptions=True)


def _chunks(ids: list[uuid.UUID]) -> Iterable[list[uuid.UUID]]:
    for first in range(0, len(ids), EVENT_ID_LIMIT):
        yield ids[first : first + EVENT_ID_LIMIT]


async def _job_events(db: AsyncSession, jobs: Mapping[str, set[uuid.UUID]]) -> list[Event]:
    from framehall.jobs.models import Job
    from framehall.jobs.service import ANNOUNCE_BATCH, JOBS_PERMISSION, job_summary

    summaries: list[dict[str, Any]] = []
    seen: set[uuid.UUID] = set()
    for queue, ids in sorted(jobs.items()):
        # Jobs of the hint's queue, and of the types it queues elsewhere.
        announced = or_(
            Job.queue == queue,
            *(
                and_(Job.queue == other, Job.type.in_(sorted(types)))
                for other, types in sorted(JOBS_QUEUED_ELSEWHERE.get(queue, {}).items())
            ),
        )
        rows = await db.execute(
            select(Job.id, Job.type, Job.queue, Job.state, Job.progress, Job.interruption)
            .where(Job.id.in_(sorted(ids)), announced)
            .order_by(Job.id)
        )
        for row in rows:
            if row.id not in seen:
                seen.add(row.id)
                summaries.append(job_summary(*row))
    return [
        Event(
            JOBS_CHANGED,
            {"jobs": summaries[first : first + ANNOUNCE_BATCH]},
            Audience.with_permission(JOBS_PERMISSION),
        )
        for first in range(0, len(summaries), ANNOUNCE_BATCH)
    ]


async def _library_events(db: AsyncSession, ids: set[uuid.UUID]) -> list[Event]:
    from framehall.library.models import Library, ScanState

    changes = {
        ScanState.QUEUED: "scan_queued",
        ScanState.RUNNING: "scan_started",
        ScanState.IDLE: "scan_finished",
        ScanState.FAILED: "scan_failed",
    }
    if not ids:
        return []
    rows = await db.execute(
        select(Library.id, Library.scan_state)
        .where(Library.id.in_(sorted(ids)))
        .order_by(Library.id)
    )
    return [
        Event(
            LIBRARY_UPDATED,
            {"library_id": library_id, "change": changes[state]},
            Audience(signed_in=True),
        )
        for library_id, state in rows
    ]


async def _item_events(
    db: AsyncSession,
    items: Mapping[tuple[uuid.UUID, str], Mapping[uuid.UUID, set[int | None]]],
) -> list[Event]:
    from framehall.library.models import MediaItem

    events: list[Event] = []
    for (library_id, change), named in sorted(items.items(), key=lambda pair: str(pair[0])):
        ids = sorted(named)
        by_rating: dict[int | None, list[uuid.UUID]] = defaultdict(list)
        if change == "removed":
            # Only items that are gone, for the ratings they had.
            existing = set(await db.scalars(select(MediaItem.id).where(MediaItem.id.in_(ids))))
            for item_id in ids:
                if item_id not in existing:
                    for rating in named[item_id]:
                        by_rating[rating].append(item_id)
        else:
            rows = await db.execute(
                select(MediaItem.id, MediaItem.age_rating).where(
                    MediaItem.id.in_(ids), MediaItem.library_id == library_id
                )
            )
            for item_id, rating in rows:
                ratings = {rating}
                if change == "updated":
                    # Profiles that saw the item under an earlier rating hear
                    # it changed: the event carries ids only (Security WR-2).
                    ratings |= named[item_id]
                for each in ratings:
                    by_rating[each].append(item_id)
        for rating, found in sorted(by_rating.items(), key=lambda pair: (pair[0] is None, pair[0])):
            events.extend(
                Event(
                    ITEMS_CHANGED,
                    {"library_id": library_id, "item_ids": chunk, "change": change},
                    Audience.for_content(rating),
                )
                for chunk in _chunks(sorted(found))
            )
    return events


async def _download_events(db: AsyncSession, ids: set[uuid.UUID]) -> list[Event]:
    from framehall.library.models import MediaItem
    from framehall.offline.models import OfflineDownload

    if not ids:
        return []
    rows = await db.execute(
        select(
            OfflineDownload.id,
            OfflineDownload.account_id,
            OfflineDownload.profile_id,
            OfflineDownload.state,
            OfflineDownload.progress,
            MediaItem.age_rating,
        )
        .join(MediaItem, MediaItem.id == OfflineDownload.item_id)
        .where(OfflineDownload.id.in_(sorted(ids)))
        .order_by(OfflineDownload.id)
    )
    return [
        Event(
            DOWNLOAD_UPDATED,
            {"download_id": download_id, "state": state.value, "progress": progress},
            Audience.for_profile(account_id, profile_id, rating),
        )
        for download_id, account_id, profile_id, state, progress, rating in rows
    ]


async def _ended_session_events(db: AsyncSession, ids: set[uuid.UUID]) -> list[Event]:
    from framehall.playback.models import PlaybackSession, PlaybackState

    if not ids:
        return []
    rows = await db.execute(
        select(PlaybackSession.id, PlaybackSession.auth_session_id, PlaybackSession.ended_reason)
        .where(
            PlaybackSession.id.in_(sorted(ids)),
            PlaybackSession.state == PlaybackState.ENDED,
            PlaybackSession.ended_reason.is_not(None),
        )
        .order_by(PlaybackSession.id)
    )
    return [
        Event(
            PLAYBACK_SESSION_ENDED,
            {"session_id": session_id, "reason": reason.value},
            Audience.for_sessions(auth_session_id),
        )
        for session_id, auth_session_id, reason in rows
        if reason is not None
    ]
