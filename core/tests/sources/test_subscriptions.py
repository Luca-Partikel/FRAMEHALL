"""Subscriptions: the monitoring cycle end to end on a fake YouTube playlist,
restarts, the import modes, unavailable items and the security notes
SUB-1 to SUB-6 (docs/sources/SUBSCRIPTIONS.md)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Select, func, select, text, update
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import create_async_engine

from framehall.config import Settings
from framehall.db.roles import DOWNLOADER_ROLE, SUBSCRIPTIONS_ROLE
from framehall.jobs.models import WAITING_STATES, Job, JobState
from framehall.jobs.types import JOB_TYPES, JobContext
from framehall.jobs.worker import Worker, WorkerConfig
from framehall.server.models import AuditEvent
from framehall.sources import jobs as jobs_module
from framehall.sources.capabilities import RightsBasis
from framehall.sources.downloads.model import DownloadState
from framehall.sources.downloads.service import dispatch, request_dispatch
from framehall.sources.models import ItemKind, RemoteItem
from framehall.sources.settings import SourcesSettings
from framehall.sources.subscriptions import service
from framehall.sources.subscriptions.jobtypes import (
    CYCLE,
    MONITOR,
    CyclePayload,
    MonitorAction,
    MonitorPayload,
    ResolveResult,
)
from framehall.sources.subscriptions.model import (
    UNAVAILABLE_FOR,
    ImportMode,
    ItemOrder,
    ItemState,
    SkipReason,
    SubscriptionKind,
)
from framehall.sources.tables import SourceDownload, SourceSubscription, SourceSubscriptionItem
from framehall.sources.tasktypes import ItemResult, SourceSearchTerms
from framehall.users.models import User, UserRole
from tests.accounts import UserFactory
from tests.accounts import clean_state as clean_state
from tests.accounts import create_user as create_user
from tests.job_roles import as_role
from tests.sources.api_support import Sessions
from tests.sources.api_support import import_library as import_library
from tests.sources.api_support import media_dir as media_dir
from tests.sources.api_support import sessions as sessions
from tests.sources.api_support import settings as settings
from tests.sources.api_support import sources_config as sources_config
from tests.sources.subscription_support import (
    PLAYLIST_URL,
    Channel,
    Cycle,
    Monitors,
    make_registry,
    video_id,
)
from tests.sources.subscription_support import channel as channel
from tests.sources.subscription_support import cycle as cycle
from tests.sources.subscription_support import monitors as monitors

TEMPLATE = "{index:02} {title}"


@pytest.fixture
async def owner(create_user: UserFactory) -> User:
    return await create_user("adam", role=UserRole.ADMIN)


async def subscribe(
    cycle: Cycle, owner: User, mode: ImportMode = ImportMode.ALL, **values: Any
) -> uuid.UUID:
    settings = service.SubscriptionSettings(
        name="Lectures",
        mode=mode,
        filename_template=TEMPLATE,
        rights_basis=RightsBasis.RIGHTS_HOLDER,
        **values,
    )
    registry = await make_registry(cycle.sessions, cycle.resolver, cycle.channel)
    async with cycle.sessions() as db:
        row = await service.create_subscription(
            db,
            registry,
            cycle.settings,
            cycle.config,
            service.NewSubscription(
                provider_id="youtube",
                kind=SubscriptionKind.PLAYLIST,
                url=PLAYLIST_URL,
                settings=settings,
            ),
            user=await db.get_one(User, owner.id),
        )
        await db.commit()
        return row.id


async def downloads(sessions: Sessions) -> list[SourceDownload]:
    async with sessions() as db:
        return list(
            await db.scalars(
                select(SourceDownload).order_by(SourceDownload.created_at, SourceDownload.id)
            )
        )


def states(items: dict[str, SourceSubscriptionItem]) -> dict[str, ItemState]:
    return {external_id: item.state for external_id, item in sorted(items.items())}


# The cycle


async def test_a_playlist_is_checked_and_its_items_downloaded_in_order(
    cycle: Cycle, owner: User, sessions: Sessions
) -> None:
    subscription_id = await subscribe(cycle, owner)
    async with sessions() as db:
        waiting = await db.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.type == CYCLE.name, Job.state.in_(WAITING_STATES))
        )
    assert waiting == 1  # creating a subscription starts the cycle
    await cycle.settle()
    items = await cycle.items(subscription_id)
    assert set(states(items).values()) == {ItemState.QUEUED}
    created = await downloads(sessions)
    assert [row.external_id for row in created] == [video_id(1), video_id(2), video_id(3)]
    assert [row.target_stem for row in created] == [
        f"01 Lecture {video_id(1)}",
        f"02 Lecture {video_id(2)}",
        f"03 Lecture {video_id(3)}",
    ]
    subscription = await cycle.subscription(subscription_id)
    assert (subscription.checks, subscription.title, subscription.last_error) == (
        1,
        "Lectures",
        None,
    )
    for row in created:  # SUB-2: the subscription's rights record, owner and id
        assert row.subscription_id == subscription_id
        assert row.created_by_user_id == owner.id
        assert row.rights_basis is RightsBasis.RIGHTS_HOLDER
        assert row.rights_recorded_by_name == "adam"
        assert row.rights_recorded_at == subscription.rights_recorded_at
        assert items[row.external_id].download_id == row.id
    async with sessions() as db:
        audited = await db.scalar(
            select(func.count())
            .select_from(AuditEvent)
            .where(AuditEvent.action == "source.download.created")
        )
    assert audited == 3


async def test_new_downloads_go_to_the_downloader_while_another_is_stuck(
    cycle: Cycle, owner: User, sessions: Sessions, channel: Channel
) -> None:
    """Security WR-5: recovering lost attempts, expiring overdue ones and
    cancelling their jobs is the downloader's work. The cycle never dispatches:
    it creates its downloads all the same and queues a tick that runs now."""
    subscription_id = await subscribe(cycle, owner)
    await cycle.settle()
    first = await downloads(sessions)
    assert {row.state for row in first} == {DownloadState.QUEUED}
    async with sessions() as db:
        assert await db.scalar(_due_ticks()) == 1
        await dispatch(db, cycle.config)  # the downloader's tick
        await db.commit()
    lost, overdue, _ = await downloads(sessions)
    assert lost.job_id is not None
    assert overdue.job_id is not None
    async with sessions() as db:
        await db.execute(  # the lost attempt's job ended without a result
            update(Job)
            .where(Job.id == lost.job_id)
            .values(state=JobState.FAILED, finished_at=func.now())
        )
        await db.execute(  # the overdue attempt is still running
            update(Job)
            .where(Job.id == overdue.job_id)
            .values(
                state=JobState.RUNNING,
                lease_owner="test-worker",
                lease_expires_at=func.now() + timedelta(minutes=1),
                attempts=1,
            )
        )
        await db.execute(
            update(SourceDownload)
            .where(SourceDownload.id == overdue.id)
            .values(
                started_at=SourceDownload.started_at - timedelta(hours=7),
                deadline_at=SourceDownload.deadline_at - timedelta(hours=7),
            )
        )
        await db.execute(text("DELETE FROM jobs WHERE type = 'sources.tick'"))
        await db.commit()

    channel.add(4, 5)
    await cycle.check_due(subscription_id)
    await cycle.settle()
    after = {row.id: row for row in await downloads(sessions)}
    assert [after[row.id].state for row in (lost, overdue)] == [DownloadState.RUNNING] * 2
    new = [row for row in after.values() if row.id not in {row.id for row in first}]
    assert [(row.external_id, row.state) for row in new] == [
        (video_id(4), DownloadState.QUEUED),
        (video_id(5), DownloadState.QUEUED),
    ]
    async with sessions() as db:
        assert await db.scalar(_due_ticks()) == 1

    downloader = as_role(sessions, DOWNLOADER_ROLE)
    async with downloader() as db:
        await dispatch(db, cycle.config)
        await db.commit()
    after = {row.id: row for row in await downloads(sessions)}
    assert after[lost.id].failure_code == "download_interrupted"
    assert after[overdue.id].state == DownloadState.FAILED
    # The new downloads wait for a free slot (two per provider), and a tick
    # stays scheduled for them.
    assert {after[row.id].state for row in new} == {DownloadState.QUEUED}
    async with sessions() as db:
        assert await db.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.type == "sources.tick", Job.state.in_(WAITING_STATES))
        )


async def test_the_cycle_asks_for_one_tick_at_a_time(sessions: Sessions) -> None:
    async with sessions() as db:
        await db.execute(text("DELETE FROM jobs WHERE type = 'sources.tick'"))
        await db.commit()
    cycle = as_role(sessions, SUBSCRIPTIONS_ROLE)
    for _ in range(2):
        async with cycle() as db:
            await request_dispatch(db)
            await db.commit()
    async with sessions() as db:
        assert await db.scalar(_due_ticks()) == 1
        await db.execute(  # the downloader's tick for later does not count
            update(Job)
            .where(Job.type == "sources.tick")
            .values(run_after=func.now() + timedelta(minutes=5))
        )
        await db.commit()
    async with cycle() as db:
        await request_dispatch(db)
        await db.commit()
    async with sessions() as db:
        assert await db.scalar(_due_ticks()) == 1
        assert (
            await db.scalar(select(func.count()).select_from(Job).where(Job.type == "sources.tick"))
            == 2
        )


def _due_ticks() -> Select[int]:
    return (
        select(func.count())
        .select_from(Job)
        .where(
            Job.type == "sources.tick", Job.state == JobState.QUEUED, Job.run_after <= func.now()
        )
    )


async def test_the_monitoring_cycle_survives_a_restart(
    cycle: Cycle,
    owner: User,
    sessions: Sessions,
    channel: Channel,
    monitors: Monitors,
    settings: Settings,
) -> None:
    subscription_id = await subscribe(cycle, owner, ImportMode.FUTURE)
    await cycle.settle()
    assert set(states(await cycle.items(subscription_id)).values()) == {ItemState.SEEN}
    assert await downloads(sessions) == []

    # A new upload; the downloader stops in the middle of the check.
    channel.add(4)
    await cycle.check_due(subscription_id)
    await cycle.once()
    [job] = await monitors.waiting()
    async with sessions() as db:
        await db.execute(
            update(Job)
            .where(Job.id == job.id)
            .values(
                state=JobState.RUNNING,
                attempts=1,
                lease_owner="downloader-1",
                lease_expires_at=func.now() - timedelta(seconds=1),
                started_at=func.now(),
            )
        )
        await db.commit()
    # After the restart the job framework fails the lost job (one attempt) ...
    worker = Worker(sessions, WorkerConfig(queues={"sources": 1}), settings=settings)
    assert await worker.recover_expired() == 1
    # ... and the cycle records the failure and tries again sooner.
    await cycle.once()
    subscription = await cycle.subscription(subscription_id)
    assert (subscription.failures, subscription.last_error) == (1, "lease_expired")
    assert subscription.job_id is None
    async with sessions() as db:
        delay = await db.scalar(select(SourceSubscription.next_check_at - func.now()))
    assert delay is not None
    assert timedelta(minutes=14) < delay <= timedelta(minutes=15)
    assert video_id(4) not in await cycle.items(subscription_id)

    await cycle.check_due(subscription_id)
    await cycle.settle()
    items = await cycle.items(subscription_id)
    assert items[video_id(4)].state is ItemState.QUEUED
    assert {items[video_id(n)].state for n in (1, 2, 3)} == {ItemState.SEEN}
    assert [row.external_id for row in await downloads(sessions)] == [video_id(4)]

    # Later checks find nothing new and download nothing twice.
    await cycle.check_due(subscription_id)
    await cycle.settle()
    subscription = await cycle.subscription(subscription_id)
    assert (subscription.checks, subscription.failures) == (3, 0)
    assert len(await downloads(sessions)) == 1


async def test_a_resolve_lost_in_a_restart_is_asked_again(
    cycle: Cycle, owner: User, sessions: Sessions, monitors: Monitors, settings: Settings
) -> None:
    subscription_id = await subscribe(cycle, owner)
    await cycle.once()  # the listing
    await monitors.run()
    await cycle.once()  # applies it and asks for the details
    [job] = await monitors.waiting()
    async with sessions() as db:
        await db.execute(text("DELETE FROM jobs WHERE id = :id"), {"id": job.id})
        await db.commit()
    await cycle.once()  # notices the loss and asks again at once: nothing failed
    subscription = await cycle.subscription(subscription_id)
    assert subscription.last_error == "check_lost"
    assert subscription.job_action is MonitorAction.RESOLVE
    await cycle.settle()
    assert {item.state for item in (await cycle.items(subscription_id)).values()} == {
        ItemState.QUEUED
    }
    assert len(await downloads(sessions)) == 3
    assert (await cycle.subscription(subscription_id)).last_error is None


async def test_the_cycle_schedules_its_successor_before_it_works(
    cycle: Cycle,
    owner: User,
    sessions: Sessions,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await subscribe(cycle, owner)
    async with sessions() as db:
        await db.execute(
            update(Job)
            .where(Job.type == CYCLE.name)
            .values(
                state=JobState.RUNNING,
                lease_owner="worker",
                lease_expires_at=func.now(),
                started_at=func.now(),
            )
        )
        await db.commit()

    async def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError("database gone")

    monkeypatch.setattr(service, "run_cycle", broken)
    context = JobContext(
        job_id=uuid.uuid4(),
        job_type=CYCLE.name,
        attempt=1,
        max_attempts=CYCLE.max_attempts,
        sessions=sessions,
        _report=lambda progress: _nothing(),
        _settings=lambda: settings,
    )
    with pytest.raises(RuntimeError):
        await jobs_module.run_subscriptions(CyclePayload(), context)
    async with sessions() as db:
        successor = await db.scalar(
            select(Job).where(Job.type == CYCLE.name, Job.state.in_(WAITING_STATES))
        )
        now = await db.scalar(select(func.now()))
        assert successor is not None
        assert now is not None
        assert successor.run_after > now


async def _nothing() -> None:
    return None


# Import modes, picks and order


async def test_import_modes_and_picks(cycle: Cycle, owner: User, sessions: Sessions) -> None:
    newer = await subscribe(cycle, owner, ImportMode.NEW, since=date(2026, 11, 2))
    picked = await subscribe(cycle, owner, ImportMode.SELECTED)
    await cycle.settle()
    assert states(await cycle.items(newer)) == {
        video_id(1): ItemState.SEEN,  # published on day 1
        video_id(2): ItemState.QUEUED,
        video_id(3): ItemState.QUEUED,
    }
    assert set(states(await cycle.items(picked)).values()) == {ItemState.SEEN}
    item = (await cycle.items(picked))[video_id(1)]
    async with sessions() as db:
        row = await db.get_one(SourceSubscription, picked)
        await service.pick_item(db, row, item.id, download=True)
        await db.commit()
    await cycle.settle()
    items = await cycle.items(picked)
    assert items[video_id(1)].state is ItemState.QUEUED
    assert items[video_id(1)].picked is True
    assert items[video_id(2)].state is ItemState.SEEN


async def test_a_skipped_item_is_not_downloaded_even_while_it_is_looked_up(
    cycle: Cycle, owner: User, sessions: Sessions, monitors: Monitors
) -> None:
    subscription_id = await subscribe(cycle, owner)
    await cycle.once()
    await monitors.run()
    await cycle.once()  # the resolve of all three is under way
    item = (await cycle.items(subscription_id))[video_id(2)]
    assert item.resolve_job_id is not None
    async with sessions() as db:
        row = await db.get_one(SourceSubscription, subscription_id)
        await service.pick_item(db, row, item.id, download=False)
        await db.commit()
    await cycle.settle()
    items = await cycle.items(subscription_id)
    assert (items[video_id(2)].state, items[video_id(2)].skip_reason) == (
        ItemState.SKIPPED,
        "skipped_by_admin",
    )
    assert items[video_id(1)].state is ItemState.QUEUED
    assert (await cycle.subscription(subscription_id)).last_error is None


async def test_a_new_mode_applies_to_the_items_already_seen(
    cycle: Cycle, owner: User, sessions: Sessions
) -> None:
    subscription_id = await subscribe(cycle, owner, ImportMode.FUTURE)
    await cycle.settle()
    async with sessions() as db:
        row = await db.get_one(SourceSubscription, subscription_id)
        user = await db.get_one(User, owner.id)
        changed = service.SubscriptionSettings(
            **{**_settings_dict(service.settings_of(row)), "mode": ImportMode.ALL}
        )
        await service.update_subscription(
            db, cycle.settings, cycle.config, row, changed, user=user, record_rights=False
        )
        await db.commit()
    await cycle.settle()
    assert set(states(await cycle.items(subscription_id)).values()) == {ItemState.QUEUED}


def _settings_dict(settings: service.SubscriptionSettings) -> dict[str, Any]:
    return {name: getattr(settings, name) for name in service.SubscriptionSettings.__slots__}


async def test_newest_first_creates_the_newest_download_first(
    cycle: Cycle, owner: User, sessions: Sessions
) -> None:
    await subscribe(cycle, owner, order=ItemOrder.NEWEST_FIRST)
    await cycle.settle()
    assert [row.external_id for row in await downloads(sessions)] == [
        video_id(3),
        video_id(2),
        video_id(1),
    ]


# Unavailable items


async def test_unavailable_items_are_asked_for_again_and_given_up_after_a_while(
    cycle: Cycle, owner: User, sessions: Sessions, channel: Channel
) -> None:
    channel.availability[video_id(1)] = "private"
    channel.removed.add(video_id(2))
    subscription_id = await subscribe(cycle, owner)
    await cycle.settle()
    items = await cycle.items(subscription_id)
    assert (items[video_id(1)].state, items[video_id(1)].detail) == (
        ItemState.UNAVAILABLE,
        "unavailable",
    )
    assert (items[video_id(2)].state, items[video_id(2)].detail) == (
        ItemState.UNAVAILABLE,
        "item_unavailable",
    )
    assert items[video_id(3)].state is ItemState.QUEUED
    retry_at = items[video_id(1)].retry_at
    assert retry_at is not None
    assert retry_at >= (await cycle.subscription(subscription_id)).next_check_at

    # Video 1 is public again; video 2 stays removed past the limit.
    channel.availability.pop(video_id(1))
    async with sessions() as db:
        await db.execute(
            update(SourceSubscriptionItem)
            .where(SourceSubscriptionItem.subscription_id == subscription_id)
            .values(retry_at=func.now())
        )
        await db.execute(
            update(SourceSubscriptionItem)
            .where(SourceSubscriptionItem.external_id == video_id(2))
            .values(unavailable_since=func.now() - UNAVAILABLE_FOR - timedelta(minutes=1))
        )
        await db.commit()
    await cycle.settle()
    items = await cycle.items(subscription_id)
    assert items[video_id(1)].state is ItemState.QUEUED
    assert (items[video_id(2)].state, items[video_id(2)].skip_reason) == (
        ItemState.SKIPPED,
        "gone",
    )


async def test_items_the_rules_refuse_are_skipped_with_the_reason(
    cycle: Cycle, owner: User, sessions: Sessions
) -> None:
    subscription_id = await subscribe(cycle, owner)
    async with sessions() as db:  # the basis withdrawn after the subscription was made
        await db.execute(
            update(SourceSubscription)
            .where(SourceSubscription.id == subscription_id)
            .values(rights_basis=None, rights_recorded_at=None, rights_recorded_by_name=None)
        )
        await db.commit()
    await cycle.settle()
    items = await cycle.items(subscription_id)
    assert {(item.state, item.skip_reason, item.detail) for item in items.values()} == {
        (ItemState.SKIPPED, "not_permitted", "rights_basis_required")
    }
    assert await downloads(sessions) == []


# SUB-1: the owner


@pytest.mark.parametrize("change", ["disabled", "demoted"])
async def test_a_subscription_stops_when_its_owner_may_no_longer_run_it(
    cycle: Cycle, owner: User, sessions: Sessions, change: str
) -> None:
    subscription_id = await subscribe(cycle, owner)
    await cycle.settle()
    created = await downloads(sessions)
    assert len(created) == 3
    async with sessions() as db:
        values: dict[str, Any] = (
            {"disabled_at": func.now()} if change == "disabled" else {"role": UserRole.USER}
        )
        await db.execute(update(User).where(User.id == owner.id).values(**values))
        await db.commit()
    await cycle.check_due(subscription_id)
    await cycle.once()
    subscription = await cycle.subscription(subscription_id)
    assert (subscription.enabled, subscription.paused_reason) == (False, "owner_lost")
    assert subscription.job_id is None  # no check started
    async with sessions() as db:
        event = await db.scalar(
            select(AuditEvent).where(AuditEvent.action == "source.subscription.paused")
        )
        assert event is not None
        assert event.target_id == subscription_id
        assert event.details["reason"] == "owner_lost"
    # Downloads it created stay, as every download (security review question).
    assert [row.id for row in await downloads(sessions)] == [row.id for row in created]
    assert {row.state for row in await downloads(sessions)} <= {
        DownloadState.QUEUED,
        DownloadState.RUNNING,
    }


async def test_downloads_stay_when_the_subscription_goes(
    cycle: Cycle, owner: User, sessions: Sessions
) -> None:
    subscription_id = await subscribe(cycle, owner)
    await cycle.settle()
    async with sessions() as db:
        row = await db.get_one(SourceSubscription, subscription_id)
        await service.delete_subscription(db, row)
        await db.commit()
    remaining = await downloads(sessions)
    assert len(remaining) == 3
    assert {row.subscription_id for row in remaining} == {None}
    assert {row.rights_recorded_by_name for row in remaining} == {"adam"}
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(SourceSubscriptionItem)) == 0


async def test_a_deleted_owner_takes_the_subscription_along(
    cycle: Cycle, owner: User, sessions: Sessions
) -> None:
    """Its downloads stay, with the record of who decided (DJ-6).

    The owner also recorded the rights basis, so deleting the user sets two
    columns of each download to NULL while the subscription goes: the
    subscription reference is checked at commit, not in between.
    """
    subscription_id = await subscribe(cycle, owner)
    await cycle.settle()
    before = await downloads(sessions)
    assert before
    assert {row.subscription_id for row in before} == {subscription_id}
    assert {row.rights_recorded_by_user_id for row in before} == {owner.id}
    async with sessions() as db:
        await db.execute(text("DELETE FROM users WHERE id = :id"), {"id": owner.id})
        await db.commit()
        assert await db.get(SourceSubscription, subscription_id) is None
    after = await downloads(sessions)
    assert {row.id for row in after} == {row.id for row in before}
    assert {row.created_by_user_id for row in after} == {None}
    assert {row.rights_recorded_by_user_id for row in after} == {None}
    assert {row.rights_recorded_by_name for row in after} == {owner.username}
    assert {row.rights_basis for row in after} == {RightsBasis.RIGHTS_HOLDER}
    assert {row.subscription_id for row in after} == {None}


@pytest.mark.parametrize("confirmed", [False, True])
async def test_a_saved_search_resolves_by_id_and_keeps_the_private_copy_rule(
    cycle: Cycle, owner: User, sessions: Sessions, monitors: Monitors, confirmed: bool
) -> None:
    """MediathekView: no URL goes to the downloader, and a broadcaster's
    item needs the administrator's private-copy confirmation."""
    registry = await make_registry(sessions, cycle.resolver, cycle.channel)
    await registry.configure("mediathekview", {"server_country": "DE"})
    await registry.enable("mediathekview")
    if confirmed:
        await registry.confirm_private_copy("mediathekview", by="adam", at=datetime.now(UTC))
    async with sessions() as db:
        row = await service.create_subscription(
            db,
            registry,
            cycle.settings,
            cycle.config,
            service.NewSubscription(
                provider_id="mediathekview",
                kind=SubscriptionKind.SEARCH,
                search=SourceSearchTerms(series="Tatort"),
                settings=service.SubscriptionSettings(
                    name="Tatort", mode=ImportMode.ALL, filename_template=TEMPLATE
                ),
            ),
            user=await db.get_one(User, owner.id),
        )
        await db.commit()
        subscription_id = row.id
    await cycle.once()
    [job] = await monitors.waiting()
    assert (job.payload["kind"], job.payload["url"]) == ("search", None)
    assert job.payload["search"]["series"] == "Tatort"
    film = "0123456789abcdef0123456789abcdef"
    link = "https://www.ardmediathek.de/video/tatort/folge1"
    await monitors.write_raw(
        job.id, json.dumps({"title": "", "entries": [{"external_id": film, "url": link}]})
    )
    await cycle.once()
    [job] = await monitors.waiting()
    assert job.payload["items"] == [{"external_id": film, "url": None}]
    found = RemoteItem(
        provider_id="mediathekview",
        external_id=film,
        kind=ItemKind.VIDEO,
        title="Borowski und das Haus am Meer",
        url=link,
        channel="ARD",
        series="Tatort",
        private_copy_eligible=True,
    )
    await monitors.write_raw(job.id, ResolveResult(items=[ItemResult.of(found)]).model_dump_json())
    await cycle.once()
    item = (await cycle.items(subscription_id))[film]
    if not confirmed:
        assert (item.state, item.skip_reason, item.detail) == (
            ItemState.SKIPPED,
            SkipReason.NOT_PERMITTED,
            "private_copy_not_confirmed",
        )
        assert await downloads(sessions) == []
        return
    assert item.state is ItemState.QUEUED
    [download] = await downloads(sessions)
    assert (download.provider_id, download.external_id) == ("mediathekview", film)
    assert (download.subscription_id, download.rights_basis) == (subscription_id, None)


