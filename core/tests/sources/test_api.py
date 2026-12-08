"""Source Manager API (``/api/v1/sources``, WP-S9): providers, lookups, tasks,
destinations and downloads, with the security notes DJ-4 and S9-1 to S9-7."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from framehall.auth.models import AuthSession
from framehall.auth.permissions import ROLE_PERMISSIONS, Permission
from framehall.jobs.models import Job, JobState
from framehall.jobs.types import PermanentJobError
from framehall.jobs.worker import describe_failure, error_details
from framehall.server.models import AuditEvent
from framehall.sources import jobs as jobs_module
from framehall.sources import tasks as tasks_module
from framehall.sources.downloads.jobtypes import DOWNLOAD
from framehall.sources.errors import (
    ItemUnavailableError,
    ProviderNotReadyError,
    UrlRejectedError,
    UrlRejection,
)
from framehall.sources.tables import SourceDownload, SourceTask
from framehall.sources.tasktypes import LOOKUP, REFRESH, LookupPayload, SourceTaskKind
from framehall.users.models import UserRole
from tests.accounts import UserFactory, bearer, login
from tests.accounts import clean_state as clean_state
from tests.accounts import create_user as create_user
from tests.sources.api_support import (
    SOURCES,
    Callers,
    Downloader,
    Sessions,
    enable,
    finished_lookup,
    password_hash,
    url_lookup,
)
from tests.sources.api_support import app as app
from tests.sources.api_support import callers as callers
from tests.sources.api_support import downloader as downloader
from tests.sources.api_support import import_library as import_library
from tests.sources.api_support import media_dir as media_dir
from tests.sources.api_support import sessions as sessions
from tests.sources.api_support import settings as settings
from tests.sources.api_support import sources_config as sources_config
from tests.sources.conftest import FakeResolver
from tests.sources.download_env import FILM_URL, OTHER_URL

YOUTUBE_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def item_json(external_id: str = "dQw4w9WgXcQ", **values: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "external_id": external_id,
        "kind": "video",
        "title": "Ein Film",
        "url": f"https://www.youtube.com/watch?v={external_id}",
        "availability": "available",
        "drm_protected": False,
        "private_copy_eligible": False,
    }
    item.update(values)
    return item


async def audit_actions(sessions: Sessions) -> list[tuple[str, dict[str, Any]]]:
    async with sessions() as db:
        rows = await db.scalars(select(AuditEvent).order_by(AuditEvent.id))
        return [(row.action, row.details) for row in rows if row.action.startswith("source.")]


async def age_password(sessions: Sessions, user_id: uuid.UUID) -> None:
    async with sessions() as db:
        await db.execute(
            update(AuthSession)
            .where(AuthSession.user_id == user_id)
            .values(password_verified_at=datetime.now(UTC) - timedelta(minutes=11))
        )
        await db.commit()


async def age_tasks(sessions: Sessions, by: timedelta) -> None:
    async with sessions() as db:
        await db.execute(update(SourceTask).values(created_at=SourceTask.created_at - by))
        await db.commit()


@pytest.fixture
def grant_users(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give USER accounts the Source Manager permission, as a later role might (B5-3)."""
    monkeypatch.setitem(
        ROLE_PERMISSIONS,
        UserRole.USER,
        ROLE_PERMISSIONS[UserRole.USER] | {Permission.SOURCES_MANAGE},
    )


# Providers


async def test_providers_are_listed_with_their_rules_and_settings_schema(
    client: httpx.AsyncClient, callers: Callers
) -> None:
    response = await client.get(f"{SOURCES}/providers", headers=callers.headers["admin"])
    assert response.status_code == 200, response.text
    providers = {provider["id"]: provider for provider in response.json()}
    assert set(providers) == {"direct-url", "local-directory", "youtube", "mediathekview"}
    youtube = providers["youtube"]
    assert not youtube["enabled"]
    assert youtube["downloads"]["rights_bases"] == ["rights_holder", "written_permission"]
    assert youtube["private_copy"] is None
    mediathekview = providers["mediathekview"]
    assert mediathekview["private_copy"] == {
        "confirmed": False,
        "confirmed_by": None,
        "confirmed_at": None,
        "server_country": None,
    }
    # The confirmation is changed only on its own endpoint.
    assert "private_copy_confirmed_by" not in mediathekview["config"]
    assert "private_copy_confirmed_at" not in mediathekview["config_schema"]["properties"]
    assert "server_country" in mediathekview["config_schema"]["properties"]
    one = await client.get(f"{SOURCES}/providers/youtube", headers=callers.headers["admin"])
    assert one.json() == youtube
    missing = await client.get(f"{SOURCES}/providers/nothing", headers=callers.headers["admin"])
    assert missing.status_code == 404
    assert missing.json()["code"] == "unknown_provider"


