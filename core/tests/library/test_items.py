"""Browsing, metadata edits and watch progress (``/api/v1/items``, ``/api/v1/home``)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall.users.models import UserRole
from tests.accounts import UserFactory, bearer, execute, fetch_value, login
from tests.library.catalogue import Catalogue, build


@pytest.fixture
async def catalogue(db_engine: AsyncEngine, media_dir: Path) -> Catalogue:
    return await build(db_engine, media_dir)


async def _select_profile(
    client: httpx.AsyncClient, headers: dict[str, str], name: str | None = None
) -> str:
    profiles = (await client.get("/api/v1/profiles", headers=headers)).json()["items"]
    chosen = next(p for p in profiles if name is None or p["display_name"] == name)
    response = await client.post(
        f"/api/v1/profiles/{chosen['id']}/select", json={}, headers=headers
    )
    assert response.status_code == 200, response.text
    return str(chosen["id"])


async def _titles(client: httpx.AsyncClient, headers: dict[str, str], **params: Any) -> list[str]:
    response = await client.get("/api/v1/items", params=params, headers=headers)
    assert response.status_code == 200, response.text
    return [item["title"] for item in response.json()["items"]]


async def test_browse_filters_and_sorts(
    client: httpx.AsyncClient, viewer: dict[str, str], catalogue: Catalogue
) -> None:
    movies = {"kind": "movie"}
    assert await _titles(client, viewer, **movies) == [
        "100% Home_Video",
        "Bambi",
        "Hook",
        "The Matrix",
    ]
    assert await _titles(client, viewer, **movies, sort="-year") == [
        "100% Home_Video",
        "The Matrix",
        "Hook",
        "Bambi",
    ]
    assert await _titles(client, viewer, **movies, sort="-added_at") == [
        "100% Home_Video",
        "Hook",
        "The Matrix",
        "Bambi",
    ]
    assert await _titles(client, viewer, kind=["movie", "show"], genre="Action") == ["The Matrix"]
    assert await _titles(client, viewer, year=1991) == ["Hook"]
    # LIKE wildcards in the search are literal characters.
    assert await _titles(client, viewer, q="100%") == ["100% Home_Video"]
    assert await _titles(client, viewer, q="%") == ["100% Home_Video"]
    assert await _titles(client, viewer, q="H_ok") == []  # "_" is no wildcard
    assert await _titles(client, viewer, q="MATRIX") == ["The Matrix"]
    assert await _titles(client, viewer, parent_id=str(catalogue.ids["s1"])) == [
        "Episode 1x1",
        "Episode 1x2",
    ]

    # Cursor pages.
    first = (
        await client.get("/api/v1/items", params={"limit": 2, "kind": "movie"}, headers=viewer)
    ).json()
    assert len(first["items"]) == 2
    second = (
        await client.get(
            "/api/v1/items",
            params={"limit": 2, "kind": "movie", "cursor": first["next_cursor"]},
            headers=viewer,
        )
    ).json()
    assert [i["title"] for i in second["items"]] == ["Hook", "The Matrix"]
    assert second["next_cursor"] is None
    bad = await client.get("/api/v1/items", params={"cursor": "nonsense!"}, headers=viewer)
    assert bad.status_code == 400
    assert bad.json()["code"] == "invalid_cursor"
    bad = await client.get("/api/v1/items", params={"sort": "path"}, headers=viewer)
    assert bad.status_code == 422


async def test_tree_and_counts(
    client: httpx.AsyncClient, viewer: dict[str, str], catalogue: Catalogue
) -> None:
    show = (await client.get(f"/api/v1/items/{catalogue.ids['dark']}", headers=viewer)).json()
    assert show["kind"] == "show"
    assert show["child_count"] == 2
    assert show["unwatched_count"] == 3
    assert show["versions"] == []
    seasons = (
        await client.get(f"/api/v1/items/{catalogue.ids['dark']}/children", headers=viewer)
    ).json()
    assert [(s["title"], s["child_count"], s["unwatched_count"]) for s in seasons] == [
        ("Season 1", 2, 2),
        ("Season 2", 1, 1),
    ]
    episodes = (
        await client.get(f"/api/v1/items/{catalogue.ids['s1']}/children", headers=viewer)
    ).json()
    assert [(e["season_number"], e["episode_number"], e["child_count"]) for e in episodes] == [
        (1, 1, None),
        (1, 2, None),
    ]
    assert episodes[0]["show_id"] == str(catalogue.ids["dark"])


async def test_detail_lists_versions_and_paths_only_for_managers(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    admin: dict[str, str],
    catalogue: Catalogue,
) -> None:
    path = f"/api/v1/items/{catalogue.ids['matrix']}"
    movie = (await client.get(path, headers=viewer)).json()
    assert movie["genres"] == ["Action", "Sci-Fi"]
    assert movie["metadata_state"] == "unmatched"
    [version] = movie["versions"]
    assert version["path"] is None
    assert version["file_name"] == "matrix.mkv"
    assert version["video"] == {
        "codec": "hevc",
        "width": 3840,
        "height": 1608,
        "hdr": "hdr10",
        "frame_rate": 23.976,
        "bit_depth": 10,
    }
    assert version["audio"] == [
        {
            "index": 1,
            "codec": "truehd",
            "channels": 8,
            "language": "eng",
            "title": "Atmos",
            "default": True,
        }
    ]
    assert [
        (s["index"], s["codec"], s["forced"], s["text"], s["external"])
        for s in version["subtitles"]
    ] == [
        (2, "subrip", True, True, False),
        (3, "hdmv_pgs_subtitle", False, False, False),
        (None, "subrip", False, True, True),
    ]
    as_admin = (await client.get(path, headers=admin)).json()
    assert as_admin["versions"][0]["path"] == f"{catalogue.root}/matrix.mkv"
    assert (await client.get(f"/api/v1/items/{uuid.uuid4()}", headers=viewer)).status_code == 404


async def test_child_profiles_see_only_what_they_may(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    catalogue: Catalogue,
) -> None:
    await create_user("kid", role=UserRole.CHILD)
    kid = bearer((await login(client, "kid"))["access_token"])
    # A CHILD account must pick a profile first.
    response = await client.get("/api/v1/items", headers=kid)
    assert response.status_code == 409
    assert response.json()["code"] == "profile_required"
    await _select_profile(client, kid)  # max_age_rating 0
    assert await _titles(client, kid, kind="movie") == ["Bambi"]
    # Restricted and unrated items do not exist for it.
    for name in ("matrix", "home", "dark", "e11"):
        response = await client.get(f"/api/v1/items/{catalogue.ids[name]}", headers=kid)
        assert response.status_code == 404, name
        assert response.json()["code"] == "item_not_found"
    response = await client.put(
        f"/api/v1/items/{catalogue.ids['matrix']}/progress",
        json={"position_seconds": 5},
        headers=kid,
    )
    assert response.status_code == 404
    home = (await client.get("/api/v1/home", headers=kid)).json()
    assert [i["title"] for i in home["recently_added"][str(catalogue.library_id)]] == [
        "Kinderlieder",
        "Bambi",
    ]
    # Children and counts leave out what the profile may not see.
    band = (await client.get(f"/api/v1/items/{catalogue.ids['band']}", headers=kid)).json()
    assert band["child_count"] == 1
    albums = (
        await client.get(f"/api/v1/items/{catalogue.ids['band']}/children", headers=kid)
    ).json()
    assert [album["title"] for album in albums] == ["Kinderlieder"]


async def test_a_twelve_profile_sees_the_show_but_not_matrix(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    admin: dict[str, str],
    catalogue: Catalogue,
    db_engine: AsyncEngine,
) -> None:
    anna = await create_user("anna2", role=UserRole.USER)
    response = await client.post(
        f"/api/v1/users/{anna.id}/profiles",
        json={"display_name": "Teen", "is_child": True, "max_age_rating": 12},
        headers=admin,
    )
    assert response.status_code == 201, response.text
    headers = bearer((await login(client, "anna2"))["access_token"])
    await _select_profile(client, headers, "Teen")
    assert await _titles(client, headers, kind=["movie", "show"]) == ["Bambi", "Dark", "Hook"]
    seasons = (
        await client.get(f"/api/v1/items/{catalogue.ids['dark']}/children", headers=headers)
    ).json()
    assert len(seasons) == 2


async def test_editing_metadata(
    client: httpx.AsyncClient,
    admin: dict[str, str],
    viewer: dict[str, str],
    catalogue: Catalogue,
    db_engine: AsyncEngine,
) -> None:
    path = f"/api/v1/items/{catalogue.ids['dark']}"
    # Episode 1x2's own .nfo rates it 18 (Security LIB-2).
    await execute(
        db_engine,
        "UPDATE media_items SET own_age_rating = 18, age_rating = 18 WHERE id = :id",
        id=catalogue.ids["e12"],
    )
    response = await client.patch(
        path,
        json={"title": "Dark (Netflix)", "age_rating": 16, "genres": ["Drama", "Drama"]},
        headers=admin,
    )
    assert response.status_code == 200, response.text
    show = response.json()
    assert show["title"] == "Dark (Netflix)"
    assert show["sort_title"] == "dark (netflix)"
    assert show["metadata_state"] == "manual"
    assert show["genres"] == ["Drama"]
    # The show's rating reaches its seasons and episodes, except an episode
    # whose own rating is higher.
    ratings = await fetch_value(
        db_engine,
        "SELECT array_agg(DISTINCT age_rating) FROM media_items WHERE show_id = :id AND id <> :own",
        id=catalogue.ids["dark"],
        own=catalogue.ids["e12"],
    )
    assert ratings == [16]
    own = "SELECT age_rating FROM media_items WHERE id = :id"
    assert await fetch_value(db_engine, own, id=catalogue.ids["e12"]) == 18
    response = await client.patch(path, json={"age_rating": None}, headers=admin)
    assert response.status_code == 200, response.text
    assert await fetch_value(db_engine, own, id=catalogue.ids["e11"]) is None
    assert await fetch_value(db_engine, own, id=catalogue.ids["e12"]) == 18
    response = await client.patch(path, json={"age_rating": 16}, headers=admin)
    assert response.status_code == 200, response.text
    response = await client.patch(
        f"/api/v1/items/{catalogue.ids['e11']}", json={"age_rating": 0}, headers=admin
    )
    assert response.status_code == 422
    assert response.json()["code"] == "age_rating_inherited"
    for body in (
        {"title": ""},
        {"year": 1700},
        {"age_rating": 30},
        {"path": "/etc"},
        {"title": "a\x00b"},
    ):
        assert (await client.patch(path, json=body, headers=admin)).status_code == 422, body
    assert (await client.patch(path, json={"title": "X"}, headers=viewer)).status_code == 403
    assert (
        await fetch_value(
            db_engine, "SELECT count(*) FROM audit_events WHERE action = 'item.updated'"
        )
        == 3
    )


async def test_watch_progress(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    catalogue: Catalogue,
) -> None:
    movie = catalogue.ids["hook"]  # 8520 s
    path = f"/api/v1/items/{movie}/progress"
    # Progress belongs to a profile.
    response = await client.put(path, json={"position_seconds": 60}, headers=viewer)
    assert response.status_code == 409
    assert response.json()["code"] == "profile_required"
    await _select_profile(client, viewer)

    response = await client.put(path, json={"position_seconds": 600.5}, headers=viewer)
    assert response.status_code == 200, response.text
    assert response.json()["completed"] is False
    assert response.json()["play_count"] == 0
    item = (await client.get(f"/api/v1/items/{movie}", headers=viewer)).json()
    assert item["progress"]["position_seconds"] == 600.5
    home = (await client.get("/api/v1/home", headers=viewer)).json()
    assert [i["title"] for i in home["continue_watching"]] == ["Hook"]

    # An older report from an offline device does not overwrite a newer one.
    old = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    response = await client.put(
        path, json={"position_seconds": 10, "played_at": old}, headers=viewer
    )
    assert response.json()["position_seconds"] == 600.5
    # The last 3 minutes count as watched.
    response = await client.put(path, json={"position_seconds": 8400}, headers=viewer)
    assert response.json()["completed"] is True
    assert response.json()["play_count"] == 1
    response = await client.put(path, json={"position_seconds": 8500}, headers=viewer)
    assert response.json()["play_count"] == 1  # still the same viewing
    home = (await client.get("/api/v1/home", headers=viewer)).json()
    assert home["continue_watching"] == []

    assert (await client.delete(path, headers=viewer)).status_code == 204
    assert (await client.get(f"/api/v1/items/{movie}", headers=viewer)).json()["progress"] is None
    show = catalogue.ids["dark"]
    response = await client.put(
        f"/api/v1/items/{show}/progress", json={"position_seconds": 1}, headers=viewer
    )
    assert response.status_code == 422
    assert response.json()["code"] == "item_not_playable"
    for body in (
        {"position_seconds": -1},
        {"position_seconds": 1, "played_at": "2026-01-01T00:00:00"},
    ):
        assert (await client.put(path, json=body, headers=viewer)).status_code == 422


async def test_watched_shows_and_next_up(
    client: httpx.AsyncClient, viewer: dict[str, str], catalogue: Catalogue
) -> None:
    await _select_profile(client, viewer)
    show = catalogue.ids["dark"]
    response = await client.post(f"/api/v1/items/{catalogue.ids['e11']}/watched", headers=viewer)
    assert response.status_code == 204
    home = (await client.get("/api/v1/home", headers=viewer)).json()
    assert [i["title"] for i in home["next_up"]] == ["Episode 1x2"]
    detail = (await client.get(f"/api/v1/items/{show}", headers=viewer)).json()
    assert detail["unwatched_count"] == 2
    assert await _titles(client, viewer, kind="episode", unwatched="true") == [
        "Episode 1x2",
        "Episode 2x1",
    ]

    assert (
        await client.post(f"/api/v1/items/{catalogue.ids['s1']}/watched", headers=viewer)
    ).status_code == 204
    home = (await client.get("/api/v1/home", headers=viewer)).json()
    assert [i["title"] for i in home["next_up"]] == ["Episode 2x1"]
    assert (await client.post(f"/api/v1/items/{show}/watched", headers=viewer)).status_code == 204
    assert (await client.get(f"/api/v1/items/{show}", headers=viewer)).json()[
        "unwatched_count"
    ] == 0
    assert await _titles(client, viewer, kind="show", unwatched="true") == []
    assert (await client.get("/api/v1/home", headers=viewer)).json()["next_up"] == []
    assert (
        await client.delete(f"/api/v1/items/{show}/progress", headers=viewer)
    ).status_code == 204
    assert (await client.get(f"/api/v1/items/{show}", headers=viewer)).json()[
        "unwatched_count"
    ] == 3
    assert await _titles(client, viewer, kind="show", unwatched="true") == ["Dark"]
