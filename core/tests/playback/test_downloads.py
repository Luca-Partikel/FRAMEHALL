"""Offline downloads (``/api/v1/downloads``): originals, served with ranges."""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update

from framehall.events.bus import Event
from framehall.events.types import DOWNLOAD_UPDATED
from framehall.library.models import ItemKind, MediaItem, MediaVersion
from framehall.offline import copies as downloads_copies
from framehall.offline import router as downloads_router
from framehall.offline import service as downloads_service
from framehall.offline.models import OfflineDownload
from framehall.offline.service import content_disposition
from framehall.profiles.models import Profile
from framehall.server.models import ServerSettingsRecord
from framehall.users.models import User, UserRole
from tests.accounts import UserFactory, bearer, login
from tests.playback.conftest import Movies, Sessions, select_profile

DOWNLOADS = "/api/v1/downloads"
VP9_ONLY: dict[str, Any] = {"containers": ["mp4"], "video_codecs": [{"codec": "vp9"}]}


async def _create(
    client: httpx.AsyncClient, headers: dict[str, str], **body: Any
) -> httpx.Response:
    return await client.post(DOWNLOADS, json=body, headers=headers)


async def _version(sessions: Sessions, version_id: uuid.UUID) -> MediaVersion:
    async with sessions() as db:
        return await db.get_one(MediaVersion, version_id)


