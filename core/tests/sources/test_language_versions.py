"""Joining the German and the original version of a MediathekView film
(``framehall.sources.downloads.join``, docs/sources/LANGUAGE_VERSIONS.md).

Pairing rules, the file steps and Security's conditions C1 to C7, with real
PostgreSQL, real files and FFmpeg.
"""

from __future__ import annotations

import asyncio
import errno
import os
import secrets
import shutil
import stat
import subprocess
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, cast

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import create_async_engine
from structlog.testing import capture_logs

from framehall.db.session import create_sessionmaker
from framehall.jobs.models import Job
from framehall.library.jobs import SCAN
from framehall.library.models import Library, LibraryKind, LibraryRoot, ScanState
from framehall.media import (
    FfmpegCommand,
    MediaTools,
    TranscodeError,
    analyze_file,
    create_joined_file,
    stream_hash,
)
from framehall.sources import RightsBasis
from framehall.sources.downloads import join
from framehall.sources.downloads.join import (
    STALE_AFTER,
    Pair,
    Side,
    claim_pair,
    join_language_versions,
    original_language,
    release_stale_claims,
)
from framehall.sources.downloads.model import DownloadState
from framehall.sources.downloads.service import joined_partners
from framehall.sources.downloads.storage import StorageStatus
from framehall.sources.downloads.storage import check_space as check_space_really
from framehall.sources.downloads.versions import (
    are_language_versions,
    pair_lock_key,
    version_title,
)
from framehall.sources.downloads.workdir import (
    PRIVATE_MODE,
    RENAME_EXCHANGE,
    RENAME_NOREPLACE,
    FileIdentity,
    hold_work_directory,
    open_held_work,
    open_placed,
    put_back,
    renameat2,
)
from framehall.sources.errors import DestinationError, ItemNotFoundError
from framehall.sources.models import RemoteItem, RemoteItemKind
from framehall.sources.registry import ProviderRegistry
from framehall.sources.schemas import SourceDownloadOut
from framehall.sources.settings import SourcesSettings
from framehall.sources.tables import SourceDownload
from tests.accounts import UserFactory
from tests.accounts import clean_state as clean_state
from tests.accounts import create_user as create_user
from tests.fixtures.media import CATALOG, MediaFixtureCache
from tests.media.conftest import media_cache as media_cache
from tests.media.conftest import media_tools as media_tools
from tests.sources.download_env import Sessions

GERMAN = "Skyfall (2012)/Skyfall (2012).mp4"
ENGLISH = "Skyfall (Englisch) (2012)/Skyfall (Englisch) (2012).mp4"
STAGING = ".framehall-staging"


# --------------------------------------------------------------------------
# Which titles form a pair


def _item(
    title: str,
    *,
    external_id: str | None = None,
    channel: str | None = "3sat",
    topic: str | None = "Spielfilm",
    duration: float | None = 7_800.0,
) -> RemoteItem:
    external_id = external_id or secrets.token_hex(8)
    return RemoteItem(
        provider_id="mediathekview",
        external_id=external_id,
        kind=RemoteItemKind.VIDEO,
        title=title,
        url=f"https://media.example.org/{external_id}.mp4",
        duration_seconds=duration,
        channel=channel,
        series=topic,
    )


def test_a_title_suffix_names_the_original_version() -> None:
    assert version_title("Skyfall") == version_title("  skyfall ")
    assert not version_title("Skyfall").original
    english = version_title("Skyfall  (Englisch)")
    assert (english.base, english.original, english.language) == ("skyfall", True, "eng")
    for suffix in ("Originalversion", "ORIGINALFASSUNG", "OV"):
        parsed = version_title(f"Skyfall ({suffix})")
        assert (parsed.base, parsed.original, parsed.language) == ("skyfall", True, None)
    assert version_title("Skyfall (Englische Originalfassung)").language == "eng"
    # Other suffixes belong to the title: audio description is not a language version.
    for title in ("Skyfall (Hörfassung)", "Skyfall (mit Gebärdensprache)", "(Englisch)"):
        assert not version_title(title).original


def test_a_pair_is_one_broadcast_on_one_channel() -> None:
    german, english = _item("Skyfall"), _item("Skyfall (Englisch)", duration=7_801.5)
    assert are_language_versions(german, english)
    assert are_language_versions(german, _item("SKYFALL (Originalversion)"))
    assert are_language_versions(_item("Skyfall", topic=None), _item("Skyfall (OV)", topic=""))
    not_a_pair = [
        (english, german),  # the German version comes first
        (german, _item("Skyfall")),
        (english, _item("Skyfall (Originalversion)")),
        (german, _item("Spectre (Englisch)")),
        (german, _item("Skyfall (Englisch)", channel="ARTE.DE")),
        (german, _item("Skyfall (Englisch)", topic="Bond-Nacht")),
        (german, _item("Skyfall (Englisch)", duration=7_803.0)),
        (_item("Skyfall", channel=None), _item("Skyfall (Englisch)", channel=None)),
        (_item("Skyfall", duration=None), _item("Skyfall (Englisch)", duration=None)),
    ]
    for first, second in not_a_pair:
        assert not are_language_versions(first, second), (first.title, second.title)


