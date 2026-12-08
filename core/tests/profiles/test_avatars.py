"""Profile pictures: uploads re-encoded, served to who may see the profile (FILE-06)."""

from __future__ import annotations

import io
import os
import socket
import struct
import subprocess
import sys
import uuid
import zlib
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import anyio
import httpx
import pytest
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall import sandbox
from framehall.auth.rate_limit import Limit
from framehall.config import Settings
from framehall.library.artwork import artwork_path
from framehall.profiles import avatars
from framehall.profiles import router as profiles_router
from framehall.profiles.avatars import (
    AvatarProcessingUnavailableError,
    AvatarTypeError,
    InvalidAvatarError,
    decode_slots,
    render_avatar,
)
from framehall.profiles.picture import (
    AVATAR_SIZE,
    BACKGROUND,
    MAX_AVATAR_UPLOAD_BYTES,
    BrokenImageError,
    ImageTooLargeError,
    UnsupportedImageError,
    render,
)
from framehall.users.models import User, UserRole
from tests.accounts import UserFactory, bearer, execute, fetch_value, login

PROFILES = "/api/v1/profiles"
Headers = dict[str, str]
REQUIRE_LANDLOCK_ENV = "FRAMEHALL_TEST_REQUIRE_LANDLOCK"


@pytest.fixture(scope="session")
def landlock() -> int:
    """The Landlock ABI; tests that render through the locked-down child need
    one. Without it they are skipped, or fail with FRAMEHALL_TEST_REQUIRE_LANDLOCK=1
    (as CI does)."""
    abi = sandbox.landlock_abi()
    if abi < sandbox.MIN_ABI:
        reason = "this kernel has no Landlock"
        if os.environ.get(REQUIRE_LANDLOCK_ENV) == "1":
            pytest.fail(f"{reason} ({REQUIRE_LANDLOCK_ENV}=1)")
        pytest.skip(reason)
    return abi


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
    picture = _decoded(render(_image(fmt)))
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
    data = render(out.getvalue())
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
    picture = _decoded(render(out.getvalue()))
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
    with pytest.raises(UnsupportedImageError):
        render(data)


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
    with pytest.raises(BrokenImageError):
        render(data)


def test_png_and_webp_get_fewer_pixels_than_jpeg() -> None:
    """Security AV-2: a PNG or WebP is decoded whole, so 16 megapixels at most."""
    with pytest.raises(ImageTooLargeError):
        render(_png_header(5000, 4000))  # 20 megapixels
    with pytest.raises(ImageTooLargeError):
        render(_image("WEBP", size=(5000, 4000), quality=1))
    picture = _decoded(render(_image("JPEG", size=(6000, 4000), quality=20)))
    assert picture.size == (AVATAR_SIZE, AVATAR_SIZE)


def test_large_images_are_shrunk_first_and_still_turned() -> None:
    upload = Image.new("RGB", (4400, 2200), (220, 20, 20))
    upload.paste((20, 20, 220), (2200, 0, 4400, 2200))  # left red, right blue
    exif = Image.Exif()
    exif[0x0112] = 6  # turned 90 degrees clockwise: left becomes top
    out = io.BytesIO()
    upload.save(out, "PNG", exif=exif.tobytes())
    picture = _decoded(render(out.getvalue()))
    assert _close(picture.getpixel((256, 60)), (220, 20, 20), 30)
    assert _close(picture.getpixel((256, 450)), (20, 20, 220), 30)


# --- the locked-down child process (Security AV-1) --------------------------------------------


def _python(code: str) -> tuple[str, ...]:
    return (sys.executable, "-I", "-c", code)


async def test_the_child_renders_jpeg_png_and_webp(landlock: int) -> None:
    slots = decode_slots()
    for fmt in ("JPEG", "PNG", "WEBP"):
        picture = _decoded(await render_avatar(_image(fmt), slots))
        assert (picture.format, picture.size) == ("JPEG", (AVATAR_SIZE,) * 2)
    with pytest.raises(InvalidAvatarError, match="too large"):
        await render_avatar(_png_header(20_000, 20_000), slots)
    with pytest.raises(InvalidAvatarError, match="cannot be read"):
        await render_avatar(b"\xff\xd8\xff\xe0broken", slots)
    with pytest.raises(AvatarTypeError):
        await render_avatar(_image("GIF", mode="P"), slots)


def test_the_locked_down_child_reads_no_file_and_connects_nowhere(
    landlock: int, tmp_path: Path
) -> None:
    secret = tmp_path / "secret"
    secret.write_text("database password")
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        probe = f"""
import os, socket, sys
from framehall import sandbox
sandbox.restrict()
results = []
for attempt in (
    lambda: open({str(secret)!r}).read(),
    lambda: os.listdir({str(tmp_path)!r}),
    lambda: open("/proc/self/environ", "rb").read(),
    lambda: open({str(tmp_path / "new")!r}, "w"),
    lambda: os.execv("/bin/sh", ["sh", "-c", "true"]),
    lambda: socket.socket().connect(("127.0.0.1", {port})),
):
    try:
        attempt()
        results.append("allowed")
    except PermissionError:
        results.append("refused")
    except OSError as error:
        results.append(f"error {{error.errno}}")
print(",".join(results))
"""
        done = subprocess.run(  # noqa: S603 - this interpreter with a fixed script
            _python(probe), capture_output=True, text=True, env={}, check=True, timeout=30
        )
    results = done.stdout.strip().split(",")
    files, connect = results[:5], results[5]
    assert files == ["refused"] * 5, done.stdout
    # TCP is covered from Landlock ABI 4 (Linux 6.7) on.
    assert connect == ("refused" if landlock >= 4 else "allowed"), done.stdout
    assert not (tmp_path / "new").exists()


