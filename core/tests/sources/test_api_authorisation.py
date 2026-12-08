"""Authorisation of every Source Manager endpoint for every kind of caller.

As in ``tests/users/test_authorisation_matrix.py``: allowed calls are real,
successful requests, so a case fails both when a caller gets in who should
not and when one who should is turned away. ``sources.manage`` is ADMIN and
SUPERADMIN (DJ-4), ``sources.configure`` SUPERADMIN only (S9-4); CHILD and
USER accounts have neither, and an active child profile blocks both.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from framehall.db.ids import uuid7
from framehall.db.session import create_sessionmaker
from framehall.profiles.models import Profile
from framehall.sources.downloads.model import DownloadState
from framehall.sources.subscriptions.model import (
    ImportMode,
    ItemOrder,
    ItemState,
    SubscriptionKind,
)
from framehall.sources.tables import (
    SourceDownload,
    SourceSubscription,
    SourceSubscriptionItem,
    item_key,
    target_key,
)
from framehall.users.models import UserRole
from tests.accounts import UserFactory, bearer, login
from tests.accounts import clean_state as clean_state
from tests.accounts import create_user as create_user
from tests.sources.api_support import (
    CALLERS,
    SOURCES,
    Downloader,
    Sessions,
    enable,
    finished_lookup,
    password_hash,
    url_lookup,
)
from tests.sources.api_support import app as app
from tests.sources.api_support import downloader as downloader
from tests.sources.api_support import import_library as import_library
from tests.sources.api_support import media_dir as media_dir
from tests.sources.api_support import sessions as sessions
from tests.sources.api_support import settings as settings
from tests.sources.api_support import sources_config as sources_config
from tests.sources.conftest import FakeResolver
from tests.sources.download_env import FILM_URL

ROLES = ("anonymous", "child", "user", "admin", "superadmin")
MANAGERS = (401, 403, 403, 200, 200)
MANAGERS_ACCEPTED = (401, 403, 403, 202, 202)
CONFIGURATORS = (401, 403, 403, 403, 200)


@dataclass(frozen=True)
class Case:
    method: str
    path: str
    # Expected status for anonymous, child, user, admin, superadmin callers.
    expected: tuple[int, int, int, int, int]
    body: dict[str, Any] | None = field(default=None)

    @property
    def id(self) -> str:
        return f"{self.method} {self.path}"


# {lookup} is a finished URL lookup of the admin; {queued}, {paused} and
# {cancelled} are downloads in those states; {subscription_id} is a saved
# search of the admin and {item_id} one of its items.
MATRIX = (
    Case("GET", "/api/v1/sources/providers", MANAGERS),
    Case("GET", "/api/v1/sources/providers/{provider_id}", MANAGERS),
    Case(
        "PUT",
        "/api/v1/sources/providers/{provider_id}/config",
        CONFIGURATORS,
        body={"server_country": "DE"},
    ),
    Case("POST", "/api/v1/sources/providers/{provider_id}/enable", CONFIGURATORS),
    Case("POST", "/api/v1/sources/providers/{provider_id}/disable", CONFIGURATORS),
    Case(
        "POST",
        "/api/v1/sources/providers/{provider_id}/private-copy",
        CONFIGURATORS,
        body={"private_use": True},
    ),
    Case("DELETE", "/api/v1/sources/providers/{provider_id}/private-copy", CONFIGURATORS),
    Case("POST", "/api/v1/sources/providers/{provider_id}/test", MANAGERS_ACCEPTED),
    Case("POST", "/api/v1/sources/providers/{provider_id}/refresh", MANAGERS_ACCEPTED),
    Case(
        "POST", "/api/v1/sources/lookups", MANAGERS_ACCEPTED, body={"kind": "url", "url": FILM_URL}
    ),
    Case("GET", "/api/v1/sources/tasks/{task_id}", MANAGERS),
    Case("GET", "/api/v1/sources/destinations", MANAGERS),
    Case("GET", "/api/v1/sources/downloads", MANAGERS),
    Case(
        "POST",
        "/api/v1/sources/downloads",
        (401, 403, 403, 201, 201),
        body={"task_id": "{lookup}", "external_id": FILM_URL, "rights_basis": "rights_holder"},
    ),
    Case("GET", "/api/v1/sources/downloads/{download_id}", MANAGERS),
    Case("POST", "/api/v1/sources/downloads/{download_id}/pause", MANAGERS),
    Case("POST", "/api/v1/sources/downloads/{paused}/resume", MANAGERS),
    Case("POST", "/api/v1/sources/downloads/{download_id}/cancel", MANAGERS),
    Case("POST", "/api/v1/sources/downloads/{cancelled}/retry", MANAGERS),
    Case("GET", "/api/v1/sources/subscriptions", MANAGERS),
    Case(
        "POST",
        "/api/v1/sources/subscriptions",
        (401, 403, 403, 201, 201),
        body={
            "provider_id": "mediathekview",
            "kind": "search",
            "query": {"series": "Tatort"},
            "name": "Tatort",
            "import_mode": "selected",
        },
    ),
    Case("GET", "/api/v1/sources/subscriptions/{subscription_id}", MANAGERS),
    Case(
        "PATCH", "/api/v1/sources/subscriptions/{subscription_id}", MANAGERS, body={"name": "New"}
    ),
    Case("DELETE", "/api/v1/sources/subscriptions/{subscription_id}", (401, 403, 403, 204, 204)),
    Case("POST", "/api/v1/sources/subscriptions/{subscription_id}/check", MANAGERS_ACCEPTED),
    Case("GET", "/api/v1/sources/subscriptions/{subscription_id}/items", MANAGERS),
    Case(
        "POST",
        "/api/v1/sources/subscriptions/{subscription_id}/items/{item_id}/select",
        MANAGERS,
    ),
    Case("POST", "/api/v1/sources/subscriptions/{subscription_id}/items/{item_id}/skip", MANAGERS),
)


def _operations(app: FastAPI) -> set[tuple[str, str]]:
    paths: dict[str, dict[str, Any]] = app.openapi()["paths"]
    return {
        (method.upper(), path)
        for path, operations in paths.items()
        for method in operations
        if method in {"get", "post", "put", "patch", "delete"} and path.startswith(SOURCES)
    }


def _templates(case: Case) -> tuple[str, str]:
    """The case's path with every placeholder named as in the OpenAPI document."""
    path = case.path.replace("{paused}", "{download_id}").replace("{cancelled}", "{download_id}")
    return case.method, path


