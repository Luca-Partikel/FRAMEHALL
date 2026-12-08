"""Subscriptions API (``/api/v1/sources/subscriptions``, WP-S6), with the
security notes SUB-2 (rights basis) and SUB-7 (scoping, checks, audit)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from framehall.auth.permissions import ROLE_PERMISSIONS, Permission
from framehall.jobs.models import WAITING_STATES, Job
from framehall.server.models import AuditEvent
from framehall.sources.subscriptions.jobtypes import CYCLE
from framehall.sources.tables import SourceDownload, SourceSubscription
from framehall.users.models import UserRole
from tests.accounts import UserFactory, bearer, login
from tests.accounts import clean_state as clean_state
from tests.accounts import create_user as create_user
from tests.sources.api_support import SOURCES, Callers, Sessions, enable, password_hash
from tests.sources.api_support import app as app
from tests.sources.api_support import callers as callers
from tests.sources.api_support import import_library as import_library
from tests.sources.api_support import media_dir as media_dir
from tests.sources.api_support import sessions as sessions
from tests.sources.api_support import settings as settings
from tests.sources.api_support import sources_config as sources_config
from tests.sources.conftest import FakeResolver
from tests.sources.download_env import FILM_URL
from tests.sources.subscription_support import PLAYLIST_URL, Cycle, video_id
from tests.sources.subscription_support import channel as channel
from tests.sources.subscription_support import cycle as cycle
from tests.sources.subscription_support import monitors as monitors

SUBSCRIPTIONS = f"{SOURCES}/subscriptions"
PLAYLIST: dict[str, Any] = {
    "provider_id": "youtube",
    "kind": "playlist",
    "url": PLAYLIST_URL,
    "name": "Lectures",
    "import_mode": "all",
    "filename_template": "{index:02} {title}",
    "rights_basis": "rights_holder",
}


@pytest.fixture
def grant_users(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give USER accounts the Source Manager permission, as a later role might (B5-3)."""
    monkeypatch.setitem(
        ROLE_PERMISSIONS,
        UserRole.USER,
        ROLE_PERMISSIONS[UserRole.USER] | {Permission.SOURCES_MANAGE},
    )


async def subscribe(
    client: httpx.AsyncClient, headers: dict[str, str], **values: Any
) -> dict[str, Any]:
    response = await client.post(SUBSCRIPTIONS, json={**PLAYLIST, **values}, headers=headers)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def audit_actions(sessions: Sessions) -> list[tuple[str, dict[str, Any]]]:
    async with sessions() as db:
        rows = await db.scalars(select(AuditEvent).order_by(AuditEvent.id))
        return [
            (row.action, {**row.details, "target": (row.target_type, str(row.target_id))})
            for row in rows
            if row.action.startswith("source.subscription.")
        ]


async def subscription_rows(sessions: Sessions) -> list[SourceSubscription]:
    async with sessions() as db:
        return list(await db.scalars(select(SourceSubscription)))


async def waiting_cycles(sessions: Sessions) -> int:
    async with sessions() as db:
        jobs = await db.scalars(
            select(Job).where(Job.type == CYCLE.name, Job.state.in_(WAITING_STATES))
        )
        return len(list(jobs))


async def test_an_administrator_subscribes_and_the_rights_basis_is_recorded(
    client: httpx.AsyncClient, callers: Callers, sessions: Sessions, cycle: Cycle
) -> None:
    created = await subscribe(client, callers.headers["admin"])
    assert created["provider_id"] == "youtube"
    assert (created["kind"], created["url"], created["query"]) == ("playlist", PLAYLIST_URL, None)
    assert (created["import_mode"], created["item_order"]) == ("all", "listing")
    assert (created["interval_minutes"], created["max_entries"]) == (360, 1000)
    assert created["rights_basis"] == "rights_holder"
    assert created["rights_recorded_by"] == "adam"
    assert created["rights_recorded_at"] is not None
    assert created["owner"] == str(callers.ids["admin"])
    assert (created["enabled"], created["paused_reason"], created["checking"]) == (
        True,
        None,
        False,
    )
    assert created["items"] == {
        "seen": 0,
        "wanted": 0,
        "unavailable": 0,
        "queued": 0,
        "skipped": 0,
    }
    assert await waiting_cycles(sessions) == 1
    [(action, details)] = await audit_actions(sessions)
    assert action == "source.subscription.created"
    assert details["target"] == ("source_subscription", created["id"])
    assert (details["kind"], details["rights_basis"]) == ("playlist", "rights_holder")
    assert PLAYLIST_URL not in str(details)  # SUB-8: no URLs in records

    fetched = await client.get(f"{SUBSCRIPTIONS}/{created['id']}", headers=callers.headers["admin"])
    assert fetched.status_code == 200
    assert fetched.json() == created
    listed = await client.get(SUBSCRIPTIONS, headers=callers.headers["admin"])
    assert [item["id"] for item in listed.json()["items"]] == [created["id"]]


