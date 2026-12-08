"""Library roots and the folder picker (Security LR-1 to LR-3), without HTTP."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from framehall.config import Settings
from framehall.library.roots import (
    InvalidLibraryRootError,
    is_within,
    list_folders,
    media_roots,
    overlaps,
    resolve_library_root,
)
from tests.conftest import SettingsFactory


def test_containment_is_by_path_components() -> None:
    root = Path("/srv/media")
    assert is_within(Path("/srv/media"), root)
    assert is_within(Path("/srv/media/Filme"), root)
    assert not is_within(Path("/srv/media2"), root)
    assert not is_within(Path("/srv/media2/Filme"), root)
    assert not is_within(Path("/srv"), root)
    assert overlaps(Path("/srv"), root)
    assert overlaps(root, Path("/srv/media/Filme"))
    assert not overlaps(root, Path("/srv/media-old"))


def test_a_root_must_be_an_existing_directory_inside_the_media_roots(
    settings: Settings, media_dir: Path, tmp_path: Path
) -> None:
    (media_dir / "Filme").mkdir()
    assert resolve_library_root(str(media_dir / "Filme"), settings) == media_dir / "Filme"
    assert resolve_library_root(str(media_dir), settings) == media_dir
    # "media2" starts with the same characters but is not inside "media".
    (tmp_path / "media2").mkdir()
    (media_dir / "file.mkv").write_bytes(b"x")
    refused = [
        str(tmp_path / "media2"),
        str(media_dir / "missing"),
        str(media_dir / "file.mkv"),
        str(tmp_path),
        "/etc",
        "relative/path",
        "",
        str(media_dir / "Filme") + "\x00",
        str(media_dir / ".." / "media2"),
    ]
    messages = set()
    for raw in refused:
        with pytest.raises(InvalidLibraryRootError) as caught:
            resolve_library_root(raw, settings)
        messages.add((caught.value.status, caught.value.code, caught.value.detail))
    # Outside, missing and not a folder look the same to the caller.
    assert messages == {
        (
            422,
            "invalid_library_root",
            InvalidLibraryRootError().detail,
        )
    }


def test_a_symlink_out_of_the_media_roots_is_refused(
    settings: Settings, media_dir: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "secret"
    outside.mkdir()
    (media_dir / "link").symlink_to(outside)
    with pytest.raises(InvalidLibraryRootError):
        resolve_library_root(str(media_dir / "link"), settings)
    inside = media_dir / "Filme"
    inside.mkdir()
    (media_dir / "alias").symlink_to(inside)
    # Stored as the resolved path.
    assert resolve_library_root(str(media_dir / "alias"), settings) == inside


def test_unreadable_folders_are_refused(settings: Settings, media_dir: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root reads every folder")
    locked = media_dir / "locked"
    locked.mkdir(mode=0o000)
    try:
        with pytest.raises(InvalidLibraryRootError):
            resolve_library_root(str(locked), settings)
    finally:
        locked.chmod(0o700)


def test_framehall_folders_are_never_roots(make_settings: SettingsFactory, tmp_path: Path) -> None:
    data = tmp_path / "data"
    for name in ("media", "cache", "config"):
        (data / name).mkdir(parents=True)
    (data / "media" / "Filme").mkdir()
    settings = make_settings(data_dir=data, config_dir=data / "config", media_roots=[data])
    # The data directory contains FRAMEHALL's own folders: it is no media root at all.
    assert media_roots(settings) == []
    with pytest.raises(InvalidLibraryRootError):
        resolve_library_root(str(data / "media" / "Filme"), settings)

    settings = make_settings(
        data_dir=data, config_dir=data / "config", media_roots=[data / "media", data / "cache"]
    )
    assert media_roots(settings) == [(data / "media").resolve()]
    assert (
        resolve_library_root(str(data / "media" / "Filme"), settings)
        == (data / "media" / "Filme").resolve()
    )
    with pytest.raises(InvalidLibraryRootError):
        resolve_library_root(str(data / "cache"), settings)


def test_the_source_manager_folders_are_never_roots(
    make_settings: SettingsFactory, tmp_path: Path
) -> None:
    data = tmp_path / "data"
    for name in ("downloads", "sources"):
        (data / name / "Filme").mkdir(parents=True)
    settings = make_settings(
        data_dir=data,
        config_dir=tmp_path / "config",
        media_roots=[data / "downloads", data / "sources"],
    )
    assert media_roots(settings) == []
    for name in ("downloads", "sources"):
        with pytest.raises(InvalidLibraryRootError):
            resolve_library_root(str(data / name / "Filme"), settings)


def test_media_roots_setting(make_settings: SettingsFactory, tmp_path: Path) -> None:
    settings = make_settings(media_roots=f" {tmp_path}/a , {tmp_path}/b,{tmp_path}/a ")
    assert settings.media_roots == [tmp_path / "a", tmp_path / "b"]
    with pytest.raises(ValueError, match="absolute"):
        make_settings(media_roots="relative/media")
    assert make_settings().media_roots == [Path("/srv/framehall/media")]


def test_folder_picker_lists_only_folders_inside_the_roots(
    settings: Settings, media_dir: Path, tmp_path: Path
) -> None:
    for name in ("Serien", "filme", "Musik", ".snapshots"):
        (media_dir / name).mkdir()
    (media_dir / "movie.mkv").write_bytes(b"x")
    (media_dir / "fifo").mkdir()
    os.mkfifo(media_dir / "a-pipe")
    outside = tmp_path / "outside"
    outside.mkdir()
    (media_dir / "escape").symlink_to(outside)
    (media_dir / "shortcut").symlink_to(media_dir / "Musik")
    (media_dir / "dangling").symlink_to(media_dir / "gone")

    top = list_folders(None, settings)
    assert [folder.path for folder in top.folders] == [str(media_dir)]
    assert top.path is None

    page = list_folders(str(media_dir), settings)
    assert [folder.name for folder in page.folders] == [
        "fifo",
        "filme",
        "Musik",
        "Serien",
        "shortcut",
    ]
    assert page.folders[1].path == str(media_dir / "filme")
    assert page.parent is None  # a media root has no parent to go to
    assert page.next_cursor is None

    inner = list_folders(str(media_dir / "Serien"), settings)
    assert inner.parent == str(media_dir)
    assert inner.folders == []

    with pytest.raises(InvalidLibraryRootError):
        list_folders(str(outside), settings)
    with pytest.raises(InvalidLibraryRootError):
        list_folders(str(media_dir / "escape"), settings)
    with pytest.raises(InvalidLibraryRootError):
        list_folders(str(media_dir / "nothing-here"), settings)


def test_folder_picker_pages(settings: Settings, media_dir: Path) -> None:
    for number in range(7):
        (media_dir / f"Ordner {number}").mkdir()
    first = list_folders(str(media_dir), settings, limit=3)
    assert [folder.name for folder in first.folders] == ["Ordner 0", "Ordner 1", "Ordner 2"]
    assert first.next_cursor == "Ordner 2"
    second = list_folders(str(media_dir), settings, after=first.next_cursor, limit=3)
    assert [folder.name for folder in second.folders] == ["Ordner 3", "Ordner 4", "Ordner 5"]
    last = list_folders(str(media_dir), settings, after=second.next_cursor, limit=3)
    assert [folder.name for folder in last.folders] == ["Ordner 6"]
    assert last.next_cursor is None


def test_folder_picker_skips_names_that_are_not_utf8(settings: Settings, media_dir: Path) -> None:
    os.mkdir(os.fsencode(media_dir) + b"/caf\xe9")
    (media_dir / "Café").mkdir()
    page = list_folders(str(media_dir), settings)
    assert [folder.name for folder in page.folders] == ["Café"]
