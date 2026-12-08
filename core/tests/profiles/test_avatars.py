"""Profile pictures: uploads re-encoded, served to who may see the profile (FILE-06)."""

from __future__ import annotations

import io
import struct
import uuid
import zlib
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall.auth.rate_limit import Limit
from framehall.config import Settings
from framehall.library.artwork import artwork_path
from framehall.profiles import router as profiles_router
from framehall.profiles.avatars import (
    AVATAR_SIZE,
    BACKGROUND,
    MAX_AVATAR_UPLOAD_BYTES,
    AvatarTypeError,
    InvalidAvatarError,
    render_avatar,
)
from framehall.users.models import User, UserRole
from tests.accounts import UserFactory, bearer, execute, fetch_value, login

PROFILES = "/api/v1/profiles"
Headers = dict[str, str]


def _image(fmt: str, size: tuple[int, int] = (300, 200), mode: str = "RGB", **save: Any) -> bytes:
    image = Image.new(mode, size, (10, 200, 30, 255) if mode == "RGBA" else (10, 200, 30))
    out = io.BytesIO()
    image.save(out, fmt, **save)
    return out.getvalue()


def _png_header(width: int, height: int) -> bytes:
    """A PNG that claims a size; Pillow reads the size without decoding."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(kind + data)
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b""))
        + chunk(b"IEND", b"")
    )


def _decoded(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


def _close(pixel: Any, expected: tuple[int, int, int], tolerance: int = 8) -> bool:
    return all(abs(a - b) <= tolerance for a, b in zip(pixel, expected, strict=True))


# --- re-encoding -------------------------------------------------------------------------


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_jpeg_png_and_webp_become_a_square_jpeg(fmt: str) -> None:
    picture = _decoded(render_avatar(_image(fmt)))
    assert (picture.format, picture.size, picture.mode) == ("JPEG", (AVATAR_SIZE,) * 2, "RGB")
    assert _close(picture.getpixel((256, 256)), (10, 200, 30))


def test_metadata_of_the_upload_is_gone_and_orientation_applied() -> None:
    upload = Image.new("RGB", (300, 200), (220, 20, 20))
    upload.paste((20, 20, 220), (150, 0, 300, 200))  # left red, right blue
    exif = Image.Exif()
    exif[0x0112] = 6  # shown turned 90 degrees clockwise: left becomes top
    exif[0x010E] = "holiday at a secret place"
    out = io.BytesIO()
    upload.save(out, "JPEG", exif=exif.tobytes(), comment=b"made with something")
    data = render_avatar(out.getvalue())
    assert b"secret" not in data
    assert b"made with" not in data
    picture = _decoded(data)
    assert "exif" not in picture.info
    assert "icc_profile" not in picture.info
    top, bottom = picture.getpixel((256, 60)), picture.getpixel((256, 450))
    assert _close(top, (220, 20, 20), 30)
    assert _close(bottom, (20, 20, 220), 30)


def test_transparent_parts_get_the_app_background() -> None:
    clear = Image.new("RGBA", (100, 100), (255, 255, 255, 0))
    out = io.BytesIO()
    clear.save(out, "PNG")
    picture = _decoded(render_avatar(out.getvalue()))
    assert _close(picture.getpixel((10, 10)), BACKGROUND)


@pytest.mark.parametrize(
    "data",
    [
        _image("GIF", mode="P"),
        _image("BMP"),
        _image("TIFF"),
        b"%!PS-Adobe-3.0 EPSF-3.0\n",
        b"",
        b"<svg xmlns='http://www.w3.org/2000/svg'/>",
    ],
)
def test_other_formats_are_never_decoded(data: bytes) -> None:
    with pytest.raises(AvatarTypeError):
        render_avatar(data)


@pytest.mark.parametrize(
    "data",
    [
        _png_header(20_000, 20_000),  # 400 megapixels
        _image("PNG", size=(12_000, 2)),  # a real image, one side too long
        b"\xff\xd8\xff\xe0" + b"\x00" * 64,  # a JPEG start, then nothing usable
        _image("PNG")[:60],  # cut off
        b"\x89PNG\r\n\x1a\n" + _image("TIFF"),  # a PNG signature on something else
    ],
)
def test_huge_broken_and_disguised_images_are_refused(data: bytes) -> None:
    with pytest.raises(InvalidAvatarError):
        render_avatar(data)


# --- the API ----------------------------------------------------------------------------------


@pytest.fixture
async def anna(create_user: UserFactory) -> User:
    return await create_user("anna")


async def _sign_in(client: httpx.AsyncClient, username: str) -> Headers:
    return bearer((await login(client, username))["access_token"])


async def _profile_id(db_engine: AsyncEngine, username: str) -> uuid.UUID:
    value = await fetch_value(
        db_engine,
        "SELECT p.id FROM profiles p JOIN users u ON u.id = p.user_id WHERE u.username = :name",
        name=username,
    )
    assert isinstance(value, uuid.UUID)
    return value


async def _stored(db_engine: AsyncEngine, profile_id: uuid.UUID) -> str | None:
    value = await fetch_value(
        db_engine, "SELECT avatar_file FROM profiles WHERE id = :id", id=profile_id
    )
    assert value is None or isinstance(value, str)
    return value


async def _upload(
    client: httpx.AsyncClient,
    headers: Headers,
    profile_id: object,
    data: bytes,
    content_type: str = "image/png",
) -> httpx.Response:
    return await client.put(
        f"{PROFILES}/{profile_id}/avatar",
        content=data,
        headers={**headers, "Content-Type": content_type},
    )


async def test_a_profile_gets_changes_and_loses_its_picture(
    client: httpx.AsyncClient, anna: User, db_engine: AsyncEngine, settings: Settings
) -> None:
    headers = await _sign_in(client, "anna")
    profile_id = await _profile_id(db_engine, "anna")
    url = f"{PROFILES}/{profile_id}/avatar"

    response = await _upload(client, headers, profile_id, _image("PNG"))
    assert response.status_code == 200, response.text
    assert response.json()["avatar"] == f"{url}?v=1"
    listed = await client.get(PROFILES, headers=headers)
    assert listed.json()["items"][0]["avatar"] == f"{url}?v=1"
    first = await _stored(db_engine, profile_id)
    assert first is not None
    path = artwork_path(settings, first, "avatars")
    assert path.parent.parent == settings.data_dir / "profiles" / "avatars"
    assert path.stat().st_mode & 0o777 == 0o600

    served = await client.get(f"{url}?v=1", headers=headers)
    assert served.status_code == 200
    assert served.headers["content-type"] == "image/jpeg"
    assert served.headers["cache-control"] == "private, max-age=31536000, immutable"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert served.content == path.read_bytes()
    again = await client.get(
        f"{url}?v=1", headers={**headers, "If-None-Match": served.headers["etag"]}
    )
    assert again.status_code == 304
    stale = await client.get(url, headers=headers)
    assert stale.headers["cache-control"] == "private, no-cache"

    # A new picture: a new version and file; the old file goes.
    response = await _upload(client, headers, profile_id, _image("WEBP"), "image/webp")
    assert response.json()["avatar"] == f"{url}?v=2"
    second = await _stored(db_engine, profile_id)
    assert second not in (None, first)
    assert not path.exists()

    removed = await client.delete(url, headers=headers)
    assert removed.status_code == 204
    assert (await client.delete(url, headers=headers)).status_code == 204
    assert (await client.get(PROFILES, headers=headers)).json()["items"][0]["avatar"] is None
    assert await _stored(db_engine, profile_id) is None
    assert second is not None
    assert not artwork_path(settings, second, "avatars").exists()
    missing = await client.get(url, headers=headers)
    assert missing.status_code == 404
    assert missing.json()["code"] == "avatar_not_found"

    actions = await fetch_value(
        db_engine,
        "SELECT string_agg(action, ',' ORDER BY id) FROM audit_events "
        "WHERE action LIKE 'profile.avatar.%'",
    )
    assert actions == "profile.avatar.changed,profile.avatar.changed,profile.avatar.removed"


async def test_uploads_are_checked_before_anything_is_stored(
    client: httpx.AsyncClient, anna: User, db_engine: AsyncEngine, settings: Settings
) -> None:
    headers = await _sign_in(client, "anna")
    profile_id = await _profile_id(db_engine, "anna")
    cases = [
        (_image("PNG"), "text/plain", 415, "avatar_type_unsupported"),
        (_image("GIF", mode="P"), "image/png", 415, "avatar_type_unsupported"),
        (b"\xff\xd8\xff\xe0broken", "image/jpeg", 422, "invalid_avatar"),
        (_png_header(20_000, 20_000), "image/png", 422, "invalid_avatar"),
        (b"\x00" * (MAX_AVATAR_UPLOAD_BYTES + 1), "image/png", 413, "avatar_too_large"),
    ]
    for data, content_type, status, code in cases:
        response = await _upload(client, headers, profile_id, data, content_type)
        assert response.status_code == status, (code, response.text)
        assert response.json()["code"] == code

    async def endless() -> AsyncIterator[bytes]:
        """A body without Content-Length that does not stop."""
        chunk = b"\x89PNG\r\n\x1a\n" + b"\x00" * (1024 * 1024)
        for _ in range(64):
            yield chunk

    response = await client.put(
        f"{PROFILES}/{profile_id}/avatar",
        content=endless(),
        headers={**headers, "Content-Type": "image/png"},
    )
    assert response.status_code == 413
    assert await _stored(db_engine, profile_id) is None
    store = settings.data_dir / "profiles" / "avatars"
    assert not store.exists() or not any(store.rglob("*.jpg"))


async def test_uploads_per_account_are_limited(
    client: httpx.AsyncClient,
    anna: User,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        profiles_router,
        "AVATAR_UPLOADS_PER_ACCOUNT",
        Limit("avatar-account", attempts=2, window_seconds=60),
    )
    headers = await _sign_in(client, "anna")
    profile_id = await _profile_id(db_engine, "anna")
    for _ in range(2):
        assert (await _upload(client, headers, profile_id, _image("PNG"))).status_code == 200
    limited = await _upload(client, headers, profile_id, _image("PNG"))
    assert limited.status_code == 429
    assert "retry-after" in limited.headers


async def test_pictures_are_seen_and_changed_only_by_who_may(
    client: httpx.AsyncClient, create_user: UserFactory, anna: User, db_engine: AsyncEngine
) -> None:
    await create_user("tom")
    await create_user("adam", role=UserRole.ADMIN)
    await create_user("root", role=UserRole.SUPERADMIN)
    profiles = {name: await _profile_id(db_engine, name) for name in ("tom", "anna", "root")}
    for name in ("tom", "root"):
        own = await _sign_in(client, name)
        response = await _upload(client, own, profiles[name], _image("PNG"))
        assert response.status_code == 200

    anna_headers = await _sign_in(client, "anna")
    tom_avatar = f"{PROFILES}/{profiles['tom']}/avatar"
    for method in ("GET", "PUT", "DELETE"):
        response = await client.request(
            method,
            tom_avatar,
            content=_image("PNG"),
            headers={**anna_headers, "Content-Type": "image/png"},
        )
        assert response.status_code == 404, (method, response.text)
        assert response.json()["code"] == "profile_not_found"

    # An administrator sees and changes the pictures of accounts it may manage.
    admin = await _sign_in(client, "adam")
    assert (await client.get(tom_avatar, headers=admin)).status_code == 200
    assert (await _upload(client, admin, profiles["anna"], _image("PNG"))).status_code == 200
    for method in ("GET", "PUT"):
        response = await client.request(
            method,
            f"{PROFILES}/{profiles['root']}/avatar",
            content=_image("PNG"),
            headers={**admin, "Content-Type": "image/png"},
        )
        assert response.status_code == 403, (method, response.text)
        assert response.json()["code"] == "cannot_manage_user"
    signed_out = await client.get(tom_avatar)
    assert signed_out.status_code == 401


async def test_a_child_profile_sees_pictures_but_changes_none(
    client: httpx.AsyncClient, anna: User, db_engine: AsyncEngine
) -> None:
    headers = await _sign_in(client, "anna")
    own = await _profile_id(db_engine, "anna")
    assert (await _upload(client, headers, own, _image("PNG"))).status_code == 200
    kids = await client.post(
        PROFILES, json={"display_name": "Kids"}, headers=headers
    )  # an ordinary profile, made a child profile below
    assert kids.status_code == 201
    kids_id = kids.json()["id"]
    await execute(
        db_engine,
        "UPDATE profiles SET is_child = true, max_age_rating = 6 WHERE id = :id",
        id=uuid.UUID(kids_id),
    )
    selected = await client.post(f"{PROFILES}/{kids_id}/select", json={}, headers=headers)
    assert selected.status_code == 200

    assert (await client.get(f"{PROFILES}/{own}/avatar", headers=headers)).status_code == 200
    for method, profile_id in (("PUT", own), ("PUT", kids_id), ("DELETE", own)):
        response = await client.request(
            method,
            f"{PROFILES}/{profile_id}/avatar",
            content=_image("PNG"),
            headers={**headers, "Content-Type": "image/png"},
        )
        assert response.status_code == 403, (method, response.text)
        assert response.json()["code"] == "child_profile_active"


async def test_deleting_a_profile_or_an_account_removes_its_pictures(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    anna: User,
    db_engine: AsyncEngine,
    settings: Settings,
) -> None:
    await create_user("tom")
    await create_user("adam", role=UserRole.ADMIN)
    headers = await _sign_in(client, "anna")
    extra = await client.post(PROFILES, json={"display_name": "Second"}, headers=headers)
    extra_id = uuid.UUID(extra.json()["id"])
    assert (await _upload(client, headers, extra_id, _image("PNG"))).status_code == 200
    extra_file = await _stored(db_engine, extra_id)
    assert extra_file is not None
    deleted = await client.delete(f"{PROFILES}/{extra_id}", headers=headers)
    assert deleted.status_code == 204
    assert not artwork_path(settings, extra_file, "avatars").exists()

    tom = await _sign_in(client, "tom")
    tom_profile = await _profile_id(db_engine, "tom")
    assert (await _upload(client, tom, tom_profile, _image("PNG"))).status_code == 200
    tom_file = await _stored(db_engine, tom_profile)
    assert tom_file is not None
    tom_id = await fetch_value(db_engine, "SELECT id FROM users WHERE username = 'tom'")
    admin = await _sign_in(client, "adam")
    response = await client.delete(f"/api/v1/users/{tom_id}", headers=admin)
    assert response.status_code == 204, response.text
    assert not artwork_path(settings, tom_file, "avatars").exists()