@pytest.mark.parametrize(
    ("values", "status", "code"),
    [
        ({"url": FILM_URL}, 422, "url_of_another_provider"),
        ({"url": "http://127.0.0.1/playlist?list=PLsubscriptionTest01"}, 422, None),
        ({"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"}, 422, "wrong_kind_of_url"),
        ({"url": "https://www.youtube.com/@lectures"}, 422, "wrong_kind_of_url"),
        ({"kind": "channel"}, 422, "wrong_kind_of_url"),
        ({"url": None}, 422, "validation_error"),
        ({"kind": "search", "url": None, "query": {"text": "Lectures"}}, 409, None),
        ({"provider_id": "direct-url", "url": FILM_URL}, 409, "capability_not_supported"),
        ({"provider_id": "nowhere"}, 404, "unknown_provider"),
        ({"import_mode": "new"}, 422, "validation_error"),
        ({"filename_template": "{nothing}"}, 422, None),
        ({"destination": "/etc"}, 422, None),
        ({"interval_minutes": 59}, 422, "validation_error"),
        ({"options": {"format": "x" * 500}}, 422, None),
    ],
)
async def test_a_subscription_is_checked_before_it_is_stored(
    client: httpx.AsyncClient,
    callers: Callers,
    sessions: Sessions,
    cycle: Cycle,
    resolver: FakeResolver,
    values: dict[str, Any],
    status: int,
    code: str | None,
) -> None:
    """SUB-7: the URL, provider, rules, template, destination and options."""
    await enable(sessions, resolver, "direct-url")
    response = await client.post(
        SUBSCRIPTIONS, json={**PLAYLIST, **values}, headers=callers.headers["admin"]
    )
    assert response.status_code == status, response.text
    if code is not None:
        assert response.json()["code"] == code
    assert await subscription_rows(sessions) == []
    assert await waiting_cycles(sessions) == 0
    assert await audit_actions(sessions) == []