# SUB-3: results are untrusted


def listing(*entries: dict[str, Any], **extra: Any) -> str:
    return json.dumps({"title": "Lectures", "entries": list(entries), **extra})


def entry(identifier: str, **values: Any) -> dict[str, Any]:
    return {
        "external_id": identifier,
        "url": f"https://www.youtube.com/watch?v={identifier}",
        "title": f"Lecture {identifier}",
        **values,
    }


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        (listing(entry("not a video id")), "result_invalid"),
        (listing(entry("short")), "result_invalid"),
        (listing(entry(video_id(1), url="https://videos.example.com/a.mp4")), "result_invalid"),
        (
            listing(entry(video_id(1), url="https://www.youtube.com/playlist?list=PLx1234567")),
            "result_invalid",
        ),
        (  # the link of another video
            listing(entry(video_id(1), url=f"https://www.youtube.com/watch?v={video_id(2)}")),
            "result_invalid",
        ),
        (listing(entry(video_id(1), extra=1)), "result_invalid"),
        (listing(entry(video_id(1), published_at="2026-12-01T00:00:00")), "result_invalid"),
        (listing(entry(video_id(1)), unknown=True), "result_invalid"),
        (listing(entry(video_id(1)), entry(video_id(2), title="x" * 201)), "result_invalid"),
        (listing(entry(video_id(1)), entry(video_id(2), position="2")), "result_invalid"),
        (  # SC-5: more entries than max_entries (3 here)
            listing(*[entry(video_id(n)) for n in range(1, 5)]),
            "result_invalid",
        ),
        (
            listing(*[entry(video_id(1), title="x" * 200)] * 9000),
            "result_too_large",
        ),
    ],
)
async def test_a_listing_that_breaks_any_rule_is_refused_whole(
    cycle: Cycle, owner: User, monitors: Monitors, raw: str, code: str
) -> None:
    subscription_id = await subscribe(cycle, owner, max_entries=3)
    await cycle.once()
    [job] = await monitors.waiting()
    await monitors.write_raw(job.id, raw)
    await cycle.once()
    subscription = await cycle.subscription(subscription_id)
    assert (subscription.last_error, subscription.checks, subscription.failures) == (code, 0, 1)
    assert await cycle.items(subscription_id) == {}


