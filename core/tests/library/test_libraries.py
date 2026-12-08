"""Library API (``/api/v1/libraries``), WP-B9."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall.db.session import create_sessionmaker
from framehall.jobs.models import JobState
from framehall.library.jobs import SCAN
from framehall.library.models import ItemKind, Library, MediaItem
from tests.accounts import PASSWORD, execute, fetch_value
from tests.library.catalogue import build


async def _create(
    client: httpx.AsyncClient, headers: dict[str, str], **body: Any
) -> httpx.Response:
    return await client.post("/api/v1/libraries", json=body, headers=headers)


async def test_create_list_get_and_change_a_library(
    client: httpx.AsyncClient,
    admin: dict[str, str],
    viewer: dict[str, str],
    media_dir: Path,
    db_engine: AsyncEngine,
) -> None:
    (media_dir / "Filme").mkdir()
    (media_dir / "Filme 4K").mkdir()
    response = await _create(
        client,
        admin,
        name="  Filme ",
        kind="movies",
        language="de",
        roots=[str(media_dir / "Filme")],
    )
    assert response.status_code == 201, response.text
    library = response.json()
    assert library["name"] == "Filme"
    assert library["kind"] == "movies"
    assert library["language"] == "de"
    assert library["roots"] == [str(media_dir / "Filme")]
    assert library["item_count"] == 0
    # A first scan is queued at once.
    assert library["scan"]["state"] == "queued"
    job_id = library["scan"]["job_id"]
    assert await fetch_value(db_engine, "SELECT type FROM jobs WHERE id = :id", id=job_id) == (
        SCAN.name
    )

    # Administrators see server folders, others do not.
    listed = (await client.get("/api/v1/libraries", headers=viewer)).json()
    assert [entry["id"] for entry in listed] == [library["id"]]
    assert listed[0]["roots"] is None
    single = (await client.get(f"/api/v1/libraries/{library['id']}", headers=viewer)).json()
    assert single["roots"] is None
    assert single["scan"]["state"] == "queued"

    response = await client.patch(
        f"/api/v1/libraries/{library['id']}",
        json={
            "name": "Spielfilme",
            "roots": [str(media_dir / "Filme"), str(media_dir / "Filme 4K")],
        },
        headers=admin,
    )
    assert response.status_code == 200, response.text
    changed = response.json()
    assert changed["name"] == "Spielfilme"
    assert changed["language"] == "de"
    assert changed["roots"] == [str(media_dir / "Filme"), str(media_dir / "Filme 4K")]
    assert changed["updated_at"] > library["updated_at"]
    # The waiting scan is reused, not doubled.
    assert changed["scan"]["job_id"] == job_id
    assert await fetch_value(db_engine, "SELECT count(*) FROM jobs") == 1

    actions = await fetch_value(
        db_engine,
        "SELECT string_agg(action, ',' ORDER BY created_at) FROM audit_events "
        "WHERE target_type = 'library'",
    )
    assert actions == "library.created,library.updated"


async def test_names_are_unique_ignoring_case(
    client: httpx.AsyncClient, admin: dict[str, str], media_dir: Path
) -> None:
    for name in ("a", "b", "c"):
        (media_dir / name).mkdir()
    assert (
        await _create(client, admin, name="Filme", kind="movies", roots=[str(media_dir / "a")])
    ).status_code == 201
    response = await _create(
        client, admin, name="FILME", kind="movies", roots=[str(media_dir / "b")]
    )
    assert response.status_code == 409
    assert response.json()["code"] == "library_name_taken"
    other = await _create(client, admin, name="Serien", kind="shows", roots=[str(media_dir / "c")])
    response = await client.patch(
        f"/api/v1/libraries/{other.json()['id']}", json={"name": "filme"}, headers=admin
    )
    assert response.status_code == 409
    assert response.json()["code"] == "library_name_taken"


async def test_roots_never_overlap(
    client: httpx.AsyncClient, admin: dict[str, str], media_dir: Path
) -> None:
    (media_dir / "Filme" / "Action").mkdir(parents=True)
    (media_dir / "Serien").mkdir()
    first = await _create(
        client, admin, name="Filme", kind="movies", roots=[str(media_dir / "Filme")]
    )
    assert first.status_code == 201
    for roots in (
        [str(media_dir / "Filme")],  # the same folder
        [str(media_dir / "Filme" / "Action")],  # inside it
        [str(media_dir)],  # around it
        [str(media_dir / "Serien"), str(media_dir / "Serien")[:-1] + "n/."],  # itself twice
    ):
        response = await _create(client, admin, name="Andere", kind="movies", roots=roots)
        if roots[0].endswith("Serien"):
            # The same folder twice in one request is just one root.
            assert response.status_code == 201, response.text
            assert response.json()["roots"] == [str(media_dir / "Serien")]
            await client.delete(f"/api/v1/libraries/{response.json()['id']}", headers=admin)
            continue
        assert response.status_code == 409, roots
        assert response.json()["code"] == "library_root_in_use"
    # Overlapping folders within one request.
    response = await _create(
        client,
        admin,
        name="Doppelt",
        kind="videos",
        roots=[str(media_dir / "Serien"), str(media_dir)],
    )
    assert response.status_code == 409
    # A library may keep its own roots when it changes them.
    response = await client.patch(
        f"/api/v1/libraries/{first.json()['id']}",
        json={"roots": [str(media_dir / "Filme" / "Action")]},
        headers=admin,
    )
    assert response.status_code == 200, response.text


async def test_invalid_roots_and_bodies(
    client: httpx.AsyncClient, admin: dict[str, str], media_dir: Path, tmp_path: Path
) -> None:
    (tmp_path / "elsewhere").mkdir()
    for roots in ([str(tmp_path / "elsewhere")], [str(media_dir / "missing")], ["/etc"]):
        response = await _create(client, admin, name="X", kind="movies", roots=roots)
        assert response.status_code == 422
        assert response.json()["code"] == "invalid_library_root"
    for body in (
        {"name": "X", "kind": "movies", "roots": []},
        {"name": "", "kind": "movies", "roots": [str(media_dir)]},
        {"name": "X", "kind": "podcasts", "roots": [str(media_dir)]},
        {"name": "X\u0007Y", "kind": "movies", "roots": [str(media_dir)]},
        {"name": "X", "kind": "movies", "roots": [str(media_dir)], "language": "deutsch!"},
        {"name": "X", "kind": "movies", "roots": [str(media_dir)], "extra": True},
    ):
        response = await client.post("/api/v1/libraries", json=body, headers=admin)
        assert response.status_code == 422, body
    assert (await client.get("/api/v1/libraries", headers=admin)).json() == []


async def test_removing_a_root_removes_its_items_but_never_files(
    client: httpx.AsyncClient, admin: dict[str, str], media_dir: Path, db_engine: AsyncEngine
) -> None:
    for name in ("a", "b"):
        (media_dir / name).mkdir()
        (media_dir / name / "Film (2020).mkv").write_bytes(b"x")
    library = (
        await _create(
            client,
            admin,
            name="Filme",
            kind="movies",
            roots=[str(media_dir / "a"), str(media_dir / "b")],
        )
    ).json()
    library_id = uuid.UUID(library["id"])
    root_ids = {
        path: root_id
        for root_id, path in (
            await _rows(
                db_engine,
                "SELECT id, path FROM library_roots WHERE library_id = :id",
                id=library_id,
            )
        )
    }
    await _add_movie(db_engine, library_id, root_ids[str(media_dir / "a")], "Alpha")
    await _add_movie(db_engine, library_id, root_ids[str(media_dir / "b")], "Beta")
    assert (await client.get(f"/api/v1/libraries/{library_id}", headers=admin)).json()[
        "item_count"
    ] == 2

    # Removing a root deletes like a library delete: it needs a recent password (LIB-4).
    await execute(
        db_engine, "UPDATE auth_sessions SET password_verified_at = now() - interval '11 minutes'"
    )
    path = f"/api/v1/libraries/{library_id}"
    response = await client.patch(path, json={"roots": [str(media_dir / "a")]}, headers=admin)
    assert (response.status_code, response.json()["code"]) == (403, "reauthentication_required")
    # Adding a root and renaming need none.
    (media_dir / "c").mkdir()
    roots = [str(media_dir / name) for name in ("a", "b", "c")]
    response = await client.patch(path, json={"roots": roots, "name": "Kino"}, headers=admin)
    assert response.status_code == 200, response.text
    assert await fetch_value(db_engine, "SELECT count(*) FROM media_items") == 2

    response = await client.post(
        "/api/v1/auth/reauthenticate", json={"password": PASSWORD}, headers=admin
    )
    assert response.status_code == 204
    response = await client.patch(path, json={"roots": [str(media_dir / "a")]}, headers=admin)
    assert response.status_code == 200, response.text
    assert response.json()["item_count"] == 1
    titles = await fetch_value(db_engine, "SELECT string_agg(title, ',') FROM media_items")
    assert titles == "Alpha"
    assert (media_dir / "b" / "Film (2020).mkv").exists()


async def test_deleting_needs_a_recent_password_and_keeps_files(
    client: httpx.AsyncClient, admin: dict[str, str], media_dir: Path, db_engine: AsyncEngine
) -> None:
    (media_dir / "Filme").mkdir()
    (media_dir / "Filme" / "Film.mkv").write_bytes(b"x")
    library = (
        await _create(client, admin, name="Filme", kind="movies", roots=[str(media_dir / "Filme")])
    ).json()
    await execute(
        db_engine, "UPDATE auth_sessions SET password_verified_at = now() - interval '11 minutes'"
    )
    path = f"/api/v1/libraries/{library['id']}"
    response = await client.delete(path, headers=admin)
    assert response.status_code == 403
    assert response.json()["code"] == "reauthentication_required"

    response = await client.post(
        "/api/v1/auth/reauthenticate", json={"password": PASSWORD}, headers=admin
    )
    assert response.status_code == 204
    response = await client.delete(path, headers=admin)
    assert response.status_code == 204
    assert (await client.get(path, headers=admin)).status_code == 404
    assert (media_dir / "Filme" / "Film.mkv").exists()
    # The queued scan is cancelled with it.
    state = await fetch_value(
        db_engine, "SELECT state FROM jobs WHERE id = :id", id=library["scan"]["job_id"]
    )
    assert state == JobState.CANCELLED.value
    assert await fetch_value(db_engine, "SELECT count(*) FROM library_roots") == 0


async def test_empty_roots_are_shown_and_their_entries_removed_on_request(
    client: httpx.AsyncClient,
    admin: dict[str, str],
    viewer: dict[str, str],
    media_dir: Path,
    db_engine: AsyncEngine,
) -> None:
    catalogue = await build(db_engine, media_dir)
    path = f"/api/v1/libraries/{catalogue.library_id}"
    assert (await client.get(path, headers=admin)).json()["root_problems"] == []

    # The last scan found the root empty: administrators see it with its entries.
    await execute(db_engine, "UPDATE library_roots SET problem = 'empty'")
    items = await fetch_value(db_engine, "SELECT count(DISTINCT item_id) FROM media_versions")
    assert items > 4
    problems = [{"path": catalogue.root, "problem": "empty", "items": items}]
    assert (await client.get(path, headers=admin)).json()["root_problems"] == problems
    listed = (await client.get("/api/v1/libraries", headers=admin)).json()
    assert listed[0]["root_problems"] == problems
    assert (await client.get(path, headers=viewer)).json()["root_problems"] is None
    listed = (await client.get("/api/v1/libraries", headers=viewer)).json()
    assert listed[0]["root_problems"] is None

    removal = f"{path}/remove-empty-roots"
    body = {"roots": [catalogue.root]}
    await execute(
        db_engine, "UPDATE auth_sessions SET password_verified_at = now() - interval '11 minutes'"
    )
    response = await client.post(removal, json=body, headers=admin)
    assert (response.status_code, response.json()["code"]) == (403, "reauthentication_required")
    response = await client.post(
        "/api/v1/auth/reauthenticate", json={"password": PASSWORD}, headers=admin
    )
    assert response.status_code == 204

    # A folder inside the root, or one of no library, is not a root of this library.
    for roots in ([str(media_dir / "Andere")], [catalogue.root, "/nowhere"]):
        response = await client.post(removal, json={"roots": roots}, headers=admin)
        assert (response.status_code, response.json()["code"]) == (422, "not_a_library_root")
    invalid_bodies: list[dict[str, Any]] = [
        {"roots": []},
        {"roots": [catalogue.root], "now": True},
        {},
    ]
    for invalid in invalid_bodies:
        response = await client.post(removal, json=invalid, headers=admin)
        assert response.status_code == 422
    response = await client.post(
        f"/api/v1/libraries/{uuid.uuid4()}/remove-empty-roots", json=body, headers=admin
    )
    assert (response.status_code, response.json()["code"]) == (404, "library_not_found")
    assert (
        await fetch_value(
            db_engine, "SELECT count(*) FROM library_roots WHERE remove_if_empty_job_id IS NOT NULL"
        )
        == 0
    )

    response = await client.post(removal, json={"roots": [catalogue.root] * 2}, headers=admin)
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    marked = await fetch_value(
        db_engine,
        "SELECT string_agg(path || '=' || remove_if_empty_job_id, ',') FROM library_roots "
        "WHERE remove_if_empty_job_id IS NOT NULL",
    )
    assert marked == f"{catalogue.root}={job_id}"
    assert await fetch_value(db_engine, "SELECT type FROM jobs WHERE id = :id", id=job_id) == (
        SCAN.name
    )
    single = (await client.get(path, headers=admin)).json()
    assert single["scan"] == {**single["scan"], "state": "queued", "job_id": job_id}
    # A second request shares the scan.
    again = await client.post(removal, json=body, headers=admin)
    assert again.json()["job_id"] == job_id
    details = await fetch_value(
        db_engine,
        "SELECT details FROM audit_events WHERE action = 'library.empty_roots_removal' "
        "ORDER BY created_at LIMIT 1",
    )
    assert details == {"roots": [catalogue.root]}


async def test_scan_requests_share_one_job(
    client: httpx.AsyncClient, admin: dict[str, str], media_dir: Path, db_engine: AsyncEngine
) -> None:
    library = (
        await _create(client, admin, name="Filme", kind="movies", roots=[str(media_dir)])
    ).json()
    first = await client.post(f"/api/v1/libraries/{library['id']}/scan", headers=admin)
    second = await client.post(f"/api/v1/libraries/{library['id']}/scan?full=true", headers=admin)
    assert first.status_code == second.status_code == 202
    assert first.json()["job_id"] == second.json()["job_id"] == library["scan"]["job_id"]
    unknown = await client.post(f"/api/v1/libraries/{uuid.uuid4()}/scan", headers=admin)
    assert unknown.status_code == 404
    assert unknown.json()["code"] == "library_not_found"

    # A scan job that ended without updating the library (a crash) is not shown as queued.
    await execute(db_engine, "UPDATE jobs SET state = 'failed', finished_at = now()")
    single = (await client.get(f"/api/v1/libraries/{library['id']}", headers=admin)).json()
    assert single["scan"]["state"] == "failed"


async def test_a_cancelled_scan_is_not_shown_as_queued(
    client: httpx.AsyncClient, admin: dict[str, str], media_dir: Path
) -> None:
    library = (
        await _create(client, admin, name="Filme", kind="movies", roots=[str(media_dir)])
    ).json()
    job_id = library["scan"]["job_id"]
    cancelled = await client.post(f"/api/v1/jobs/{job_id}/cancel", headers=admin)
    assert cancelled.json()["state"] == "cancelled"
    single = (await client.get(f"/api/v1/libraries/{library['id']}", headers=admin)).json()
    assert single["scan"]["state"] == "idle"
    # The next request starts a new scan.
    again = await client.post(f"/api/v1/libraries/{library['id']}/scan", headers=admin)
    assert again.status_code == 202
    assert again.json()["job_id"] != job_id
    single = (await client.get(f"/api/v1/libraries/{library['id']}", headers=admin)).json()
    assert single["scan"]["state"] == "queued"


async def test_folder_picker_endpoint(
    client: httpx.AsyncClient, admin: dict[str, str], viewer: dict[str, str], media_dir: Path
) -> None:
    (media_dir / "Filme").mkdir()
    top = (await client.get("/api/v1/libraries/folders", headers=admin)).json()
    assert top == {
        "path": None,
        "parent": None,
        "folders": [{"name": str(media_dir), "path": str(media_dir)}],
        "next_cursor": None,
    }
    inside = (
        await client.get(
            "/api/v1/libraries/folders", params={"path": str(media_dir)}, headers=admin
        )
    ).json()
    assert inside["folders"] == [{"name": "Filme", "path": str(media_dir / "Filme")}]
    outside = await client.get("/api/v1/libraries/folders", params={"path": "/etc"}, headers=admin)
    missing = await client.get(
        "/api/v1/libraries/folders", params={"path": str(media_dir / "x")}, headers=admin
    )
    assert outside.status_code == missing.status_code == 422
    assert outside.json()["detail"] == missing.json()["detail"]
    assert (await client.get("/api/v1/libraries/folders", headers=viewer)).status_code == 403


async def test_item_count_follows_the_active_profile(
    client: httpx.AsyncClient, admin: dict[str, str], media_dir: Path, db_engine: AsyncEngine
) -> None:
    library = (
        await _create(client, admin, name="Filme", kind="movies", roots=[str(media_dir)])
    ).json()
    library_id = uuid.UUID(library["id"])
    root_id = await fetch_value(db_engine, "SELECT id FROM library_roots")
    await _add_movie(db_engine, library_id, root_id, "Für alle", age_rating=0)
    await _add_movie(db_engine, library_id, root_id, "Ab 16", age_rating=16)
    await _add_movie(db_engine, library_id, root_id, "Ohne Freigabe", age_rating=None)
    assert (await client.get("/api/v1/libraries", headers=admin)).json()[0]["item_count"] == 3

    profile = (
        await client.post(
            "/api/v1/users/{}/profiles".format(
                await fetch_value(db_engine, "SELECT id FROM users WHERE username = 'adam'")
            ),
            json={"display_name": "Kind", "is_child": True, "max_age_rating": 12},
            headers=admin,
        )
    ).json()
    # With a child profile on the account, a profile must be chosen first.
    response = await client.get("/api/v1/libraries", headers=admin)
    assert response.status_code == 409
    assert response.json()["code"] == "profile_required"
    response = await client.post(f"/api/v1/profiles/{profile['id']}/select", json={}, headers=admin)
    assert response.status_code == 200, response.text
    assert (await client.get("/api/v1/libraries", headers=admin)).json()[0]["item_count"] == 1


async def _rows(db_engine: AsyncEngine, statement: str, **params: Any) -> list[Any]:
    from sqlalchemy import text

    async with db_engine.connect() as connection:
        return list((await connection.execute(text(statement), params)).all())


async def _add_movie(
    db_engine: AsyncEngine,
    library_id: uuid.UUID,
    root_id: uuid.UUID,
    title: str,
    *,
    age_rating: int | None = 0,
) -> uuid.UUID:
    from framehall.library.models import MediaVersion

    async with create_sessionmaker(db_engine)() as db:
        assert await db.get(Library, library_id) is not None
        item = MediaItem(
            library_id=library_id,
            kind=ItemKind.MOVIE,
            match_key=f"movie:{title.lower()}",
            title=title,
            sort_title=title.lower(),
            age_rating=age_rating,
        )
        db.add(item)
        await db.flush()
        db.add(
            MediaVersion(
                item_id=item.id,
                library_id=library_id,
                root_id=root_id,
                relative_path=f"{title}.mkv",
                file_name=f"{title}.mkv",
                size_bytes=1,
                mtime_ns=1,
            )
        )
        await db.commit()
        return item.id