def test_both_versions_take_the_same_lock() -> None:
    german, english = _item("Skyfall"), _item("Skyfall (Englisch)")
    key = pair_lock_key("/srv/media/Downloads", german)
    assert key == pair_lock_key("/srv/media/Downloads", english)
    assert -(2**31) <= key < 2**31  # int4, the second key of a two-key lock
    assert key != pair_lock_key("/srv/media/Filme", german)
    assert key != pair_lock_key("/srv/media/Downloads", _item("Spectre"))


def test_the_title_says_which_language_the_original_speaks() -> None:
    # 3sat tags English sound as German: the title wins.
    assert original_language("eng", "deu") == "eng"
    assert original_language(None, "en") == "eng"
    assert original_language(None, "fra") == "fra"
    for tag in ("deu", "ger", "und", "mul", "zxx", None, "not a language"):
        assert original_language(None, tag) == "und", tag


# --------------------------------------------------------------------------
# File steps, without a database


def test_renameat2_swaps_two_names_and_never_replaces(tmp_path: Path) -> None:
    (tmp_path / "a").write_bytes(b"first")
    (tmp_path / "b").write_bytes(b"second")
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        renameat2(fd, "a", fd, "b", RENAME_EXCHANGE)
        assert (tmp_path / "a").read_bytes() == b"second"
        assert (tmp_path / "b").read_bytes() == b"first"
        with pytest.raises(FileExistsError):
            renameat2(fd, "a", fd, "b", RENAME_NOREPLACE)
        assert (tmp_path / "b").read_bytes() == b"first"
        renameat2(fd, "a", fd, "c", RENAME_NOREPLACE)
        assert (tmp_path / "c").read_bytes() == b"second"
        with pytest.raises(FileNotFoundError):
            renameat2(fd, "a", fd, "b", RENAME_EXCHANGE)
        with pytest.raises(DestinationError, match="unsafe_path"):
            renameat2(fd, "../c", fd, "d", RENAME_NOREPLACE)
    finally:
        os.close(fd)


def test_a_placed_file_is_only_the_file_that_was_placed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "Film"
    folder.mkdir()
    film = folder / "Film.mp4"
    film.write_bytes(b"x" * 100)
    root_fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    relative = PurePosixPath("Film/Film.mp4")
    try:
        with open_placed(root_fd, relative, 100) as placed:
            assert placed.name == "Film.mp4"
            assert placed.identity == FileIdentity.of(film.stat())
        with (
            pytest.raises(DestinationError, match="unsafe_path"),
            open_placed(root_fd, relative, 99),
        ):
            pass  # another size than recorded
        os.link(film, tmp_path / "second name.mp4")
        with (
            pytest.raises(DestinationError, match="unsafe_path"),
            open_placed(root_fd, relative, 100),
        ):
            pass  # a second link
        (tmp_path / "second name.mp4").unlink()
        moved = tmp_path / "moved.mp4"
        film.rename(moved)
        film.symlink_to(moved)
        with (
            pytest.raises(DestinationError, match="unsafe_path"),
            open_placed(root_fd, relative, 100),
        ):
            pass
        film.unlink()
        with (
            pytest.raises(DestinationError, match="unavailable"),
            open_placed(root_fd, relative, 100),
        ):
            pass
        moved.rename(film)
        real_uid = os.geteuid()
        monkeypatch.setattr(os, "geteuid", lambda: real_uid + 4242)
        with (
            pytest.raises(DestinationError, match="unsafe_path"),
            open_placed(root_fd, relative, 100),
        ):
            pass  # a file of another user
        monkeypatch.undo()
        for bad in (PurePosixPath("/etc/passwd"), PurePosixPath("Film/../Film/Film.mp4")):
            with (
                pytest.raises(DestinationError, match="unsafe_path"),
                open_placed(root_fd, bad, 100),
            ):
                pass
    finally:
        os.close(root_fd)


def test_a_file_s_identity_covers_links_owner_and_size(tmp_path: Path) -> None:
    film = tmp_path / "film.mp4"
    film.write_bytes(b"film")
    identity = FileIdentity.of(film.stat())
    assert identity.matches(film.stat())
    film.write_bytes(b"film, longer")
    assert not identity.matches(film.stat())
    other = tmp_path / "other.mp4"
    other.write_bytes(b"film")
    assert not identity.matches(other.stat())
    link = FileIdentity.of(other.stat())
    os.link(other, tmp_path / "link.mp4")
    assert not link.matches(other.stat())
    assert not FileIdentity.of(tmp_path.stat()).matches(tmp_path.stat())