def test_the_renderer_locks_itself_down_before_it_reads_the_upload(
    landlock: int, tmp_path: Path
) -> None:
    """What ``picture.render`` could do, a decoder bug could do: here it tries."""
    secret = tmp_path / "secret"
    secret.write_text("database password")
    probe = f"""
import ctypes, resource, sys
from framehall.profiles import picture, render

def attempt(data):
    try:
        opened = open({str(secret)!r}).read()
    except PermissionError:
        opened = "refused"
    no_new_privs = ctypes.CDLL(None).prctl(39, 0, 0, 0, 0)
    limits = [resource.getrlimit(limit) for limit in (
        resource.RLIMIT_AS, resource.RLIMIT_CPU, resource.RLIMIT_CORE, resource.RLIMIT_FSIZE
    )]
    return repr((len(data), opened, no_new_privs, limits)).encode()

picture.render = attempt
sys.exit(render.main())
"""
    upload = _image("PNG")
    done = subprocess.run(  # noqa: S603 - this interpreter with a fixed script
        _python(probe), input=upload, capture_output=True, env={}, check=True, timeout=30
    )
    memory = 768 * 1024 * 1024
    assert done.stdout.decode() == repr(
        (len(upload), "refused", 1, [(memory, memory), (10, 11), (0, 0), (0, 0)])
    )


async def test_the_renderer_gets_no_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FRAMEHALL_INHERITED", "from Core")
    show = (
        "import os, sys; "
        "sys.stdout.buffer.write(b'\\xff\\xd8\\xff' + ' '.join(os.environ).encode())"
    )
    monkeypatch.setattr(avatars, "_COMMAND", _python(show))
    shown = await render_avatar(_image("PNG"), decode_slots())
    # Python itself may set LC_CTYPE (PEP 538); nothing comes from Core.
    assert set(shown[3:].decode().split()) <= {"LC_CTYPE"}


@pytest.mark.parametrize(
    ("code", "error", "detail"),
    [
        ("sys.exit(10)", AvatarTypeError, "Send a JPEG"),
        ("sys.exit(11)", InvalidAvatarError, "cannot be read"),
        ("sys.exit(12)", InvalidAvatarError, "too large"),
        ("sys.exit(13)", AvatarProcessingUnavailableError, "Landlock"),
        ("sys.exit(1)", InvalidAvatarError, "cannot be read"),
        ("os.kill(os.getpid(), signal.SIGKILL)", InvalidAvatarError, "cannot be read"),
        ("sys.stdout.write('not a picture')", InvalidAvatarError, "cannot be read"),
        # Endless output: stopped at 2 MiB.
        (
            "while True: sys.stdout.buffer.write(b'\\xff\\xd8\\xff' * 4096)",
            InvalidAvatarError,
            "cannot",
        ),
    ],
)
async def test_what_the_child_says_becomes_an_answer(
    monkeypatch: pytest.MonkeyPatch, code: str, error: type[Exception], detail: str
) -> None:
    monkeypatch.setattr(avatars, "_COMMAND", _python(f"import os, signal, sys\n{code}"))
    with anyio.fail_after(10), pytest.raises(error, match=detail):
        await render_avatar(_image("PNG"), decode_slots())


async def test_a_slow_child_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(avatars, "_COMMAND", _python("import time; time.sleep(60)"))
    monkeypatch.setattr(avatars, "RENDER_TIMEOUT_SECONDS", 0.5)
    with anyio.fail_after(10), pytest.raises(InvalidAvatarError):
        await render_avatar(_image("PNG"), decode_slots())


async def test_at_most_two_children_run_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    slow = "import sys, time; time.sleep(0.6); sys.stdout.buffer.write(b'\\xff\\xd8\\xff')"
    monkeypatch.setattr(avatars, "_COMMAND", _python(slow))
    slots = decode_slots()
    rendered: list[bytes] = []

    async def upload() -> None:
        rendered.append(await render_avatar(_image("PNG"), slots))

    with anyio.fail_after(10):
        async with anyio.create_task_group() as group:
            for _ in range(3):
                group.start_soon(upload)
            await anyio.sleep(0.3)
            assert (slots.value, slots.statistics().tasks_waiting) == (0, 1)
    assert rendered == [b"\xff\xd8\xff"] * 3


async def test_a_cancelled_upload_keeps_its_slot_until_the_child_is_gone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Security AV-4: the slot is freed only once the child has ended."""
    pid_file = tmp_path / "pid"
    sleeper = (
        f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(60)"
    )
    monkeypatch.setattr(avatars, "_COMMAND", _python(sleeper))
    slots = decode_slots()
    with anyio.move_on_after(1):
        await render_avatar(_image("PNG"), slots)
    assert slots.value == avatars.CONCURRENT_DECODES
    pid = int(pid_file.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


# --- the API ----------------------------------------------------------------------------------


@pytest.fixture
async def anna(create_user: UserFactory, landlock: int) -> User:
    """Anna, for tests that upload pictures (rendered in the locked-down child)."""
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


async def test_uploads_are_refused_where_the_renderer_cannot_be_locked_down(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    db_engine: AsyncEngine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await create_user("anna")
    monkeypatch.setattr(avatars, "_COMMAND", _python("import sys; sys.exit(13)"))
    headers = await _sign_in(client, "anna")
    profile_id = await _profile_id(db_engine, "anna")
    response = await _upload(client, headers, profile_id, _image("PNG"))
    assert response.status_code == 503, response.text
    assert response.json()["code"] == "avatar_processing_unavailable"
    assert await _stored(db_engine, profile_id) is None
    assert not (settings.data_dir / "profiles").exists()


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
