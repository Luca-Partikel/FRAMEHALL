"""Watchlists (``/api/v1/watchlist``) and the featured row of Home."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall.events.bus import Audience, Event
from framehall.library import watchlist
from framehall.users.models import UserRole
from tests.accounts import UserFactory, bearer, execute, login
from tests.library.catalogue import Catalogue, build


@pytest.fixture
async def catalogue(db_engine: AsyncEngine, media_dir: Path) -> Catalogue:
    return await build(db_engine, media_dir)


async def _select_profile(
    client: httpx.AsyncClient, headers: dict[str, str], name: str | None = None
) -> uuid.UUID:
    profiles = (await client.get("/api/v1/profiles", headers=headers)).json()["items"]
    chosen = next(p for p in profiles if name is None or p["display_name"] == name)
    response = await client.post(
        f"/api/v1/profiles/{chosen['id']}/select", json={}, headers=headers
    )
    assert response.status_code == 200, response.text
    return uuid.UUID(chosen["id"])


async def _listed(client: httpx.AsyncClient, headers: dict[str, str], **params: Any) -> list[str]:
    response = await client.get("/api/v1/watchlist", params=params, headers=headers)
    assert response.status_code == 200, response.text
    return [item["title"] for item in response.json()["items"]]


async def test_a_profile_keeps_its_own_watchlist(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    admin: dict[str, str],
    catalogue: Catalogue,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anna = await create_user("anna", role=UserRole.USER)
    viewer = bearer((await login(client, "anna"))["access_token"])
    sent: list[Event] = []
    monkeypatch.setattr(watchlist, "publish_after_commit", lambda _, event: sent.append(event))

    def path(name: str) -> str:
        return f"/api/v1/watchlist/{catalogue.ids[name]}"

    # A watchlist belongs to a profile.
    assert await _listed(client, viewer) == []
    response = await client.put(path("matrix"), headers=viewer)
    assert response.status_code == 409
    assert response.json()["code"] == "profile_required"
    profile_id = await _select_profile(client, viewer)

    for name in ("matrix", "hook", "dark", "hook"):  # adding again keeps its place
        assert (await client.put(path(name), headers=viewer)).status_code == 204, name
    assert await _listed(client, viewer) == ["Dark", "Hook", "The Matrix"]
    assert [(event.data["item_id"], event.data["on_watchlist"]) for event in sent] == [
        (catalogue.ids[name], True) for name in ("matrix", "hook", "dark")
    ]
    # Only the sockets where this profile is active hear of it, and only while it may see it.
    assert sent[0].audience == Audience.for_profile(anna.id, profile_id, 16)
    response = await client.put(path("e11"), headers=viewer)
    assert response.status_code == 422
    assert response.json()["code"] == "item_not_listable"
    response = await client.put(f"/api/v1/watchlist/{uuid.uuid4()}", headers=viewer)
    assert response.status_code == 404

    # Pages, newest first.
    first = (await client.get("/api/v1/watchlist", params={"limit": 2}, headers=viewer)).json()
    assert [item["title"] for item in first["items"]] == ["Dark", "Hook"]
    assert all(item["on_watchlist"] for item in first["items"])
    assert await _listed(client, viewer, limit=2, cursor=first["next_cursor"]) == ["The Matrix"]
    response = await client.get("/api/v1/watchlist", params={"cursor": "x"}, headers=viewer)
    assert response.status_code == 400

    # Items and details say whether they are on the list.
    detail = (await client.get(f"/api/v1/items/{catalogue.ids['matrix']}", headers=viewer)).json()
    assert detail["on_watchlist"] is True
    movies = (await client.get("/api/v1/items", params={"kind": "movie"}, headers=viewer)).json()
    assert {item["title"]: item["on_watchlist"] for item in movies["items"]} == {
        "100% Home_Video": False,
        "Bambi": False,
        "Hook": True,
        "The Matrix": True,
    }

    sent.clear()
    for _ in range(2):  # also 204 when it was not on the list
        assert (await client.delete(path("matrix"), headers=viewer)).status_code == 204
    assert [event.data["on_watchlist"] for event in sent] == [False]
    assert await _listed(client, viewer) == ["Dark", "Hook"]

    # Another profile of the same account has its own list, within its own limit.
    response = await client.post(
        f"/api/v1/users/{anna.id}/profiles",
        json={"display_name": "Teen", "is_child": True, "max_age_rating": 12},
        headers=admin,
    )
    assert response.status_code == 201, response.text
    await _select_profile(client, viewer, "Teen")
    assert await _listed(client, viewer) == []
    assert (await client.put(path("matrix"), headers=viewer)).status_code == 404
    assert (await client.put(path("bambi"), headers=viewer)).status_code == 204
    assert await _listed(client, viewer) == ["Bambi"]
    response = await client.post(f"/api/v1/profiles/{profile_id}/select", json={}, headers=viewer)
    assert response.status_code == 200, response.text
    assert await _listed(client, viewer) == ["Dark", "Hook"]


async def test_entries_hidden_by_a_stricter_limit_stay_hidden(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    admin: dict[str, str],
    catalogue: Catalogue,
) -> None:
    await create_user("anna", role=UserRole.USER)
    viewer = bearer((await login(client, "anna"))["access_token"])
    profile_id = await _select_profile(client, viewer)
    for name in ("matrix", "bambi"):
        response = await client.put(f"/api/v1/watchlist/{catalogue.ids[name]}", headers=viewer)
        assert response.status_code == 204
    response = await client.patch(
        f"/api/v1/profiles/{profile_id}", json={"max_age_rating": 12}, headers=admin
    )
    assert response.status_code == 200, response.text
    viewer = bearer((await login(client, "anna"))["access_token"])
    await _select_profile(client, viewer)
    assert await _listed(client, viewer) == ["Bambi"]
    response = await client.delete(f"/api/v1/watchlist/{catalogue.ids['matrix']}", headers=viewer)
    assert response.status_code == 404


async def test_home_features_new_listed_and_continued_titles(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    catalogue: Catalogue,
    db_engine: AsyncEngine,
) -> None:
    await create_user("anna", role=UserRole.USER)
    viewer = bearer((await login(client, "anna"))["access_token"])

    async def featured() -> list[tuple[str, str]]:
        response = await client.get("/api/v1/home", headers=viewer)
        assert response.status_code == 200, response.text
        return [(item["title"], item["reason"]) for item in response.json()["featured"]]

    # Without a profile: new titles and picks only, movies and shows only.
    before = await featured()
    assert {reason for _, reason in before} == {"pick"}
    assert {title for title, _ in before} == {
        "100% Home_Video",
        "Bambi",
        "Dark",
        "Hook",
        "The Matrix",
    }
    assert await featured() == before  # the same all day

    await _select_profile(client, viewer)
    await execute(
        db_engine,
        "UPDATE media_items SET created_at = now() WHERE id = :id",
        id=catalogue.ids["hook"],
    )
    response = await client.put(f"/api/v1/watchlist/{catalogue.ids['matrix']}", headers=viewer)
    assert response.status_code == 204
    response = await client.post(f"/api/v1/items/{catalogue.ids['e11']}/watched", headers=viewer)
    assert response.status_code == 204
    found = await featured()
    assert found[:3] == [("Hook", "new"), ("The Matrix", "watchlist"), ("Dark", "next_up")]
    assert sorted(found[3:]) == [("100% Home_Video", "pick"), ("Bambi", "pick")]
    response = await client.get("/api/v1/home", headers=viewer)
    matrix = response.json()["featured"][1]
    assert matrix["genres"] == ["Action", "Sci-Fi"]
    assert matrix["on_watchlist"] is True
    assert "overview" in matrix

    # A film being watched is featured to resume it; a finished one is not featured.
    response = await client.put(
        f"/api/v1/items/{catalogue.ids['bambi']}/progress",
        json={"position_seconds": 600},
        headers=viewer,
    )
    assert response.status_code == 200
    response = await client.post(f"/api/v1/items/{catalogue.ids['hook']}/watched", headers=viewer)
    assert response.status_code == 204
    found = await featured()
    assert ("Bambi", "resume") in found
    assert "Hook" not in [title for title, _ in found]


async def test_children_are_featured_only_what_they_may_see(
    client: httpx.AsyncClient, create_user: UserFactory, catalogue: Catalogue
) -> None:
    await create_user("kid", role=UserRole.CHILD)
    kid = bearer((await login(client, "kid"))["access_token"])
    await _select_profile(client, kid)  # max_age_rating 0
    home = (await client.get("/api/v1/home", headers=kid)).json()
    assert [(item["title"], item["reason"]) for item in home["featured"]] == [("Bambi", "pick")]