async def test_texts_from_a_listing_are_cleaned_before_they_are_stored(
    cycle: Cycle, owner: User, monitors: Monitors
) -> None:
    subscription_id = await subscribe(cycle, owner, ImportMode.SELECTED)
    await cycle.once()
    [job] = await monitors.waiting()
    raw = listing(entry(video_id(1), title="Evil\u202egnp.exe\nnext\x07 line"))
    await monitors.write_raw(job.id, raw.replace('"Lectures"', '"Lec\\u202etures\\u0007"'))
    await cycle.once()
    item = (await cycle.items(subscription_id))[video_id(1)]
    assert item.title == "Evilgnp.exe next line"
    assert (await cycle.subscription(subscription_id)).title == "Lectures"


async def test_a_resolve_may_answer_only_for_the_items_core_asked_for(
    cycle: Cycle, owner: User, monitors: Monitors, sessions: Sessions
) -> None:
    subscription_id = await subscribe(cycle, owner, ImportMode.SELECTED)
    await cycle.settle()
    items = await cycle.items(subscription_id)
    async with sessions() as db:
        row = await db.get_one(SourceSubscription, subscription_id)
        await service.pick_item(db, row, items[video_id(1)].id, download=True)
        await db.commit()
    await cycle.once()
    [job] = await monitors.waiting()
    assert [item["external_id"] for item in job.payload["items"]] == [video_id(1)]
    registry = await make_registry(sessions, cycle.resolver, cycle.channel)
    honest = await jobs_module.monitor(
        MonitorPayload.model_validate(
            {**job.payload, "items": [{"external_id": video_id(2), "url": items[video_id(2)].url}]}
        ),
        registry,
    )
    await monitors.write_raw(job.id, honest.model_dump_json())  # an item Core did not ask for
    await cycle.once()
    subscription = await cycle.subscription(subscription_id)
    assert subscription.last_error == "result_invalid"
    after = await cycle.items(subscription_id)
    assert after[video_id(1)].state is ItemState.WANTED
    assert after[video_id(1)].resolve_job_id is None
    assert after[video_id(1)].retry_at is not None  # not asked again at once
    assert after[video_id(2)].state is ItemState.SEEN
    assert await downloads(sessions) == []