async def test_superadmins_configure_enable_and_disable_providers_with_an_audit_record(
    client: httpx.AsyncClient, callers: Callers, sessions: Sessions
) -> None:
    root = callers.headers["superadmin"]
    response = await client.put(
        f"{SOURCES}/providers/mediathekview/config",
        json={"server_country": "de", "refresh_interval_hours": 12},
        headers=root,
    )
    assert response.status_code == 200, response.text
    assert response.json()["config"]["server_country"] == "DE"
    assert response.json()["private_copy"]["server_country"] == "DE"
    response = await client.post(f"{SOURCES}/providers/mediathekview/enable", headers=root)
    assert response.json()["enabled"]
    response = await client.post(f"{SOURCES}/providers/mediathekview/disable", headers=root)
    assert not response.json()["enabled"]
    assert await audit_actions(sessions) == [
        (
            "source.provider.configured",
            {"provider": "mediathekview", "keys": ["refresh_interval_hours", "server_country"]},
        ),
        ("source.provider.enabled", {"provider": "mediathekview"}),
        ("source.provider.disabled", {"provider": "mediathekview"}),
    ]


async def test_settings_are_checked_against_the_provider_schema(
    client: httpx.AsyncClient, callers: Callers
) -> None:
    """DJ-5: unknown settings are refused; the confirmation is not a setting."""
    root = callers.headers["superadmin"]
    for body, field in (
        ({"typo": 1}, "typo"),
        ({"refresh_interval_hours": 0}, "refresh_interval_hours"),
        ({"private_copy_confirmed_by": "root"}, "private_copy_confirmed_by"),
        (
            {"private_copy_confirmed_at": "2026-12-08T10:00:00+00:00"},
            "private_copy_confirmed_at",
        ),
    ):
        response = await client.put(
            f"{SOURCES}/providers/mediathekview/config", json=body, headers=root
        )
        assert response.status_code == 422, response.text
        problem = response.json()
        assert problem["code"] == "invalid_provider_config"
        assert [error["field"] for error in problem["config_errors"]] == [field]


async def test_the_private_copy_confirmation_records_who_and_when(
    client: httpx.AsyncClient, callers: Callers, sessions: Sessions
) -> None:
    root = callers.headers["superadmin"]
    path = f"{SOURCES}/providers/mediathekview"
    confirm = {"private_use": True}
    response = await client.post(f"{path}/private-copy", json=confirm, headers=root)
    assert response.status_code == 422, response.text  # no server_country yet
    assert response.json()["code"] == "invalid_provider_config"
    refused = await client.post(f"{path}/private-copy", json={"private_use": False}, headers=root)
    assert refused.status_code == 422

    await client.put(f"{path}/config", json={"server_country": "DE"}, headers=root)
    before = datetime.now(UTC)
    response = await client.post(f"{path}/private-copy", json=confirm, headers=root)
    assert response.status_code == 200, response.text
    private_copy = response.json()["private_copy"]
    assert private_copy["confirmed"]
    assert private_copy["confirmed_by"] == "root"
    confirmed_at = datetime.fromisoformat(private_copy["confirmed_at"])
    assert before - timedelta(seconds=5) <= confirmed_at <= datetime.now(UTC)

    # Kept while the country stays, dropped when it changes.
    kept = await client.put(
        f"{path}/config", json={"server_country": "de", "page_size": 20}, headers=root
    )
    assert kept.json()["private_copy"]["confirmed"]
    dropped = await client.put(f"{path}/config", json={"server_country": "AT"}, headers=root)
    assert not dropped.json()["private_copy"]["confirmed"]

    await client.post(f"{path}/private-copy", json=confirm, headers=root)
    withdrawn = await client.delete(f"{path}/private-copy", headers=root)
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["private_copy"]["confirmed_by"] is None
    assert withdrawn.json()["config"]["server_country"] == "AT"

    other = await client.post(
        f"{SOURCES}/providers/direct-url/private-copy", json=confirm, headers=root
    )
    assert other.status_code == 409
    assert other.json()["code"] == "private_copy_not_offered"
    actions = [action for action, _ in await audit_actions(sessions)]
    assert actions.count("source.private_copy.confirmed") == 2
    assert actions.count("source.private_copy.withdrawn") == 1
    assert (
        "source.private_copy.confirmed",
        {"provider": "mediathekview", "server_country": "DE"},
    ) in (await audit_actions(sessions))


async def test_provider_changes_need_a_recently_confirmed_password(
    client: httpx.AsyncClient, callers: Callers, sessions: Sessions
) -> None:
    """S9-4: settings, enabling and the confirmation; disabling does not."""
    root = callers.headers["superadmin"]
    path = f"{SOURCES}/providers/mediathekview"
    await client.put(f"{path}/config", json={"server_country": "DE"}, headers=root)
    await age_password(sessions, callers.ids["superadmin"])
    calls: list[tuple[str, str, dict[str, Any] | None]] = [
        ("PUT", f"{path}/config", {"server_country": "DE"}),
        ("POST", f"{path}/enable", None),
        ("POST", f"{path}/private-copy", {"private_use": True}),
        ("DELETE", f"{path}/private-copy", None),
    ]
    for method, url, body in calls:
        response = await client.request(method, url, json=body, headers=root)
        assert response.status_code == 403, (method, url, response.text)
        assert response.json()["code"] == "reauthentication_required"
    assert (await client.post(f"{path}/disable", headers=root)).status_code == 200
    response = await client.post(
        "/api/v1/auth/reauthenticate",
        json={"password": "correct horse battery staple"},
        headers=root,
    )
    assert response.status_code == 204, response.text
    assert (await client.post(f"{path}/enable", headers=root)).status_code == 200