def test_a_file_put_back_never_replaces_one_that_took_its_name(tmp_path: Path) -> None:
    work, folder = tmp_path / "work", tmp_path / "folder"
    work.mkdir()
    folder.mkdir()
    (work / "moved.old").write_bytes(b"theirs")
    (folder / "Film.mp4").write_bytes(b"new")
    work_fd = os.open(work, os.O_RDONLY | os.O_DIRECTORY)
    folder_fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        assert put_back(work_fd, "moved.old", folder_fd, "Film.mp4") == "Film (2).mp4"
        (work / "again.old").write_bytes(b"again")
        assert put_back(work_fd, "again.old", folder_fd, "README") == "README"
    finally:
        os.close(work_fd)
        os.close(folder_fd)
    assert (folder / "Film.mp4").read_bytes() == b"new"
    assert (folder / "Film (2).mp4").read_bytes() == b"theirs"
    assert list(work.iterdir()) == []


def test_a_work_directory_others_can_enter_is_refused(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir(mode=PRIVATE_MODE)
    work.chmod(PRIVATE_MODE)
    os.close(open_held_work(work))
    work.chmod(PRIVATE_MODE | stat.S_IRGRP | stat.S_IXGRP)
    with pytest.raises(DestinationError, match="unsafe_path"):
        open_held_work(work)


# --------------------------------------------------------------------------
# Joining downloads: real database, files and FFmpeg


class _Index:
    """The MediathekView provider as the join uses it: entries of its local index."""

    def __init__(self) -> None:
        self.items: dict[str, RemoteItem] = {}

    async def get_item(self, external_id: str) -> RemoteItem:
        try:
            return self.items[external_id]
        except KeyError:
            raise ItemNotFoundError from None


class _Registry:
    def __init__(self, index: _Index) -> None:
        self.index = index

    def get(self, provider_id: str) -> _Index:
        if provider_id != "mediathekview":
            raise AssertionError(provider_id)
        return self.index


@dataclass
class Films:
    root: Path
    sessions: Sessions
    config: SourcesSettings
    tools: MediaTools
    owner: uuid.UUID
    library_id: uuid.UUID
    index: _Index = field(default_factory=_Index)

    @property
    def registry(self) -> ProviderRegistry:
        return cast(ProviderRegistry, _Registry(self.index))

    def path(self, relative: str) -> Path:
        return self.root / relative

    async def add(
        self,
        relative: str,
        title: str,
        *,
        owner: uuid.UUID | None = None,
        rights: RightsBasis | None = None,
    ) -> uuid.UUID:
        """A finished download of the file at ``relative``."""
        external_id = secrets.token_hex(8)
        self.index.items[external_id] = _item(title, external_id=external_id)
        size = self.path(relative).stat().st_size
        now = datetime.now(UTC)
        async with self.sessions() as db:
            row = SourceDownload(
                provider_id="mediathekview",
                external_id=external_id,
                title=title,
                destination_root=str(self.root),
                target_key=secrets.token_hex(32),
                library_id=self.library_id,
                target_stem=str(PurePosixPath(relative).with_suffix("")),
                relative_path=relative,
                rights_basis=rights,
                rights_recorded_at=now if rights is not None else None,
                state=DownloadState.SUCCEEDED,
                attempts=1,
                bytes_done=size,
                bytes_total=size,
                started_at=now,
                finished_at=now,
                created_by_user_id=owner or self.owner,
            )
            db.add(row)
            await db.commit()
            return row.id

    async def pair(self) -> tuple[uuid.UUID, uuid.UUID]:
        german = await self.add(GERMAN, "Skyfall")
        english = await self.add(ENGLISH, "Skyfall (Englisch)")
        return german, english

    async def join(self, download_id: uuid.UUID) -> bool:
        """What the download job of ``download_id`` does after placing its file."""
        with hold_work_directory(self.root, str(download_id)) as work:
            return await join_language_versions(
                self.sessions, self.registry, self.config, download_id, work, None
            )

    async def row(self, download_id: uuid.UUID) -> SourceDownload:
        async with self.sessions() as db:
            row = await db.get(SourceDownload, download_id)
            assert row is not None
            return row

    async def partners(self, *ids: uuid.UUID) -> list[uuid.UUID | None]:
        return [(await self.row(download_id)).joined_with_id for download_id in ids]

    async def languages(self, relative: str) -> list[str | None]:
        analysis = await analyze_file(self.path(relative), allowed_roots=[self.root])
        return [stream.language for stream in analysis.audio_streams]

    def staged(self) -> list[str]:
        """Files left in any work directory."""
        staging = self.root / STAGING
        if not staging.exists():
            return []
        return sorted(str(path.relative_to(staging)) for path in staging.rglob("*.*"))


def _ffmpeg(tools: MediaTools, *arguments: str) -> None:
    subprocess.run(  # noqa: S603 - the test's own FFmpeg arguments
        [tools.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", *arguments],
        check=True,
        timeout=120,
    )


async def _hash(file: Path, stream_index: int | None = None) -> str:
    fd = os.open(file, os.O_RDONLY | os.O_CLOEXEC)
    try:
        return await stream_hash(fd, time_limit=60, stream_index=stream_index)
    finally:
        os.close(fd)


def _original_version(
    tools: MediaTools, german: Path, output: Path, *, encode: bool, same_sound: bool
) -> None:
    """The English version: the German picture (copied, or encoded again) with
    other sound (or the German sound), tagged German as 3sat does."""
    output.parent.mkdir(exist_ok=True)
    video = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "30"] if encode else ["-c:v", "copy"]
    if same_sound:
        sound = ["-map", "0:v:0", "-map", "0:a:0", "-c:a", "copy"]
    else:
        sound = [
            "-f", "lavfi", "-i", "sine=frequency=660:duration=2:sample_rate=48000",
            "-map", "0:v:0", "-map", "1:a", "-c:a", "aac", "-b:a", "96k",
        ]  # fmt: skip
    _ffmpeg(
        tools,
        "-i", str(german), *sound, *video,
        "-metadata:s:a:0", "language=deu", "-movflags", "+faststart",
        str(output),
    )  # fmt: skip


async def _films(
    tmp_path: Path,
    sessions: Sessions,
    create_user: UserFactory,
    media_cache: MediaFixtureCache,
    media_tools: MediaTools,
    *,
    encode: bool = False,
    same_sound: bool = False,
) -> Films:
    root = tmp_path / "media" / "Downloads"
    root.mkdir(parents=True)
    root.chmod(0o750)
    [fixture] = [entry for entry in CATALOG if entry.name == "h264_aac_mp4"]
    german = root / GERMAN
    german.parent.mkdir()
    shutil.copyfile(media_cache.ensure(fixture), german)
    _original_version(media_tools, german, root / ENGLISH, encode=encode, same_sound=same_sound)
    config = SourcesSettings.model_validate(
        {
            "downloads_dir": tmp_path / "downloads",
            "import_roots": [root],
            "join_language_versions": True,
        }
    )
    owner = await create_user("luca")
    async with sessions() as db:
        library = Library(name="Mediathek", kind=LibraryKind.VIDEOS)
        db.add(library)
        await db.flush()
        db.add(LibraryRoot(library_id=library.id, path=str(root)))
        await db.commit()
        library_id = library.id
    return Films(root, sessions, config, media_tools, owner.id, library_id)


@pytest.fixture
async def films(
    tmp_path: Path,
    sessions: Sessions,
    create_user: UserFactory,
    media_cache: MediaFixtureCache,
    media_tools: MediaTools,
) -> Films:
    return await _films(tmp_path, sessions, create_user, media_cache, media_tools)


def _refusals(logs: Iterable[Mapping[str, Any]]) -> list[str]:
    return [entry["reason"] for entry in logs if entry["event"] == "source_language_join_refused"]


async def _set_state(films: Films, download_id: uuid.UUID, state: str, *, finished: bool) -> None:
    async with films.sessions() as db:
        await db.execute(
            text(
                "UPDATE source_downloads SET state = :state,"
                " finished_at = CASE WHEN :finished THEN now() END WHERE id = :id"
            ),
            {"state": state, "finished": finished, "id": download_id},
        )
        await db.commit()


async def test_the_second_version_to_finish_joins_both_under_the_german_name(
    films: Films,
) -> None:
    german, english = await films.pair()
    german_file = films.path(GERMAN)
    before = german_file.stat()
    picture = await _hash(german_file)

    # The German version finished first: alone, nothing happens.
    await _set_state(films, english, "queued", finished=False)
    assert await films.join(german) is False
    assert await films.partners(german, english) == [None, None]

    await _set_state(films, english, "succeeded", finished=True)
    with capture_logs() as logs:
        assert await films.join(english) is False
    assert [entry["event"] for entry in logs if entry["event"].startswith("source_language")] == [
        "source_language_join_claimed",
        "source_language_join_done",
    ]
    assert logs[-1]["original_removed"] is True

    # One file under the German name: German sound first and default, then English.
    after = german_file.stat()
    assert after.st_ino != before.st_ino
    assert after.st_nlink == 1
    assert not films.path(ENGLISH).exists()
    assert films.path(ENGLISH).parent.exists()  # folders stay; only the file goes
    assert await films.languages(GERMAN) == ["deu", "eng"]
    joined = await analyze_file(german_file, allowed_roots=[films.root])
    assert [stream.disposition.default for stream in joined.audio_streams] == [True, False]
    assert await _hash(german_file) == picture
    assert films.staged() == []

    # Both downloads point at each other and at the one file.
    assert await films.partners(german, english) == [english, german]
    assert (await films.row(english)).relative_path == GERMAN
    async with films.sessions() as db:
        scans = list(await db.scalars(select(Job).where(Job.type == SCAN.name)))
        rows = list(await db.scalars(select(SourceDownload)))
        assert await joined_partners(db, rows) == {german: english, english: german}
    assert [scan.payload["library_id"] for scan in scans] == [str(films.library_id)]

    # A joined pair is never claimed again.
    assert await films.join(english) is False
    assert await films.join(german) is False


async def test_a_join_needs_only_the_downloaders_grants(films: Films, downloader_url: str) -> None:
    """DL-1: claims, the stale-claim sweep, the file's new path and the scan
    request run as the downloader's restricted database role."""
    german, english = await films.pair()
    admin = films.sessions
    engine = create_async_engine(downloader_url)
    try:
        films.sessions = create_sessionmaker(engine)
        async with films.sessions() as db:
            await release_stale_claims(db, str(films.root))
            await db.commit()
        with capture_logs() as logs:
            assert await films.join(english) is False
    finally:
        films.sessions = admin
        await engine.dispose()
    assert await films.partners(german, english) == [english, german]
    assert [entry["event"] for entry in logs if entry["event"].startswith("source_language")] == [
        "source_language_join_claimed",
        "source_language_join_done",
    ]
    assert await films.languages(GERMAN) == ["deu", "eng"]
    assert (await films.row(english)).relative_path == GERMAN
    async with films.sessions() as db:
        assert (await db.get_one(Library, films.library_id)).scan_state == ScanState.QUEUED


async def test_nothing_is_joined_unless_the_setting_is_on(films: Films) -> None:
    films.config = films.config.model_copy(update={"join_language_versions": False})
    _, english = await films.pair()
    content = films.path(GERMAN).read_bytes()
    assert await films.join(english) is False
    assert films.path(GERMAN).read_bytes() == content
    assert films.path(ENGLISH).exists()
    assert SourcesSettings.model_validate({}).join_language_versions is False  # C7


@pytest.mark.parametrize(
    ("change", "reason"), [("encode", "video_differs"), ("same_sound", "same_audio")]
)
async def test_another_picture_or_the_same_sound_is_never_joined(
    tmp_path: Path,
    sessions: Sessions,
    create_user: UserFactory,
    media_cache: MediaFixtureCache,
    media_tools: MediaTools,
    change: str,
    reason: str,
) -> None:
    """The picture must be the same packets, and the sound must not be: a
    German track tagged as the original is no second language."""
    films = await _films(
        tmp_path,
        sessions,
        create_user,
        media_cache,
        media_tools,
        encode=change == "encode",
        same_sound=change == "same_sound",
    )
    german, english = await films.pair()
    contents = (films.path(GERMAN).read_bytes(), films.path(ENGLISH).read_bytes())
    with capture_logs() as logs:
        assert await films.join(english) is False
    assert _refusals(logs) == [reason]
    assert (films.path(GERMAN).read_bytes(), films.path(ENGLISH).read_bytes()) == contents
    assert await films.partners(german, english) == [None, None]
    assert films.staged() == []


async def test_downloads_of_two_users_or_on_two_rights_bases_are_not_paired(
    films: Films, create_user: UserFactory
) -> None:
    """C3: a join must not let one user's download remove another user's."""
    other = await create_user("mina")
    german = await films.add(GERMAN, "Skyfall")
    english = await films.add(ENGLISH, "Skyfall (Englisch)", owner=other.id)
    assert await films.join(english) is False
    assert await films.join(german) is False
    assert await films.partners(german, english) == [None, None]

    async with films.sessions() as db:
        await db.execute(text("DELETE FROM source_downloads"))
        await db.commit()
    german = await films.add(GERMAN, "Skyfall")
    english = await films.add(ENGLISH, "Skyfall (Englisch)", rights=RightsBasis.RIGHTS_HOLDER)
    assert await films.join(english) is False
    assert await films.partners(german, english) == [None, None]
    assert films.path(ENGLISH).exists()


async def test_the_space_check_counts_both_files(
    films: Films, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C5: the joined file is at most both inputs together."""
    _, english = await films.pair()
    both = films.path(GERMAN).stat().st_size + films.path(ENGLISH).stat().st_size
    asked: list[int | None] = []

    def check_space(status: StorageStatus, policy: Any, *, needed_bytes: int | None) -> Any:
        asked.append(needed_bytes)
        return check_space_really(status, policy, needed_bytes=needed_bytes)

    reserve = films.config.storage_policy.reserve(StorageStatus(10**12, 10**12))
    monkeypatch.setattr(join, "check_space", check_space)
    monkeypatch.setattr(
        join, "read_storage", lambda _root: StorageStatus(10**12, reserve + both - 1)
    )
    content = films.path(GERMAN).read_bytes()
    with capture_logs() as logs:
        assert await films.join(english) is False
    assert _refusals(logs) == ["insufficient_space"]
    assert asked == [both]
    assert films.path(GERMAN).read_bytes() == content

    monkeypatch.setattr(join, "read_storage", lambda _root: StorageStatus(10**12, reserve + both))
    assert await films.join(english) is False
    assert await films.languages(GERMAN) == ["deu", "eng"]


@pytest.mark.parametrize("change", ["linked", "grown", "symlink", "missing", "replaced_folder"])
async def test_files_that_changed_after_their_download_are_not_joined(
    films: Films, change: str
) -> None:
    german, english = await films.pair()
    english_file = films.path(ENGLISH)
    content = films.path(GERMAN).read_bytes()
    elsewhere = films.root / "elsewhere.mp4"
    match change:
        case "linked":
            os.link(english_file, elsewhere)
        case "grown":
            with english_file.open("ab") as file:
                file.write(b"\0")
        case "symlink":
            english_file.rename(elsewhere)
            english_file.symlink_to(elsewhere)
        case "missing":
            english_file.unlink()
        case "replaced_folder":
            folder = english_file.parent
            folder.rename(films.root / "moved")
            folder.symlink_to(films.root / "moved")
    with capture_logs() as logs:
        assert await films.join(english) is False
    expected = "file_unavailable" if change == "missing" else "file_unsafe_path"
    assert _refusals(logs) == [expected]
    assert films.path(GERMAN).read_bytes() == content
    assert await films.partners(german, english) == [None, None]


async def test_a_file_replaced_while_it_is_probed_is_not_joined(
    films: Films, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FFprobe opens a file by its name; the name must still lead to the
    file checked afterwards. FFmpeg itself reads only the open descriptors."""
    german, english = await films.pair()
    english_file = films.path(ENGLISH)
    probed: list[str] = []

    def replace(path: str) -> None:
        real = os.path.realpath(path)
        probed.append(real)
        if real == str(english_file):
            planted = english_file.with_name("planted")
            shutil.copyfile(english_file, planted)
            planted.rename(english_file)

    async def analyze_then_replace(path: Any, **options: Any) -> Any:
        analysis = await analyze_file(path, **options)
        replace(path)
        return analysis

    monkeypatch.setattr(join, "analyze_file", analyze_then_replace)
    content = films.path(GERMAN).read_bytes()
    with capture_logs() as logs:
        assert await films.join(english) is False
    assert _refusals(logs) == ["file_changed"]
    assert probed == [str(films.path(GERMAN)), str(english_file)]
    assert films.path(GERMAN).read_bytes() == content
    assert await films.partners(german, english) == [None, None]


async def test_a_failed_ffmpeg_run_leaves_nothing_behind(
    films: Films, monkeypatch: pytest.MonkeyPatch
) -> None:
    german, english = await films.pair()

    async def half_written(command: FfmpegCommand, *, time_limit: float) -> Any:
        assert time_limit > 0
        (output_fd,) = command.pass_fds[-1:]
        os.write(output_fd, b"half a film")
        raise TranscodeError("FFmpeg failed with exit status 1")

    monkeypatch.setattr(join, "run_ffmpeg", half_written)
    content = films.path(GERMAN).read_bytes()
    with capture_logs() as logs:
        assert await films.join(english) is False
    assert _refusals(logs) == ["ffmpeg_failed"]
    assert films.path(GERMAN).read_bytes() == content
    assert films.staged() == []
    assert await films.partners(german, english) == [None, None]


async def test_a_link_at_the_output_name_is_never_written_or_removed(
    films: Films, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Media's MG-1: FFmpeg writes only into the file created for it."""
    german, english = await films.pair()
    victim = films.root / "victim.mp4"
    victim.write_bytes(b"not to be touched")
    planted: list[Path] = []

    def plant_then_create(work_fd: int, name: str) -> int:
        os.symlink(victim, name, dir_fd=work_fd)
        planted.append(Path(f"/proc/self/fd/{work_fd}").resolve() / name)
        return create_joined_file(work_fd, name)

    monkeypatch.setattr(join, "create_joined_file", plant_then_create)
    with capture_logs() as logs:
        assert await films.join(english) is False
    assert _refusals(logs) == ["joined_file"]
    assert victim.read_bytes() == b"not to be touched"
    assert [path.is_symlink() for path in planted] == [True]
    assert await films.partners(german, english) == [None, None]


async def test_a_german_file_replaced_meanwhile_is_swapped_back(
    films: Films, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C1: the exchange takes back a file that is not the one checked."""
    german, english = await films.pair()
    real_publish = join._publish

    def replace_then_publish(files: Any, name: str) -> None:
        planted = films.path(GERMAN).with_name("planted")
        planted.write_bytes(b"someone else's film")
        planted.rename(films.path(GERMAN))
        real_publish(files, name)

    monkeypatch.setattr(join, "_publish", replace_then_publish)
    with capture_logs() as logs:
        assert await films.join(english) is False
    assert _refusals(logs) == ["german_changed"]
    assert films.path(GERMAN).read_bytes() == b"someone else's film"
    assert await films.languages(ENGLISH) == ["deu"]  # untouched (3sat's tag)
    assert await films.partners(german, english) == [None, None]
    assert films.staged() == []


async def test_a_file_system_without_exchange_joins_nothing(
    films: Films, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C1: no fallback that leaves a moment without the German file."""
    german, english = await films.pair()

    def no_exchange(src_fd: int, src: str, dst_fd: int, dst: str, flags: int) -> None:
        if flags == RENAME_EXCHANGE:
            raise OSError(errno.EINVAL, os.strerror(errno.EINVAL))
        renameat2(src_fd, src, dst_fd, dst, flags)

    monkeypatch.setattr(join, "renameat2", no_exchange)
    content = films.path(GERMAN).read_bytes()
    with capture_logs() as logs:
        assert await films.join(english) is False
    assert _refusals(logs) == ["exchange_unsupported"]
    assert films.path(GERMAN).read_bytes() == content
    assert films.path(ENGLISH).exists()
    assert await films.partners(german, english) == [None, None]
    assert films.staged() == []


@pytest.mark.parametrize("change", ["replaced", "linked", "other_owner", "renamed"])
async def test_an_original_version_that_changed_is_never_removed(
    films: Films, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """C2: the original is moved into the work directory, compared there,
    and put back without replacing anything unless it is the file checked."""
    german, english = await films.pair()
    english_file = films.path(ENGLISH)
    elsewhere = films.root / "elsewhere.mp4"
    real_remove = join._remove_original

    def change_then_remove(files: Any) -> bool:
        match change:
            case "replaced":
                planted = english_file.with_name("planted")
                planted.write_bytes(b"someone else's film")
                planted.rename(english_file)
            case "linked":
                os.link(english_file, elsewhere)
            case "other_owner":
                real_uid = os.geteuid()
                monkeypatch.setattr(os, "geteuid", lambda: real_uid + 4242)
            case "renamed":
                english_file.rename(elsewhere)
        return real_remove(files)

    monkeypatch.setattr(join, "_remove_original", change_then_remove)
    english_content = english_file.read_bytes()
    with capture_logs() as logs:
        assert await films.join(english) is False
    monkeypatch.undo()
    done = [entry for entry in logs if entry["event"] == "source_language_join_done"]
    assert [entry["original_removed"] for entry in done] == [False]
    assert await films.languages(GERMAN) == ["deu", "eng"]
    match change:
        case "replaced":
            assert english_file.read_bytes() == b"someone else's film"
        case "linked":
            assert english_file.read_bytes() == english_content
            assert elsewhere.read_bytes() == english_content
        case "other_owner":
            assert english_file.read_bytes() == english_content
        case "renamed":
            assert not english_file.exists()
            assert elsewhere.read_bytes() == english_content
    assert films.staged() == []
    assert await films.partners(german, english) == [english, german]


@pytest.mark.parametrize("point", ["ffmpeg", "published", "recorded", "cancelled"])
async def test_a_join_stopped_at_any_point_keeps_every_film(
    films: Films, monkeypatch: pytest.MonkeyPatch, point: str
) -> None:
    """C1/C4: wherever the join stops, the German name holds the German film
    or the joined one, and no sound is lost. Interrupted claims are released
    once they are stale; a finished join stays."""
    german, english = await films.pair()
    german_content = films.path(GERMAN).read_bytes()
    english_content = films.path(ENGLISH).read_bytes()

    def stop(*_args: object, **_kwargs: object) -> Any:
        raise RuntimeError(point)

    async def stop_async(*_args: object, **_kwargs: object) -> Any:
        raise asyncio.CancelledError

    match point:
        case "ffmpeg":
            monkeypatch.setattr(join, "run_ffmpeg", stop)
        case "cancelled":
            monkeypatch.setattr(join, "run_ffmpeg", stop_async)
        case "published":
            monkeypatch.setattr(join, "_remove_in_work", stop)
        case "recorded":
            monkeypatch.setattr(join, "_remove_original", stop)

    if point == "cancelled":
        with pytest.raises(asyncio.CancelledError):
            await films.join(english)
    else:
        with capture_logs() as logs:
            # The job keeps its work directory: it may hold a file that is not its own.
            assert await films.join(english) is True
        assert [entry["error"] for entry in logs if "error" in entry] == ["RuntimeError"]
    monkeypatch.undo()

    if point in ("ffmpeg", "cancelled"):
        assert films.path(GERMAN).read_bytes() == german_content
    else:
        assert await films.languages(GERMAN) == ["deu", "eng"]
    if point != "recorded":
        assert films.path(ENGLISH).read_bytes() == english_content
    # The claim stays: another worker never starts the same join meanwhile.
    assert await films.partners(german, english) == [english, german]

    async with films.sessions() as db:
        await release_stale_claims(db, str(films.root))
        await db.commit()
    assert await films.partners(german, english) == [english, german]  # not stale yet
    async with films.sessions() as db:
        await db.execute(
            update(SourceDownload).values(finished_at=SourceDownload.finished_at - STALE_AFTER)
        )
        await db.commit()
    async with films.sessions() as db:
        await release_stale_claims(db, str(films.root))
        await db.commit()

    if point == "recorded":
        # The join finished; only the original's file was left next to it.
        assert await films.partners(german, english) == [english, german]
        assert films.path(ENGLISH).read_bytes() == english_content
        return
    assert await films.partners(german, english) == [None, None]
    with capture_logs() as logs:
        assert await films.join(english) is False
    if point == "published":
        # The German name holds the joined file, not the download's own: never touched again.
        assert _refusals(logs) == ["file_unsafe_path"]
        assert films.path(ENGLISH).read_bytes() == english_content
    else:
        assert _refusals(logs) == []
        assert await films.languages(GERMAN) == ["deu", "eng"]
        assert not films.path(ENGLISH).exists()


def test_a_running_join_is_never_taken_for_an_interrupted_one() -> None:
    """LV-2: the longest join (four hashes, the merge, three probes) ends
    well before its claim counts as stale."""
    longest = 4 * join.HASH_TIME_LIMIT + join.MERGE_TIME_LIMIT + 3 * join.PROBE_TIME_LIMIT
    assert longest + 3_600 <= STALE_AFTER.total_seconds()


async def test_claims_are_exclusive(films: Films) -> None:
    """C4: one pair, one join, even when both jobs look at the same time."""
    german, english = await films.pair()
    claims = await asyncio.gather(
        claim_pair(films.sessions, films.registry, german),
        claim_pair(films.sessions, films.registry, english),
    )
    claimed = [claim for claim in claims if claim is not None]
    assert len(claimed) == 1
    pair = claimed[0]
    assert pair == Pair(
        german=Side(german, PurePosixPath(GERMAN), films.path(GERMAN).stat().st_size),
        original=Side(english, PurePosixPath(ENGLISH), films.path(ENGLISH).stat().st_size),
        language="eng",
        root=films.root,
        library_id=films.library_id,
    )
    assert await films.partners(german, english) == [english, german]


async def test_only_partners_that_point_back_are_shown(
    films: Films, create_user: UserFactory
) -> None:
    """The downloader writes ``joined_with_id`` (PJ-1): Core shows a partner
    only when both rows agree and belong to the same user."""
    german, english = await films.pair()
    other = await create_user("mina")
    stranger = await films.add(ENGLISH, "Skyfall (Englisch)", owner=other.id)
    async with films.sessions() as db:
        rows = {row.id: row for row in await db.scalars(select(SourceDownload))}
        rows[german].joined_with_id = english
        rows[english].joined_with_id = stranger
        rows[stranger].joined_with_id = english
        await db.flush()
        assert await joined_partners(db, list(rows.values())) == {}
        rows[english].joined_with_id = german
        await db.flush()
        confirmed = await joined_partners(db, list(rows.values()))
        assert confirmed == {german: english, english: german}
        out = SourceDownloadOut.of(rows[german], joined_with_id=confirmed.get(german))
        assert out.joined_with_id == english
        assert SourceDownloadOut.of(rows[stranger]).joined_with_id is None
        await db.rollback()


async def test_a_deleted_partner_leaves_the_other_download(films: Films) -> None:
    german, english = await films.pair()
    assert await films.join(english) is False
    async with films.sessions() as db:
        await db.execute(text("DELETE FROM source_downloads WHERE id = :id"), {"id": english})
        await db.commit()
    assert await films.partners(german) == [None]
    assert await films.languages(GERMAN) == ["deu", "eng"]