# SUB-4: the cycle runs only in the worker


def test_the_cycle_is_handled_only_on_its_own_queue() -> None:
    assert CYCLE.queue == "default"
    assert CYCLE.name not in JOB_TYPES.handled("sources")
    assert MONITOR.name in JOB_TYPES.handled("sources")


async def test_a_cycle_job_on_the_sources_queue_is_never_run(
    sessions: Sessions, settings: Settings, owner: User
) -> None:
    async with sessions() as db:
        await db.execute(
            text(
                "INSERT INTO jobs (id, type, queue, state, priority, payload, max_attempts)"
                " VALUES (:id, :type, 'sources', 'queued', 0, '{}', 1)"
            ),
            {"id": uuid.uuid4(), "type": CYCLE.name},
        )
        await db.commit()
    worker = Worker(
        sessions, WorkerConfig(queues={"sources": 1}, retention=None), settings=settings
    )
    await worker.run(burst=True)
    async with sessions() as db:
        state = await db.scalar(select(Job.state).where(Job.type == CYCLE.name))
    assert state is JobState.QUEUED


async def test_a_forged_cycle_job_on_the_sources_queue_does_not_stop_the_cycle(
    cycle: Cycle, owner: User, sessions: Sessions
) -> None:
    """Security note PJ-1: the downloader's role may write job rows on its queue."""
    async with sessions() as db:
        await db.execute(
            text(
                "INSERT INTO jobs (id, type, queue, state, priority, payload, max_attempts)"
                " VALUES (:id, :type, 'sources', 'queued', 0, '{}', 1)"
            ),
            {"id": uuid.uuid4(), "type": CYCLE.name},
        )
        await db.commit()
    await subscribe(cycle, owner)
    async with sessions() as db:
        queues = await db.scalars(
            select(Job.queue).where(Job.type == CYCLE.name, Job.state.in_(WAITING_STATES))
        )
        assert sorted(queues) == ["default", "sources"]