# Lookups and tasks


async def test_a_url_lookup_runs_in_the_downloader_and_finds_the_item(
    client: httpx.AsyncClient,
    callers: Callers,
    sessions: Sessions,
    resolver: FakeResolver,
    downloader: Downloader,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await enable(sessions, resolver, "direct-url")
    admin = callers.headers["admin"]

    async def no_dns(*args: object, **kwargs: object) -> None:
        raise AssertionError("Core resolved a provider's host")

    with monkeypatch.context() as patch:  # Core asks no provider, not even DNS
        patch.setattr("framehall.sources.registry.check_destination", no_dns)
        task = await url_lookup(client, admin)
    assert task["kind"] == "url"
    assert task["provider_id"] == "direct-url"
    assert task["state"] == "queued"
    assert task["created_by"] == str(callers.ids["admin"])
    async with sessions() as db:
        job = await db.get(Job, await downloader.job_id(task["id"]))
        assert job is not None
        assert (job.type, job.queue, job.priority) == (LOOKUP.name, "sources", 50)
        assert job.payload["url"] == FILM_URL
    assert job.priority > DOWNLOAD.priority

    await downloader.run(task["id"])
    response = await client.get(f"{SOURCES}/tasks/{task['id']}", headers=admin)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "succeeded"
    assert body["error"] is None
    [item] = body["items"]
    assert item["external_id"] == FILM_URL
    assert item["title"] == "Heat (1995)"
    assert item["download"] == {"permitted": False, "reason": "rights_basis_required"}
    # S9-2: no remote links or images.
    assert "url" not in item
    assert "thumbnails" not in item


async def test_unsafe_urls_are_refused_before_anything_is_queued(
    client: httpx.AsyncClient, callers: Callers, sessions: Sessions, resolver: FakeResolver
) -> None:
    """S9-6: URLs are checked in Core first; nothing is queued for a bad one."""
    await enable(sessions, resolver, "direct-url")
    admin = callers.headers["admin"]
    for url, code in (
        ("ftp://videos.example.com/film.mp4", "no_provider_for_url"),
        ("https://user:secret@videos.example.com/film.mp4", "url_rejected"),
        ("https://127.0.0.1/film.mp4", "url_rejected"),
        ("https://videos.example.com/" + "a" * 2048, "validation_error"),
    ):
        response = await client.post(
            f"{SOURCES}/lookups", json={"kind": "url", "url": url}, headers=admin
        )
        assert response.status_code == 422, (url, response.text)
        assert response.json()["code"] == code
        assert "secret" not in response.text
    assert await _jobs(sessions) == 0


async def test_a_link_of_a_disabled_provider_names_that_provider(
    client: httpx.AsyncClient, callers: Callers, sessions: Sessions
) -> None:
    """A youtu.be link while YouTube is off (the default) says what to turn on."""
    admin = callers.headers["admin"]
    response = await client.post(
        f"{SOURCES}/lookups",
        json={"kind": "url", "url": "https://youtu.be/BaW_jenozKc"},
        headers=admin,
    )
    assert response.status_code == 409, response.text
    body = response.json()
    assert (body["code"], body["provider_id"]) == ("provider_disabled", "youtube")
    assert "BaW_jenozKc" not in response.text  # the link is not echoed
    response = await client.post(
        f"{SOURCES}/lookups",
        json={"kind": "search", "provider_id": "mediathekview", "query": {"text": "Tatort"}},
        headers=admin,
    )
    assert response.status_code == 409, response.text
    assert response.json()["provider_id"] == "mediathekview"
    assert await _jobs(sessions) == 0
    async with sessions() as db:
        assert not list(await db.scalars(select(SourceTask.id)))


async def _jobs(sessions: Sessions) -> int:
    async with sessions() as db:
        return len(list(await db.scalars(select(Job.id))))


async def test_searches_need_an_enabled_provider_that_searches(
    client: httpx.AsyncClient, callers: Callers, sessions: Sessions, resolver: FakeResolver
) -> None:
    await enable(sessions, resolver, "direct-url")
    admin = callers.headers["admin"]

    async def search(provider_id: str, text_value: str = "Tatort") -> httpx.Response:
        return await client.post(
            f"{SOURCES}/lookups",
            json={"kind": "search", "provider_id": provider_id, "query": {"text": text_value}},
            headers=admin,
        )

    assert (await search("direct-url")).json()["code"] == "capability_not_supported"
    assert (await search("mediathekview")).json()["code"] == "provider_disabled"
    assert (await search("nothing")).status_code == 404
    await enable(sessions, resolver, "mediathekview")
    assert (await search("mediathekview", "x" * 201)).status_code == 422
    response = await search("mediathekview")
    assert response.status_code == 202, response.text
    assert response.json()["kind"] == "search"
    async with sessions() as db:
        job = await db.scalar(select(Job).where(Job.type == LOOKUP.name))
        assert job is not None
        assert job.payload["search"]["text"] == "Tatort"


async def test_unfinished_lookups_are_limited_per_user_and_in_total(
    client: httpx.AsyncClient,
    callers: Callers,
    sessions: Sessions,
    resolver: FakeResolver,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S9-6: 5 per user, 20 in all, counted from Core's own records (S9-1)."""
    await enable(sessions, resolver, "direct-url")
    admin, root = callers.headers["admin"], callers.headers["superadmin"]
    for _ in range(5):
        await url_lookup(client, admin)
    response = await client.post(
        f"{SOURCES}/lookups", json={"kind": "url", "url": FILM_URL}, headers=admin
    )
    assert response.status_code == 429
    assert response.json()["code"] == "too_many_lookups"
    # The downloader cannot shift the count to another user or make lookups look old.
    async with sessions() as db:
        await db.execute(
            update(Job).values(
                created_by_user_id=callers.ids["superadmin"],
                created_at=datetime.now(UTC) - timedelta(days=1),
            )
        )
        await db.commit()
    again = await client.post(
        f"{SOURCES}/lookups", json={"kind": "url", "url": FILM_URL}, headers=admin
    )
    assert again.status_code == 429
    # Others still can, up to the total.
    monkeypatch.setattr(tasks_module, "MAX_OPEN_TOTAL", 7)
    await url_lookup(client, root)
    await url_lookup(client, root)
    response = await client.post(
        f"{SOURCES}/lookups", json={"kind": "url", "url": FILM_URL}, headers=root
    )
    assert response.status_code == 429
    # A lookup counts as unfinished only for a while, whatever its job says.
    await age_tasks(sessions, tasks_module.OPEN_WINDOW)
    await url_lookup(client, admin)


async def test_finished_lookups_no_longer_count(
    client: httpx.AsyncClient,
    callers: Callers,
    sessions: Sessions,
    resolver: FakeResolver,
    downloader: Downloader,
) -> None:
    await enable(sessions, resolver, "direct-url")
    admin = callers.headers["admin"]
    started = [await url_lookup(client, admin) for _ in range(5)]
    await downloader.finish(started[0]["id"], {"items": []})
    await url_lookup(client, admin)


async def test_tasks_are_seen_by_their_creator_and_administrators_only(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    callers: Callers,
    sessions: Sessions,
    resolver: FakeResolver,
    grant_users: None,
) -> None:
    """S9-3, B5-3: another non-administrator gets 404, as for a task that does not exist."""
    await enable(sessions, resolver, "direct-url")
    await create_user("bea", role=UserRole.USER, password_hash=password_hash())
    bea = bearer((await login(client, "bea"))["access_token"])
    anna = callers.headers["user"]
    task = await url_lookup(client, anna)
    path = f"{SOURCES}/tasks/{task['id']}"
    assert (await client.get(path, headers=anna)).status_code == 200
    assert (await client.get(path, headers=callers.headers["admin"])).status_code == 200
    assert (await client.get(path, headers=callers.headers["superadmin"])).status_code == 200
    hidden = await client.get(path, headers=bea)
    assert hidden.status_code == 404
    assert hidden.json()["code"] == "task_not_found"
    admins = await url_lookup(client, callers.headers["admin"])
    assert (await client.get(f"{SOURCES}/tasks/{admins['id']}", headers=anna)).status_code == 404


async def test_the_task_endpoint_answers_for_no_other_job(
    client: httpx.AsyncClient, callers: Callers, sessions: Sessions, resolver: FakeResolver
) -> None:
    """S9-3: job ids of other job types are not tasks."""
    await enable(sessions, resolver, "direct-url")
    task = await url_lookup(client, callers.headers["admin"])
    async with sessions() as db:
        job_id = await db.scalar(
            select(SourceTask.job_id).where(SourceTask.id == uuid.UUID(task["id"]))
        )
    root = callers.headers["superadmin"]
    for unknown in (job_id, uuid.uuid4()):
        response = await client.get(f"{SOURCES}/tasks/{unknown}", headers=root)
        assert response.status_code == 404
        assert response.json()["code"] == "task_not_found"


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT 1 FROM source_tasks LIMIT 1",
        "UPDATE source_tasks SET user_id = user_id WHERE false",
        "INSERT INTO source_tasks (id, kind, provider_id, user_id) "
        "VALUES (gen_random_uuid(), 'url', 'direct-url', gen_random_uuid())",
        "DELETE FROM source_tasks WHERE false",
    ],
)
async def test_the_downloader_role_cannot_touch_the_task_records(
    downloader_url: str, statement: str
) -> None:
    """S9-1: who started a lookup, and when, is decided only by Core."""
    engine = create_async_engine(downloader_url)
    try:
        async with engine.connect() as connection:
            with pytest.raises(ProgrammingError, match="permission denied"):
                await connection.execute(text(statement))
    finally:
        await engine.dispose()