async def test_a_change_records_a_new_rights_basis_with_its_author(
    client: httpx.AsyncClient, callers: Callers, sessions: Sessions, cycle: Cycle
) -> None:
    """SUB-2: only a given `rights_basis` is recorded anew, by whoever gave it."""
    created = await subscribe(client, callers.headers["admin"])
    path = f"{SUBSCRIPTIONS}/{created['id']}"
    renamed = await client.patch(
        path, json={"name": "Lectures 2027"}, headers=callers.headers["superadmin"]
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Lectures 2027"
    assert renamed.json()["rights_recorded_by"] == "adam"
    changed = await client.patch(
        path, json={"rights_basis": "written_permission"}, headers=callers.headers["superadmin"]
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["rights_basis"] == "written_permission"
    assert changed.json()["rights_recorded_by"] == "root"
    assert changed.json()["rights_recorded_at"] > created["rights_recorded_at"]
    removed = await client.patch(
        path, json={"rights_basis": None}, headers=callers.headers["admin"]
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["rights_basis"] is None
    assert removed.json()["rights_recorded_by"] is None
    for body in ({"name": None}, {"import_mode": "new"}, {"interval_minutes": 10081}):
        refused = await client.patch(path, json=body, headers=callers.headers["admin"])
        assert refused.status_code == 422, (body, refused.text)
    actions = await audit_actions(sessions)
    assert [action for action, _ in actions] == [
        "source.subscription.created",
        "source.subscription.changed",
        "source.subscription.changed",
        "source.subscription.changed",
    ]
    assert [details["fields"] for _, details in actions[1:]] == [
        ["name"],
        ["rights_basis"],
        ["rights_basis"],
    ]
    assert actions[2][1]["rights_basis"] == "written_permission"


async def test_new_rules_apply_to_the_items_already_seen(
    client: httpx.AsyncClient, callers: Callers, cycle: Cycle
) -> None:
    created = await subscribe(client, callers.headers["admin"], import_mode="selected")
    await cycle.settle()
    path = f"{SUBSCRIPTIONS}/{created['id']}"
    assert (await client.get(path, headers=callers.headers["admin"])).json()["items"]["seen"] == 3
    changed = await client.patch(
        path,
        json={"import_mode": "new", "since": "2026-11-02"},
        headers=callers.headers["admin"],
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["since"] == "2026-11-02"
    assert changed.json()["items"]["wanted"] == 2  # published on 2 and 3 November


async def test_a_check_can_be_asked_for_once_every_ten_minutes(
    client: httpx.AsyncClient, callers: Callers, sessions: Sessions, cycle: Cycle
) -> None:
    created = await subscribe(client, callers.headers["admin"])
    path = f"{SUBSCRIPTIONS}/{created['id']}/check"
    first = await client.post(path, headers=callers.headers["admin"])
    assert first.status_code == 202, first.text
    again = await client.post(path, headers=callers.headers["superadmin"])
    assert again.status_code == 409
    assert again.json()["code"] == "check_too_soon"
    retry_after = int(again.headers["Retry-After"])
    assert 0 < retry_after <= 600
    assert again.json()["retry_after"] == retry_after
    assert await waiting_cycles(sessions) == 1


async def test_items_carry_no_links_and_can_be_picked_or_skipped(
    client: httpx.AsyncClient, callers: Callers, sessions: Sessions, cycle: Cycle
) -> None:
    admin = callers.headers["admin"]
    created = await subscribe(client, admin, import_mode="selected")
    other = await subscribe(client, admin, import_mode="selected", name="Other")
    await cycle.settle()
    path = f"{SUBSCRIPTIONS}/{created['id']}/items"
    listed = await client.get(path, headers=admin)
    assert listed.status_code == 200, listed.text
    items = {item["external_id"]: item for item in listed.json()["items"]}
    assert set(items) == {video_id(1), video_id(2), video_id(3)}
    for item in items.values():
        assert "url" not in item
        assert "youtube" not in str(item)
        assert (item["state"], item["picked"], item["listed"]) == ("seen", None, True)
    first, second = items[video_id(1)]["id"], items[video_id(2)]["id"]
    picked = await client.post(f"{path}/{first}/select", headers=admin)
    assert picked.status_code == 200, picked.text
    assert (picked.json()["state"], picked.json()["picked"]) == ("wanted", True)
    skipped = await client.post(f"{path}/{second}/skip", headers=admin)
    assert (skipped.json()["state"], skipped.json()["skip_reason"]) == (
        "skipped",
        "skipped_by_admin",
    )
    elsewhere = await client.post(
        f"{SUBSCRIPTIONS}/{other['id']}/items/{first}/select", headers=admin
    )
    assert elsewhere.status_code == 404
    assert elsewhere.json()["code"] == "subscription_item_not_found"
    await cycle.settle()
    queued = await client.get(path, params={"state": "queued"}, headers=admin)
    [download] = queued.json()["items"]
    assert download["external_id"] == video_id(1)
    assert download["download_id"] is not None
    both = await client.get(path, params=[("state", "queued"), ("state", "skipped")], headers=admin)
    assert len(both.json()["items"]) == 2
    page = await client.get(path, params={"limit": 2}, headers=admin)
    rest = await client.get(
        path, params={"limit": 2, "cursor": page.json()["next_cursor"]}, headers=admin
    )
    assert len(page.json()["items"]) + len(rest.json()["items"]) == 3
    assert rest.json()["next_cursor"] is None


async def test_a_removed_subscription_leaves_its_downloads(
    client: httpx.AsyncClient, callers: Callers, sessions: Sessions, cycle: Cycle
) -> None:
    created = await subscribe(client, callers.headers["admin"])
    await cycle.settle()
    path = f"{SUBSCRIPTIONS}/{created['id']}"
    removed = await client.delete(path, headers=callers.headers["admin"])
    assert removed.status_code == 204, removed.text
    gone = await client.get(path, headers=callers.headers["admin"])
    assert gone.status_code == 404
    assert gone.json()["code"] == "subscription_not_found"
    async with sessions() as db:
        downloads = list(await db.scalars(select(SourceDownload)))
    assert len(downloads) == 3
    assert {row.subscription_id for row in downloads} == {None}
    listed = await client.get(f"{SOURCES}/downloads", headers=callers.headers["admin"])
    assert len(listed.json()["items"]) == 3
    assert (await audit_actions(sessions))[-1][0] == "source.subscription.deleted"


async def test_non_administrators_see_only_their_own_subscriptions(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    callers: Callers,
    cycle: Cycle,
    grant_users: None,
) -> None:
    """SUB-7, B5-3: another non-administrator gets 404, as for one that does not exist."""
    await create_user("bea", role=UserRole.USER, password_hash=password_hash())
    bea = bearer((await login(client, "bea"))["access_token"])
    admin, anna = callers.headers["admin"], callers.headers["user"]
    annas = await subscribe(client, anna)
    admins = await subscribe(client, admin, name="Admin's")

    def ids(response: httpx.Response) -> list[str]:
        return [item["id"] for item in response.json()["items"]]

    assert ids(await client.get(SUBSCRIPTIONS, headers=anna)) == [annas["id"]]
    assert ids(await client.get(SUBSCRIPTIONS, headers=bea)) == []
    assert ids(await client.get(SUBSCRIPTIONS, headers=admin)) == [admins["id"], annas["id"]]
    item = uuid.uuid4()
    for subscription in (annas, admins):
        for method, suffix, body in (
            ("GET", "", None),
            ("PATCH", "", {"name": "Mine"}),
            ("DELETE", "", None),
            ("POST", "/check", None),
            ("GET", "/items", None),
            ("POST", f"/items/{item}/select", None),
            ("POST", f"/items/{item}/skip", None),
        ):
            response = await client.request(
                method, f"{SUBSCRIPTIONS}/{subscription['id']}{suffix}", json=body, headers=bea
            )
            assert response.status_code == 404, (suffix, response.text)
            assert response.json()["code"] == "subscription_not_found"
    by_admin = await client.patch(
        f"{SUBSCRIPTIONS}/{annas['id']}", json={"enabled": False}, headers=admin
    )
    assert by_admin.status_code == 200, by_admin.text
    assert by_admin.json()["owner"] == annas["owner"]