@pytest.mark.parametrize("table", ["source_subscriptions", "source_subscription_items"])
@pytest.mark.parametrize(
    "statement",
    [
        "SELECT 1 FROM {table} LIMIT 1",
        "UPDATE {table} SET id = id WHERE false",
        "DELETE FROM {table} WHERE false",
    ],
)
async def test_the_downloader_role_cannot_touch_subscriptions(
    downloader_url: str, table: str, statement: str
) -> None:
    engine = create_async_engine(downloader_url)
    try:
        async with engine.connect() as connection:
            with pytest.raises(ProgrammingError, match="permission denied"):
                await connection.execute(text(statement.format(table=table)))
    finally:
        await engine.dispose()


_INSERT_JOB = (
    "INSERT INTO jobs (id, type, queue, state, priority, payload, max_attempts)"
    " VALUES (:id, :type, :queue, 'queued', 0, '{}', 1)"
)


async def test_the_downloader_role_may_queue_monitor_jobs_but_never_the_cycle(
    downloader_url: str,
) -> None:
    """SUB-4 with Security PJ-1: the role's job policies list the types of
    its queue, and the cycle is not one of them."""
    engine = create_async_engine(downloader_url)
    try:
        async with engine.connect() as connection:
            await connection.execute(
                text(_INSERT_JOB), {"id": uuid.uuid4(), "type": MONITOR.name, "queue": "sources"}
            )
            await connection.rollback()
        for queue in ("sources", "default"):
            async with engine.connect() as connection:
                with pytest.raises(ProgrammingError, match="row-level security"):
                    await connection.execute(
                        text(_INSERT_JOB), {"id": uuid.uuid4(), "type": CYCLE.name, "queue": queue}
                    )
    finally:
        await engine.dispose()