async def test_an_original_download_is_ready_and_resumes_with_ranges(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    movies: Movies,
    sessions: Sessions,
    media_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[Event] = []
    monkeypatch.setattr(
        downloads_copies, "publish_after_commit", lambda _, event: sent.append(event)
    )
    profile_id = await select_profile(client, viewer)
    created = await _create(
        client,
        viewer,
        item_id=str(movies.hook),
        version_id=str(movies.hook_mkv),
        device_name="  Annas   iPhone ",
    )
    assert created.status_code == 201, created.text
    body = created.json()
    version = await _version(sessions, movies.hook_mkv)
    path = media_dir / "Filme" / "Hook (1991)" / "Hook (1991) - 2160p.mkv"
    data = path.read_bytes()
    assert body["state"] == "ready"
    assert body["quality"] == "original"
    assert body["size_bytes"] == len(data) == version.size_bytes
    assert body["etag"] == f'"{version.size_bytes:x}-{version.mtime_ns:x}"'
    assert (body["file_name"], body["content_type"]) == (
        "Hook (1991) - 2160p.mkv",
        "video/x-matroska",
    )
    assert body["url"] == f"{DOWNLOADS}/{body['id']}/file"
    assert body["device_name"] == "Annas iPhone"
    assert (body["subtitles"], body["omitted_subtitles"], body["expires_at"]) == ([], [], None)
    assert [(event.type, event.data["state"]) for event in sent] == [(DOWNLOAD_UPDATED, "ready")]
    assert sent[0].audience.profiles == frozenset({uuid.UUID(profile_id)})

    # The same request from the same device finds the same download.
    again = await _create(
        client,
        viewer,
        item_id=str(movies.hook),
        version_id=str(movies.hook_mkv),
        device_name="Annas iPhone",
    )
    assert again.status_code == 200
    assert again.json()["id"] == body["id"]

    whole = await client.get(body["url"], headers=viewer)
    assert whole.status_code == 200
    assert whole.content == data
    assert whole.headers["etag"] == body["etag"]
    assert whole.headers["content-length"] == str(len(data))
    assert whole.headers["accept-ranges"] == "bytes"
    assert whole.headers["content-disposition"] == (
        'attachment; filename="Hook (1991) - 2160p.mkv"; '
        "filename*=UTF-8''Hook%20%281991%29%20-%202160p.mkv"
    )
    head = await client.head(body["url"], headers=viewer)
    assert (head.status_code, head.content) == (200, b"")
    assert head.headers["content-length"] == str(len(data))

    # Resuming: a range with If-Range of the current tag.
    part = await client.get(
        body["url"], headers={**viewer, "Range": "bytes=100-", "If-Range": body["etag"]}
    )
    assert part.status_code == 206
    assert part.content == data[100:]
    assert part.headers["content-range"] == f"bytes 100-{len(data) - 1}/{len(data)}"
    # A changed file: the old tag no longer matches, so the whole file comes.
    stale = await client.get(
        body["url"], headers={**viewer, "Range": "bytes=100-", "If-Range": '"0-0"'}
    )
    assert stale.status_code == 200
    assert len(stale.content) == len(data)

    listed = await client.get(DOWNLOADS, headers=viewer)
    assert [item["id"] for item in listed.json()["items"]] == [body["id"]]
    assert (await client.get(f"{DOWNLOADS}/{body['id']}", headers=viewer)).json() == body

    deleted = await client.delete(f"{DOWNLOADS}/{body['id']}", headers=viewer)
    assert deleted.status_code == 204
    for method in ("GET", "DELETE"):
        gone = await client.request(method, f"{DOWNLOADS}/{body['id']}", headers=viewer)
        assert gone.status_code == 404
        assert gone.json()["code"] == "download_not_found"
    assert (await client.get(body["url"], headers=viewer)).status_code == 404


async def test_without_a_version_the_largest_picture_is_chosen(
    client: httpx.AsyncClient, viewer: dict[str, str], movies: Movies
) -> None:
    await select_profile(client, viewer)
    created = await _create(client, viewer, item_id=str(movies.hook))
    assert created.status_code == 201
    assert created.json()["version_id"] == str(movies.hook_mkv)


async def test_what_cannot_be_downloaded(
    client: httpx.AsyncClient, viewer: dict[str, str], movies: Movies, sessions: Sessions
) -> None:
    assert (await _create(client, viewer, item_id=str(movies.hook))).json()["code"] == (
        "profile_required"
    )
    await select_profile(client, viewer)
    cases: list[tuple[dict[str, Any], int, str]] = [
        ({"item_id": str(uuid.uuid4())}, 404, "item_not_found"),
        (
            {"item_id": str(movies.hook), "version_id": str(uuid.uuid4())},
            404,
            "version_not_found",
        ),
        (
            {"item_id": str(movies.alien), "version_id": str(movies.hook_mp4)},
            404,
            "version_not_found",
        ),
        (
            {"item_id": str(movies.hook), "quality": "high", "capabilities": VP9_ONLY},
            422,
            "copy_not_possible",
        ),
        ({"item_id": str(movies.hook), "device_name": "a\u202eb"}, 422, "validation_error"),
        ({"item_id": str(movies.hook), "quality": "best"}, 422, "validation_error"),
    ]
    for body, status, code in cases:
        response = await _create(client, viewer, **body)
        assert response.status_code == status, (body, response.text)
        assert response.json()["code"] == code
    async with sessions() as db:
        library_id = (await db.get_one(MediaItem, movies.hook)).library_id
        show = MediaItem(
            library_id=library_id,
            kind=ItemKind.SHOW,
            match_key="show:dark",
            title="Dark",
            sort_title="dark",
        )
        db.add(show)
        await db.commit()
        show_id = show.id
    response = await _create(client, viewer, item_id=str(show_id))
    assert (response.status_code, response.json()["code"]) == (422, "item_not_playable")


async def test_downloads_belong_to_one_profile_of_one_account(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    create_user: UserFactory,
    movies: Movies,
) -> None:
    await select_profile(client, viewer)
    body = (await _create(client, viewer, item_id=str(movies.hook))).json()
    await client.post("/api/v1/profiles", json={"display_name": "Zweites"}, headers=viewer)

    await create_user("tom", role=UserRole.USER)
    tom = bearer((await login(client, "tom"))["access_token"])
    await select_profile(client, tom)
    for method, url in (
        ("GET", f"{DOWNLOADS}/{body['id']}"),
        ("GET", body["url"]),
        ("DELETE", f"{DOWNLOADS}/{body['id']}"),
    ):
        response = await client.request(method, url, headers=tom)
        assert response.status_code == 404, (method, url, response.text)
    assert (await client.get(DOWNLOADS, headers=tom)).json()["items"] == []

    # Another profile of the same account does not see it either.
    await select_profile(client, viewer, "Zweites")
    assert (await client.get(body["url"], headers=viewer)).status_code == 404
    assert (await client.get(DOWNLOADS, headers=viewer)).json()["items"] == []
    assert (await client.get(body["url"])).status_code == 401


async def test_the_restriction_is_checked_on_every_request(
    client: httpx.AsyncClient, viewer: dict[str, str], movies: Movies, sessions: Sessions
) -> None:
    # Only administrators set limits: the profile is made here directly.
    async with sessions() as db:
        anna = await db.scalar(select(User.id).where(User.username == "anna"))
        db.add(Profile(user_id=anna, display_name="Bis 12", max_age_rating=12))
        await db.commit()
    await select_profile(client, viewer, "Bis 12")
    # Alien is rated 16: not for this profile.
    refused = await _create(client, viewer, item_id=str(movies.alien))
    assert (refused.status_code, refused.json()["code"]) == (404, "item_not_found")
    body = (await _create(client, viewer, item_id=str(movies.hook))).json()
    assert (await client.get(body["url"], headers=viewer)).status_code == 200
    # Hook gets a rating the profile may not see: its download stops working.
    async with sessions() as db:
        await db.execute(update(MediaItem).where(MediaItem.id == movies.hook).values(age_rating=16))
        await db.commit()
    assert (await client.get(body["url"], headers=viewer)).status_code == 404
    assert (await client.get(f"{DOWNLOADS}/{body['id']}", headers=viewer)).status_code == 404
    assert (await client.get(DOWNLOADS, headers=viewer)).json()["items"] == []
    # Forgetting it still works.
    assert (await client.delete(f"{DOWNLOADS}/{body['id']}", headers=viewer)).status_code == 204


async def test_a_missing_file_and_a_signed_out_device(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    movies: Movies,
    media_dir: Path,
) -> None:
    await select_profile(client, viewer)
    body = (await _create(client, viewer, item_id=str(movies.alien))).json()
    path = media_dir / "Filme" / "Alien (1979)" / "Alien (1979).mp4"
    moved = path.with_suffix(".moved")
    os.replace(path, moved)
    missing = await client.get(body["url"], headers=viewer)
    assert (missing.status_code, missing.json()["code"]) == (404, "download_file_missing")
    os.replace(moved, path)
    assert (await client.get(body["url"], headers=viewer)).status_code == 200

    assert (await client.post("/api/v1/auth/logout", headers=viewer)).status_code == 204
    assert (await client.get(body["url"], headers=viewer)).status_code == 401


async def test_downloads_are_listed_newest_first_in_pages(
    client: httpx.AsyncClient, viewer: dict[str, str], movies: Movies
) -> None:
    await select_profile(client, viewer)
    ids = [
        (await _create(client, viewer, item_id=str(movies.hook), device_name=f"Gerät {n}")).json()[
            "id"
        ]
        for n in range(3)
    ]
    first = (await client.get(DOWNLOADS, params={"limit": 2}, headers=viewer)).json()
    assert [item["id"] for item in first["items"]] == ids[::-1][:2]
    second = (
        await client.get(
            DOWNLOADS, params={"limit": 2, "cursor": first["next_cursor"]}, headers=viewer
        )
    ).json()
    assert [item["id"] for item in second["items"]] == ids[:1]
    assert second["next_cursor"] is None


async def test_a_profile_keeps_a_limited_number_of_downloads(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    movies: Movies,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(downloads_service, "MAX_DOWNLOADS_PER_PROFILE", 2)
    await select_profile(client, viewer)
    for n in range(2):
        response = await _create(client, viewer, item_id=str(movies.hook), device_name=f"D{n}")
        assert response.status_code == 201
    limited = await _create(client, viewer, item_id=str(movies.hook), device_name="D3")
    assert (limited.status_code, limited.json()["code"]) == (409, "download_limit_reached")


async def test_an_account_has_a_few_files_open_at_once(
    client: httpx.AsyncClient,
    viewer: dict[str, str],
    movies: Movies,
    sessions: Sessions,
    media_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slots = downloads_service.FileSlots(limit=1)
    monkeypatch.setattr(downloads_router, "SLOTS", slots)
    await select_profile(client, viewer)
    body = (await _create(client, viewer, item_id=str(movies.alien))).json()
    async with sessions() as db:
        anna = await db.scalar(select(User.id).where(User.username == "anna"))
    assert anna is not None
    # Another file of the account is being sent.
    release = slots.take(anna)
    busy = await client.get(body["url"], headers=viewer)
    assert (busy.status_code, busy.json()["code"]) == (429, "download_busy")
    assert busy.headers["retry-after"] == "10"
    assert slots.open(anna) == 1
    release()
    assert slots.open(anna) == 0
    sent = await client.get(body["url"], headers=viewer)
    assert sent.status_code == 200
    # The slot is free again once the response is sent, and after a failure.
    assert slots.open(anna) == 0
    path = media_dir / "Filme" / "Alien (1979)" / "Alien (1979).mp4"
    path.unlink()
    missing = await client.get(body["url"], headers=viewer)
    assert (missing.status_code, missing.json()["code"]) == (404, "download_file_missing")
    assert slots.open(anna) == 0


def test_a_slot_is_released_once() -> None:
    slots = downloads_service.FileSlots(limit=2)
    account, other = uuid.uuid4(), uuid.uuid4()
    first = slots.take(account)
    slots.take(account)
    slots.take(other)
    with pytest.raises(downloads_service.DownloadBusyError):
        slots.take(account)
    first()
    first()
    assert (slots.open(account), slots.open(other)) == (1, 1)


async def test_deleting_the_version_removes_its_downloads(
    client: httpx.AsyncClient, viewer: dict[str, str], movies: Movies, sessions: Sessions
) -> None:
    await select_profile(client, viewer)
    body = (await _create(client, viewer, item_id=str(movies.alien))).json()
    async with sessions() as db:
        await db.delete(await db.get_one(MediaVersion, uuid.UUID(body["version_id"])))
        await db.commit()
        assert (await db.scalars(select(OfflineDownload))).all() == []


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Film.mkv", "attachment; filename=\"Film.mkv\"; filename*=UTF-8''Film.mkv"),
        (
            'Die Brücke "am" Fluß.mp4',
            'attachment; filename="Die Br_cke _am_ Flu_.mp4"; '
            "filename*=UTF-8''Die%20Br%C3%BCcke%20%22am%22%20Flu%C3%9F.mp4",
        ),
        ("映画.mkv", "attachment; filename=\"__.mkv\"; filename*=UTF-8''%E6%98%A0%E7%94%BB.mkv"),
        (
            "a\\b;c\r\n.mkv",
            "attachment; filename=\"a_b_c__.mkv\"; filename*=UTF-8''a%5Cb%3Bc%0D%0A.mkv",
        ),
    ],
)
def test_the_file_name_header_is_safe(name: str, expected: str) -> None:
    assert content_disposition(name) == expected


async def test_the_server_settings_decide_who_may_download(
    client: httpx.AsyncClient, viewer: dict[str, str], movies: Movies, sessions: Sessions
) -> None:
    await select_profile(client, viewer)
    body = (await _create(client, viewer, item_id=str(movies.alien))).json()
    async with sessions() as db:
        await db.execute(
            update(ServerSettingsRecord).values(document={"download_roles": ["admin"]})
        )
        await db.commit()
    for response in (
        await _create(client, viewer, item_id=str(movies.hook)),
        await client.get(body["url"], headers=viewer),
    ):
        assert (response.status_code, response.json()["code"]) == (403, "downloads_not_allowed")
    # What the profile has stays listed, and it can forget it.
    assert [
        item["id"] for item in (await client.get(DOWNLOADS, headers=viewer)).json()["items"]
    ] == [body["id"]]
    assert (await client.delete(f"{DOWNLOADS}/{body['id']}", headers=viewer)).status_code == 204