def test_every_source_manager_endpoint_is_covered(app: FastAPI) -> None:
    operations = _operations(app)
    covered = {_templates(case) for case in MATRIX}
    assert sorted(operations - covered) == [], "add these endpoints to MATRIX"
    assert sorted(covered - operations) == [], "these cases match no endpoint"


async def _subscription(sessions: Sessions, owner: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """A saved search of ``owner`` with one listed item."""
    async with sessions() as db:
        row = SourceSubscription(
            id=uuid7(),
            provider_id="mediathekview",
            kind=SubscriptionKind.SEARCH,
            search={"series": "Tatort"},
            name="Tatort",
            import_mode=ImportMode.SELECTED,
            item_order=ItemOrder.LISTING,
            interval_minutes=360,
            max_entries=1000,
            filename_template="{title}",
            enabled=True,
            user_id=owner,
        )
        db.add(row)
        await db.flush()
        film = "0123456789abcdef0123456789abcdef"
        item = SourceSubscriptionItem(
            id=uuid7(),
            subscription_id=row.id,
            external_id=film,
            item_key=item_key(film),
            url="https://www.ardmediathek.de/video/tatort/folge1",
            first_check=1,
            state=ItemState.SEEN,
        )
        db.add(item)
        await db.commit()
        return row.id, item.id


async def _download(sessions: Sessions, state: DownloadState, number: int) -> uuid.UUID:
    external_id = f"https://videos.example.com/films/{number}.mp4"
    root = "/srv/framehall/downloads"
    async with sessions() as db:
        row = SourceDownload(
            id=uuid7(),
            provider_id="direct-url",
            external_id=external_id,
            title=f"Film {number}",
            destination_root=root,
            target_key=target_key("direct-url", external_id, root),
            target_stem=f"Film {number}",
            state=state,
            finished_at=datetime.now(UTC) if state is DownloadState.CANCELLED else None,
        )
        db.add(row)
        await db.commit()
        return row.id


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("case", MATRIX, ids=lambda case: case.id)
async def test_authorisation_matrix(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    sessions: Sessions,
    resolver: FakeResolver,
    downloader: Downloader,
    import_library: uuid.UUID,
    case: Case,
    role: str,
) -> None:
    await enable(sessions, resolver, "direct-url", "mediathekview")
    accounts = {}
    for caller, (username, user_role) in CALLERS.items():
        accounts[caller] = await create_user(
            username, role=user_role, password_hash=password_hash()
        )
    admin = bearer((await login(client, "adam"))["access_token"])
    lookup = await finished_lookup(client, admin, downloader)
    other = await url_lookup(client, admin)
    queued = await _download(sessions, DownloadState.QUEUED, 1)
    paused = await _download(sessions, DownloadState.PAUSED, 2)
    cancelled = await _download(sessions, DownloadState.CANCELLED, 3)
    subscription_id, item_id = await _subscription(sessions, accounts["admin"].id)
    if "private-copy" in case.path:
        root = bearer((await login(client, "root"))["access_token"])
        response = await client.put(
            f"{SOURCES}/providers/mediathekview/config",
            json={"server_country": "DE"},
            headers=root,
        )
        assert response.status_code == 200, response.text
        if case.method == "DELETE":
            confirm = f"{SOURCES}/providers/mediathekview/private-copy"
            await client.post(confirm, json={"private_use": True}, headers=root)

    headers: dict[str, str] = {}
    if role != "anonymous":
        headers = bearer((await login(client, CALLERS[role][0]))["access_token"])
    provider_id = "mediathekview"
    if case.path.endswith(("/test", "/enable", "/disable")):
        provider_id = "direct-url"
    path = case.path.format(
        provider_id=provider_id,
        task_id=other["id"],
        download_id=queued,
        paused=paused,
        cancelled=cancelled,
        subscription_id=subscription_id,
        item_id=item_id,
    )
    body = case.body
    if body is not None and body.get("task_id") == "{lookup}":
        body = {**body, "task_id": lookup["id"]}
    response = await client.request(case.method, path, json=body, headers=headers)

    expected = case.expected[ROLES.index(role)]
    assert response.status_code == expected, response.text
    if expected == 401:
        assert response.json()["code"] == "not_authenticated"
    if expected == 403:
        assert response.json()["code"] == "permission_denied"


async def test_nothing_is_allowed_while_a_child_profile_is_active(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    sessions: Sessions,
    db_engine: Any,
) -> None:
    """AZ-4: an administrator's device with a child profile selected."""
    root = await create_user("root", role=UserRole.SUPERADMIN, password_hash=password_hash())
    async with create_sessionmaker(db_engine)() as db:
        kids = Profile(
            id=uuid7(), user_id=root.id, display_name="Kids", is_child=True, max_age_rating=6
        )
        db.add(kids)
        await db.commit()
    headers = bearer((await login(client, "root"))["access_token"])
    selected = await client.post(f"/api/v1/profiles/{kids.id}/select", json={}, headers=headers)
    assert selected.status_code == 200, selected.text
    for case in MATRIX:
        path = case.path.format(
            provider_id="mediathekview",
            task_id=uuid.uuid4(),
            download_id=uuid.uuid4(),
            paused=uuid.uuid4(),
            cancelled=uuid.uuid4(),
            subscription_id=uuid.uuid4(),
            item_id=uuid.uuid4(),
        )
        body = case.body
        if body is not None and body.get("task_id") == "{lookup}":
            body = {**body, "task_id": str(uuid.uuid4())}
        response = await client.request(case.method, path, json=body, headers=headers)
        assert response.status_code == 403, (case.id, response.text)
        assert response.json()["code"] == "child_profile_active", case.id