# SUB-5 and SUB-6


async def test_a_destination_that_cannot_be_used_is_an_error_until_the_next_check(
    cycle: Cycle,
    owner: User,
    sessions: Sessions,
    import_library: uuid.UUID,
    sources_config: SourcesSettings,
    monitors: Monitors,
) -> None:
    subscription_id = await subscribe(cycle, owner, destination=sources_config.import_roots[0])
    await cycle.once()
    await monitors.run()
    await cycle.once()  # the listing is in; the details are asked for
    async with sessions() as db:
        await db.execute(text("DELETE FROM libraries WHERE id = :id"), {"id": import_library})
        # SC-2: one item was unavailable at an earlier check and is due again.
        await db.execute(
            update(SourceSubscriptionItem)
            .where(SourceSubscriptionItem.external_id == video_id(1))
            .values(
                state=ItemState.UNAVAILABLE,
                detail="unavailable",
                unavailable_since=func.now() - timedelta(days=1),
                retry_at=func.now() - timedelta(hours=1),
            )
        )
        await db.commit()
    await monitors.run()
    await cycle.once()
    subscription = await cycle.subscription(subscription_id)
    assert subscription.last_error == "destination_no_library"
    items = await cycle.items(subscription_id)
    assert {item.state for item in items.values()} == {ItemState.WANTED, ItemState.UNAVAILABLE}
    assert {item.retry_at for item in items.values()} == {subscription.next_check_at}
    calls = len(cycle.channel.calls)
    for _ in range(3):  # no retry every minute
        await cycle.once()
        assert await monitors.waiting() == []
    assert len(cycle.channel.calls) == calls