async def test_results_are_checked_before_they_are_shown(
    client: httpx.AsyncClient,
    callers: Callers,
    sessions: Sessions,
    resolver: FakeResolver,
    downloader: Downloader,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S9-2: the downloader writes results; Core checks size, shape and every item."""
    monkeypatch.setattr(tasks_module, "MAX_OPEN_PER_USER", 50)
    await enable(sessions, resolver, "direct-url")
    admin = callers.headers["admin"]

    async def shown(result: Any, *, raw: str | None = None) -> dict[str, Any]:
        task = await url_lookup(client, admin)
        if raw is not None:
            await downloader.write_raw_result(task["id"], raw)
        else:
            await downloader.finish(task["id"], result)
        response = await client.get(f"{SOURCES}/tasks/{task['id']}", headers=admin)
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    def failed(body: dict[str, Any], code: str) -> None:
        assert body["state"] == "failed", body
        assert body["error"] == {"code": code, "reason": None}
        assert body["items"] is None

    huge = json.dumps({"items": [item_json(title="x" * 400)] * 2, "pad": "y" * 600_000})
    failed(await shown(None, raw=huge), "result_too_large")
    failed(await shown({"items": [item_json()], "extra": 1}), "result_invalid")
    failed(await shown({"items": [item_json(colour="red")]}), "result_invalid")
    failed(
        await shown({"items": [item_json(f"id{index}") for index in range(101)]}), "result_invalid"
    )
    failed(await shown({"items": [item_json(url="javascript:alert(1)")]}), "result_invalid")
    failed(await shown({"items": [item_json(url="https://user@evil.example/")]}), "result_invalid")
    failed(
        await shown({"items": [item_json(published_at="2026-12-08T10:00:00")]}), "result_invalid"
    )
    unsafe_id = item_json("id\u202e1", url="https://www.youtube.com/watch?v=id1")
    failed(await shown({"items": [unsafe_id]}), "result_invalid")
    failed(await shown({"items": [item_json(size_bytes="12")]}), "result_invalid")  # strict
    failed(await shown({"items": [item_json(title="x" * 501)]}), "result_invalid")
    failed(await shown([1, 2]), "result_invalid")

    body = await shown(
        {
            "items": [
                item_json(
                    title="  Der\u202e Film\x07\n zweiter Teil ",
                    channel="ARD\u2066",
                    description="Zeile 1\nZeile 2\x07",
                    license={"name": "CC BY\u202b", "spdx_id": "CC-BY-4.0", "attribution": None},
                )
            ]
        }
    )
    assert body["state"] == "succeeded"
    [item] = body["items"]
    assert item["title"] == "Der Film zweiter Teil"
    assert item["channel"] == "ARD"
    assert item["description"] == "Zeile 1\nZeile 2"
    assert item["license"]["name"] == "CC BY"


async def test_failed_tasks_show_only_an_error_code(
    client: httpx.AsyncClient,
    callers: Callers,
    sessions: Sessions,
    resolver: FakeResolver,
    downloader: Downloader,
) -> None:
    """S9-7: never the downloader's message, which can carry paths and URLs."""
    await enable(sessions, resolver, "direct-url")
    admin = callers.headers["admin"]
    message = "/srv/framehall/secret https://x.example/?key=1"
    unavailable = "item_unavailable"
    failures: tuple[tuple[dict[str, Any], str, str | None], ...] = (
        (describe_failure(ItemUnavailableError("removed")), unavailable, "removed"),
        (
            describe_failure(ItemUnavailableError("sign_in_required")),
            unavailable,
            "sign_in_required",
        ),
        (describe_failure(ItemUnavailableError("invalid_id")), unavailable, None),  # not listed
        (
            describe_failure(PermanentJobError(message, code="provider_changed")),
            "provider_changed",
            None,
        ),
        (describe_failure(RuntimeError(message)), "internal_error", None),
        (error_details("Bad Code!", message), "lookup_failed", None),
        ({"code": unavailable}, "lookup_failed", None),
        # What a downloader could write: only listed reasons of item_unavailable show.
        ({"type": unavailable, "message": "", "reason": message}, unavailable, None),
        ({"type": unavailable, "message": "", "reason": ["removed"]}, unavailable, None),
        ({"type": "fetch_failed", "message": "", "reason": "removed"}, "fetch_failed", None),
    )
    for error, shown, reason in failures:
        task = await url_lookup(client, admin)
        await downloader.finish(task["id"], state=JobState.FAILED, error=error)
        response = await client.get(f"{SOURCES}/tasks/{task['id']}", headers=admin)
        assert response.json()["error"] == {"code": shown, "reason": reason}, error
        assert "secret" not in response.text
        assert "key=1" not in response.text
    task = await url_lookup(client, admin)
    async with sessions() as db:
        await db.execute(
            text("DELETE FROM jobs WHERE id = :id"), {"id": await downloader.job_id(task["id"])}
        )
        await db.commit()
    lost = await client.get(f"{SOURCES}/tasks/{task['id']}", headers=admin)
    assert lost.json()["state"] == "failed"
    assert lost.json()["error"] == {"code": "task_lost", "reason": None}


def test_the_worker_records_only_reason_codes() -> None:
    assert describe_failure(ItemUnavailableError("sign_in_required")) == {
        "type": "item_unavailable",
        "message": "The item is not available: sign_in_required.",
        "reason": "sign_in_required",
    }
    assert describe_failure(UrlRejectedError(UrlRejection.CREDENTIALS))["reason"] == (
        "credentials_in_url"
    )
    # Free text is not a reason code.
    assert "reason" not in describe_failure(ProviderNotReadyError("no state directory configured"))
    assert "reason" not in describe_failure(PermanentJobError("x", code="provider_changed"))


async def test_self_tests_and_index_refreshes_run_in_the_downloader(
    client: httpx.AsyncClient,
    callers: Callers,
    sessions: Sessions,
    resolver: FakeResolver,
    downloader: Downloader,
) -> None:
    admin = callers.headers["admin"]
    test = await client.post(f"{SOURCES}/providers/direct-url/test", headers=admin)
    assert test.status_code == 202, test.text
    assert test.json()["kind"] == "test"
    await downloader.run(test.json()["id"])
    result = (await client.get(f"{SOURCES}/tasks/{test.json()['id']}", headers=admin)).json()
    assert result["state"] == "succeeded"
    assert result["self_test"]["checks"]
    assert result["items"] is None

    refused = await client.post(f"{SOURCES}/providers/direct-url/refresh", headers=admin)
    assert refused.status_code == 404 or refused.json()["code"] in {
        "provider_disabled",
        "refresh_not_offered",
    }
    await enable(sessions, resolver, "direct-url", "mediathekview")
    refused = await client.post(f"{SOURCES}/providers/direct-url/refresh", headers=admin)
    assert refused.status_code == 409
    assert refused.json()["code"] == "refresh_not_offered"
    first = await client.post(f"{SOURCES}/providers/mediathekview/refresh", headers=admin)
    assert first.status_code == 202, first.text
    assert first.json()["kind"] == "refresh"
    soon = await client.post(
        f"{SOURCES}/providers/mediathekview/refresh", headers=callers.headers["superadmin"]
    )
    assert soon.status_code == 409
    assert soon.json()["code"] == "refresh_too_soon"
    assert 1 <= int(soon.headers["Retry-After"]) <= 601
    await age_tasks(sessions, tasks_module.REFRESH_INTERVAL)
    later = await client.post(f"{SOURCES}/providers/mediathekview/refresh", headers=admin)
    assert later.status_code == 202
    async with sessions() as db:
        jobs = list(await db.scalars(select(Job).where(Job.type == REFRESH.name)))
    assert len(jobs) == 1  # one refresh job per provider at a time
    await downloader.finish(
        later.json()["id"], {"updated": True, "entries": 12, "skipped_entries": 0}
    )
    done = (await client.get(f"{SOURCES}/tasks/{later.json()['id']}", headers=admin)).json()
    assert done["refresh"] == {"updated": True, "entries": 12, "skipped_entries": 0}


async def test_the_downloader_checks_the_url_and_its_provider_again(
    sessions: Sessions, resolver: FakeResolver, downloader: Downloader
) -> None:
    await enable(sessions, resolver, "direct-url")
    registry = await downloader.registry()
    payload = LookupPayload(
        task_id=uuid.uuid4(), kind=SourceTaskKind.URL, provider_id="youtube", url=FILM_URL
    )
    with pytest.raises(PermanentJobError) as caught:
        await jobs_module.lookup(payload, registry)
    assert caught.value.code == "provider_changed"
    rebound = payload.model_copy(
        update={"provider_id": "direct-url", "url": "https://rebind.example.com/film.mp4"}
    )
    with pytest.raises(UrlRejectedError):
        await jobs_module.lookup(rebound, registry)
    with pytest.raises(PermanentJobError) as caught:
        await jobs_module.lookup(payload.model_copy(update={"url": None}), registry)
    assert caught.value.code == "invalid_lookup"


# Destinations and downloads


async def test_destinations_list_the_downloads_folder_and_import_roots(
    client: httpx.AsyncClient,
    callers: Callers,
    sources_config: Any,
    sessions: Sessions,
    db_engine: AsyncEngine,
) -> None:
    admin = callers.headers["admin"]
    response = await client.get(f"{SOURCES}/destinations", headers=admin)
    assert response.status_code == 200, response.text
    downloads, root = response.json()
    assert downloads["kind"] == "downloads"
    assert downloads["path"] == str(sources_config.downloads_dir)
    assert root["path"] == str(sources_config.import_roots[0])
    assert (root["usable"], root["problem"], root["library_id"]) == (False, "no_library", None)


async def test_a_download_is_created_from_a_lookup_into_a_library(
    client: httpx.AsyncClient,
    callers: Callers,
    sessions: Sessions,
    resolver: FakeResolver,
    downloader: Downloader,
    import_library: uuid.UUID,
    sources_config: Any,
) -> None:
    await enable(sessions, resolver, "direct-url")
    admin = callers.headers["admin"]
    destinations = (await client.get(f"{SOURCES}/destinations", headers=admin)).json()
    assert destinations[1]["usable"]
    assert destinations[1]["library_id"] == str(import_library)
    assert destinations[1]["library_name"] == "Downloads"

    task = await finished_lookup(client, admin, downloader)
    response = await client.post(
        f"{SOURCES}/downloads",
        json={
            "task_id": task["id"],
            "external_id": FILM_URL,
            "destination": str(sources_config.import_roots[0]),
            "priority": "high",
            "rights_basis": "written_permission",
            "filename_template": "{title}",
        },
        headers=admin,
    )
    assert response.status_code == 201, response.text
    download = response.json()
    assert download["title"] == "Heat (1995)"
    assert download["provider_id"] == "direct-url"
    assert download["library_id"] == str(import_library)
    assert download["priority"] == "high"
    assert download["state"] in {"queued", "running"}
    assert download["created_by"] == str(callers.ids["admin"])
    async with sessions() as db:
        row = await db.get(SourceDownload, uuid.UUID(download["id"]))
        assert row is not None
        assert row.target_stem == "Heat (1995)"  # rendered in Core (S9-2)
        jobs = list(await db.scalars(select(Job.type).where(Job.type == DOWNLOAD.name)))
    assert jobs == [DOWNLOAD.name]
    actions = await audit_actions(sessions)
    assert actions == [
        (
            "source.download.created",
            {"provider": "direct-url", "rights_basis": "written_permission", "imported": True},
        )
    ]
    again = await client.post(
        f"{SOURCES}/downloads",
        json={
            "task_id": task["id"],
            "external_id": FILM_URL,
            "destination": str(sources_config.import_roots[0]),
            "rights_basis": "written_permission",
        },
        headers=admin,
    )
    assert again.status_code == 409
    assert again.json()["code"] == "download_exists"


async def test_downloads_come_only_from_a_fresh_lookup_of_the_caller(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    callers: Callers,
    sessions: Sessions,
    resolver: FakeResolver,
    downloader: Downloader,
    grant_users: None,
) -> None:
    """S9-1: the lookup's owner, age and provider come from Core's record."""
    await enable(sessions, resolver, "direct-url")
    admin, anna = callers.headers["admin"], callers.headers["user"]

    async def create(
        headers: dict[str, str], task_id: str, external_id: str = FILM_URL
    ) -> httpx.Response:
        return await client.post(
            f"{SOURCES}/downloads",
            json={
                "task_id": task_id,
                "external_id": external_id,
                "rights_basis": "rights_holder",
            },
            headers=headers,
        )

    task = await finished_lookup(client, admin, downloader)
    other = await create(admin, task["id"], OTHER_URL)
    assert other.status_code == 409
    assert other.json()["reason"] == "item_not_in_lookup"
    # Another non-administrator cannot use the admin's lookup, even when the
    # downloader rewrites the job to look like theirs.
    async with sessions() as db:
        await db.execute(update(Job).values(created_by_user_id=callers.ids["user"]))
        await db.commit()
    assert (await create(anna, task["id"])).json()["code"] == "task_not_found"
    extra = {"task_id": task["id"], "external_id": FILM_URL, "provider_id": "youtube"}
    assert (await client.post(f"{SOURCES}/downloads", json=extra, headers=admin)).status_code == 422

    pending = await url_lookup(client, admin)
    assert (await create(admin, pending["id"])).json()["reason"] == "not_finished"
    failed = await url_lookup(client, admin)
    await downloader.finish(
        failed["id"], state=JobState.FAILED, error=error_details("timeout", "Too slow.")
    )
    assert (await create(admin, failed["id"])).json()["reason"] == "failed"
    test = await client.post(f"{SOURCES}/providers/direct-url/test", headers=admin)
    await downloader.finish(test.json()["id"], {"passed": True, "checks": []})
    assert (await create(admin, test.json()["id"])).json()["reason"] == "not_an_item_lookup"

    # An hour old by Core's record, whatever the job's times say.
    async with sessions() as db:
        await db.execute(
            update(Job)
            .where(Job.id == await downloader.job_id(task["id"]))
            .values(created_at=datetime.now(UTC), finished_at=datetime.now(UTC))
        )
        await db.commit()
    await age_tasks(sessions, tasks_module.LOOKUP_MAX_AGE + timedelta(seconds=5))
    expired = await create(admin, task["id"])
    assert expired.status_code == 409
    assert expired.json()["reason"] == "expired"
    async with sessions() as db:
        assert (await db.scalar(select(SourceDownload.id))) is None


async def test_rights_bases_are_recorded_with_the_user_name(
    client: httpx.AsyncClient,
    callers: Callers,
    sessions: Sessions,
    resolver: FakeResolver,
    downloader: Downloader,
) -> None:
    await enable(sessions, resolver, "youtube")
    admin = callers.headers["admin"]
    task = await url_lookup(client, admin, YOUTUBE_URL)
    assert task["provider_id"] == "youtube"
    await downloader.finish(task["id"], {"items": [item_json()]})
    shown = (await client.get(f"{SOURCES}/tasks/{task['id']}", headers=admin)).json()
    assert shown["items"][0]["download"] == {
        "permitted": False,
        "reason": "rights_basis_required",
    }
    body = {"task_id": task["id"], "external_id": "dQw4w9WgXcQ"}
    refused = await client.post(f"{SOURCES}/downloads", json=body, headers=admin)
    assert refused.status_code == 422
    assert (refused.json()["code"], refused.json()["reason"]) == (
        "download_not_permitted",
        "rights_basis_required",
    )
    response = await client.post(
        f"{SOURCES}/downloads", json={**body, "rights_basis": "rights_holder"}, headers=admin
    )
    assert response.status_code == 201, response.text
    download = response.json()
    assert download["rights_basis"] == "rights_holder"
    assert download["rights_recorded_by"] == "adam"
    assert download["rights_recorded_at"] is not None
    assert (
        "source.download.created",
        {"provider": "youtube", "rights_basis": "rights_holder", "imported": False},
    ) in await audit_actions(sessions)


async def _download(
    client: httpx.AsyncClient, headers: dict[str, str], downloader: Downloader, url: str = FILM_URL
) -> dict[str, Any]:
    task = await url_lookup(client, headers, url)
    await downloader.run(task["id"])
    response = await client.post(
        f"{SOURCES}/downloads",
        json={"task_id": task["id"], "external_id": url, "rights_basis": "rights_holder"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_downloads_are_paused_resumed_cancelled_retried_and_listed(
    client: httpx.AsyncClient,
    callers: Callers,
    sessions: Sessions,
    resolver: FakeResolver,
    downloader: Downloader,
) -> None:
    await enable(sessions, resolver, "direct-url")
    admin = callers.headers["admin"]
    first = await _download(client, admin, downloader)
    second = await _download(client, admin, downloader, OTHER_URL)
    path = f"{SOURCES}/downloads/{first['id']}"
    paused = await client.post(f"{path}/pause", headers=admin)
    assert paused.status_code == 200, paused.text
    assert paused.json()["state"] == "paused"
    assert (await client.post(f"{path}/pause", headers=admin)).json()["code"] == (
        "invalid_download_state"
    )
    resumed = await client.post(f"{path}/resume", headers=admin)
    assert resumed.json()["state"] in {"queued", "running"}
    cancelled = await client.post(f"{path}/cancel", headers=admin)
    assert cancelled.json()["state"] == "cancelled"
    retried = await client.post(f"{path}/retry", headers=admin)
    assert retried.json()["state"] in {"queued", "running"}
    assert (await client.get(path, headers=admin)).json()["id"] == first["id"]
    missing = await client.get(f"{SOURCES}/downloads/{uuid.uuid4()}", headers=admin)
    assert missing.status_code == 404
    assert missing.json()["code"] == "download_not_found"

    page = (await client.get(f"{SOURCES}/downloads", params={"limit": 1}, headers=admin)).json()
    assert [item["id"] for item in page["items"]] == [second["id"]]  # newest first
    rest = await client.get(
        f"{SOURCES}/downloads",
        params={"limit": 1, "cursor": page["next_cursor"]},
        headers=admin,
    )
    assert [item["id"] for item in rest.json()["items"]] == [first["id"]]
    assert rest.json()["next_cursor"] is None
    await client.post(f"{SOURCES}/downloads/{second['id']}/pause", headers=admin)
    only = await client.get(f"{SOURCES}/downloads", params={"state": "paused"}, headers=admin)
    assert [item["id"] for item in only.json()["items"]] == [second["id"]]
    bad = await client.get(f"{SOURCES}/downloads", params={"cursor": "!"}, headers=admin)
    assert bad.status_code == 400


async def test_non_administrators_see_only_their_own_downloads(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    callers: Callers,
    sessions: Sessions,
    resolver: FakeResolver,
    downloader: Downloader,
    grant_users: None,
) -> None:
    """DJ-4 / B5-3, should a role other than ADMIN ever get the permission."""
    await enable(sessions, resolver, "direct-url")
    admin, anna = callers.headers["admin"], callers.headers["user"]
    await create_user("bea", role=UserRole.USER, password_hash=password_hash())
    bea = bearer((await login(client, "bea"))["access_token"])
    admins = await _download(client, admin, downloader)
    annas = await _download(client, anna, downloader, OTHER_URL)

    def ids(response: httpx.Response) -> list[str]:
        return [item["id"] for item in response.json()["items"]]

    assert ids(await client.get(f"{SOURCES}/downloads", headers=anna)) == [annas["id"]]
    assert ids(await client.get(f"{SOURCES}/downloads", headers=bea)) == []
    assert ids(await client.get(f"{SOURCES}/downloads", headers=admin)) == [
        annas["id"],
        admins["id"],
    ]
    for method, suffix in (("GET", ""), ("POST", "/pause"), ("POST", "/cancel")):
        response = await client.request(
            method, f"{SOURCES}/downloads/{admins['id']}{suffix}", headers=anna
        )
        assert response.status_code == 404, (suffix, response.text)
        assert response.json()["code"] == "download_not_found"
    own = await client.post(f"{SOURCES}/downloads/{annas['id']}/pause", headers=anna)
    assert own.status_code == 200
    by_admin = await client.post(f"{SOURCES}/downloads/{annas['id']}/resume", headers=admin)
    assert by_admin.status_code == 200