async def test_a_cycle_creates_only_so_many_downloads(
    cycle: Cycle,
    owner: User,
    sessions: Sessions,
    channel: Channel,
    monitors: Monitors,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(service, "MAX_DOWNLOADS_PER_CYCLE", 25)
    channel.add(*range(4, 31))  # 30 videos
    await subscribe(cycle, owner)
    await cycle.once()  # the listing
    await monitors.run()
    await cycle.once()  # the first batch of details
    await monitors.run()
    report = await cycle.once()
    assert report.created == 20
    assert await monitors.waiting() == []  # 5 left this cycle: less than a batch
    assert (await cycle.once()).started == 1
    await monitors.run()
    assert (await cycle.once()).created == 10
    assert len(await downloads(sessions)) == 30


async def test_no_downloads_are_created_while_too_many_are_unfinished(
    cycle: Cycle,
    owner: User,
    sessions: Sessions,
    channel: Channel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(service, "MAX_OPEN_SUBSCRIPTION_DOWNLOADS", 25)
    channel.add(*range(4, 31))  # 30 videos
    subscription_id = await subscribe(cycle, owner)
    await cycle.settle()
    assert len(await downloads(sessions)) == 20  # one batch; the next would pass the limit
    items = (await cycle.items(subscription_id)).values()
    assert len([item for item in items if item.state is ItemState.WANTED]) == 10

    async def finish(numbers: range) -> None:
        async with sessions() as db:
            await db.execute(
                update(SourceDownload)
                .where(SourceDownload.external_id.in_([video_id(n) for n in numbers]))
                .values(state=DownloadState.SUCCEEDED, finished_at=func.now(), job_id=None)
            )
            await db.commit()

    await finish(range(1, 11))
    await cycle.settle()
    assert len(await downloads(sessions)) == 20  # room for 15: still less than a batch
    await finish(range(11, 16))
    await cycle.settle()
    assert len(await downloads(sessions)) == 30
