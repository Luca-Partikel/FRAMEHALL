"""Path validation for local directories, including traversal attempts."""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath

import pytest

from framehall.sources.models import ItemKind
from framehall.sources.paths import (
    MAX_PATH_LENGTH,
    LocalRoot,
    PathRejectedError,
    PathRejection,
    check_relative_path,
    resolve_inside,
    safe_filename,
    scan_directory,
)


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    secret = tmp_path / "outside"
    secret.mkdir()
    (secret / "secret.mkv").write_bytes(b"secret")
    return secret


@pytest.fixture
def root(tmp_path: Path, outside: Path) -> LocalRoot:
    base = tmp_path / "media"
    (base / "Movies" / "Heat (1995)").mkdir(parents=True)
    (base / "Movies" / "Heat (1995)" / "Heat.mkv").write_bytes(b"x" * 10)
    (base / "Movies" / "notes.txt").write_text("not media")
    (base / "Music").mkdir()
    (base / "Music" / "track.flac").write_bytes(b"f")
    (base / ".hidden").mkdir()
    (base / ".hidden" / "private.mp4").write_bytes(b"h")
    (base / "Movies" / ".partial.mp4").write_bytes(b"h")
    (base / "deep" / "a" / "b" / "c").mkdir(parents=True)
    (base / "deep" / "a" / "b" / "c" / "deep.mp4").write_bytes(b"d")
    (base / "escape").symlink_to(outside, target_is_directory=True)
    (base / "escape.mkv").symlink_to(outside / "secret.mkv")
    (base / "Music" / "alias.flac").symlink_to(base / "Music" / "track.flac")
    (base / "loop").symlink_to(base, target_is_directory=True)
    os.mkfifo(base / "pipe.mp4")
    return LocalRoot.open("media", base)


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        ("..", PathRejection.TRAVERSAL),
        ("../outside", PathRejection.TRAVERSAL),
        ("Movies/../../outside", PathRejection.TRAVERSAL),
        ("Movies/..", PathRejection.TRAVERSAL),
        ("./../outside", PathRejection.TRAVERSAL),
        ("Movies/./../..", PathRejection.TRAVERSAL),
        ("/etc/passwd", PathRejection.ABSOLUTE),
        ("//etc/passwd", PathRejection.ABSOLUTE),
        ("C:/Windows", PathRejection.ABSOLUTE),
        ("c:\\Windows", PathRejection.ABSOLUTE),
        ("\\\\server\\share", PathRejection.INVALID),
        ("Movies\\..\\..\\outside", PathRejection.INVALID),
        ("Movies/\x00.mkv", PathRejection.INVALID),
        ("Movies/\n.mkv", PathRejection.INVALID),
        ("a" * 256, PathRejection.TOO_LONG),
        ("a/" * (MAX_PATH_LENGTH // 2 + 1), PathRejection.TOO_LONG),
    ],
)
def test_relative_path_attacks_are_rejected(raw: str, reason: PathRejection) -> None:
    with pytest.raises(PathRejectedError) as caught:
        check_relative_path(raw)
    assert caught.value.reason is reason
    assert raw not in str(caught.value)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", PurePosixPath()),
        (".", PurePosixPath()),
        ("Movies//Heat (1995)/", PurePosixPath("Movies/Heat (1995)")),
        ("./Movies/./Heat.mkv", PurePosixPath("Movies/Heat.mkv")),
        ("%2e%2e/secret", PurePosixPath("%2e%2e/secret")),  # no URL decoding: a literal name
        ("...", PurePosixPath("...")),
        ("Filme/Über uns.mkv", PurePosixPath("Filme/Über uns.mkv")),
    ],
)
def test_relative_paths_are_normalised(raw: str, expected: PurePosixPath) -> None:
    assert check_relative_path(raw) == expected


def test_resolve_inside_returns_real_paths(root: LocalRoot) -> None:
    assert resolve_inside(root, "Movies/Heat (1995)/Heat.mkv", expect="file").name == "Heat.mkv"
    assert resolve_inside(root, "", expect="directory") == root.path
    # a link inside the root to a file inside the root is fine
    assert resolve_inside(root, "Music/alias.flac", expect="file").name == "track.flac"


@pytest.mark.parametrize(
    ("relative", "expect", "reason"),
    [
        ("escape", "directory", PathRejection.OUTSIDE_ROOT),
        ("escape/secret.mkv", "file", PathRejection.OUTSIDE_ROOT),
        ("escape.mkv", "file", PathRejection.OUTSIDE_ROOT),
        ("pipe.mp4", "file", PathRejection.SPECIAL_FILE),
        ("Movies", "file", PathRejection.NOT_A_FILE),
        ("Music/track.flac", "directory", PathRejection.NOT_A_DIRECTORY),
        ("missing.mkv", "file", PathRejection.NOT_FOUND),
        ("%2e%2e/outside", "directory", PathRejection.NOT_FOUND),
        ("../outside", "directory", PathRejection.TRAVERSAL),
    ],
)
def test_resolve_inside_refuses_escapes_and_special_files(
    root: LocalRoot, relative: str, expect: str, reason: PathRejection
) -> None:
    with pytest.raises(PathRejectedError) as caught:
        resolve_inside(root, relative, expect=expect)  # type: ignore[arg-type]
    assert caught.value.reason is reason


def test_root_must_be_an_absolute_existing_directory(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("x")
    cases = [
        ("media", Path("relative/dir"), PathRejection.INVALID),
        ("media", tmp_path / "missing", PathRejection.NOT_FOUND),
        ("media", tmp_path / "file", PathRejection.NOT_A_DIRECTORY),
        ("Bad Name", tmp_path, PathRejection.INVALID),
    ]
    for name, path, reason in cases:
        with pytest.raises(PathRejectedError) as caught:
            LocalRoot.open(name, path)
        assert caught.value.reason is reason


@pytest.mark.parametrize(
    "system",
    ["/", "/etc", "/proc", "/proc/self", "/sys/kernel", "/usr", "/tmp"],  # noqa: S108
)
def test_system_directories_are_never_roots(system: str) -> None:
    with pytest.raises(PathRejectedError) as caught:
        LocalRoot.open("media", Path(system))
    assert caught.value.reason is PathRejection.PROTECTED


def test_roots_must_not_expose_protected_directories(tmp_path: Path) -> None:
    data = tmp_path / "srv" / "framehall"
    config = data / "config"
    config.mkdir(parents=True)
    (data / "media").mkdir()
    elsewhere = tmp_path / "nas"
    elsewhere.mkdir()
    for path in (tmp_path / "srv", data, config, config):
        with pytest.raises(PathRejectedError) as caught:
            LocalRoot.open("media", path, protected=[data, config])
        assert caught.value.reason is PathRejection.PROTECTED
    with pytest.raises(PathRejectedError):  # inside the data directory
        LocalRoot.open("media", data / "media", protected=[data])
    assert LocalRoot.open("media", elsewhere, protected=[data, config]).path == elsewhere


def test_root_through_a_symlink_is_resolved(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real", target_is_directory=True)
    assert LocalRoot.open("media", tmp_path / "link").path == tmp_path / "real"


def scanned(root: LocalRoot, relative: str = "", **overrides: object) -> list[str]:
    options: dict[str, object] = {"max_depth": 8, "include_hidden": False, "max_entries": 100}
    options.update(overrides)
    result = scan_directory(root, relative, **options)  # type: ignore[arg-type]
    return [file.relative_path for file in result.files]


def test_scan_lists_media_in_stable_order(root: LocalRoot) -> None:
    assert scanned(root) == [
        "Movies/Heat (1995)/Heat.mkv",
        "Music/alias.flac",
        "Music/track.flac",
        "deep/a/b/c/deep.mp4",
    ]


def test_scan_skips_links_outside_the_root_and_special_files(root: LocalRoot) -> None:
    result = scan_directory(root, "", max_depth=8, include_hidden=False, max_entries=100)
    paths = [file.relative_path for file in result.files]
    assert not any("secret" in path or "escape" in path or "pipe" in path for path in paths)
    assert result.skipped == 3  # escape, escape.mkv, pipe.mp4
    assert not result.truncated


def test_scan_details(root: LocalRoot) -> None:
    result = scan_directory(root, "Movies", max_depth=8, include_hidden=False, max_entries=100)
    (heat,) = result.files
    assert heat.kind is ItemKind.VIDEO
    assert heat.size_bytes == 10
    assert heat.modified_at.utcoffset() is not None


def test_scan_options(root: LocalRoot) -> None:
    assert "Movies/.partial.mp4" in scanned(root, include_hidden=True)
    assert ".hidden/private.mp4" in scanned(root, include_hidden=True)
    assert scanned(root, "deep", max_depth=2) == []
    assert scanned(root, "deep", max_depth=3) == ["deep/a/b/c/deep.mp4"]
    assert scanned(root, max_depth=0) == []
    result = scan_directory(root, "", max_depth=8, include_hidden=False, max_entries=2)
    assert len(result.files) == 2
    assert result.truncated


def test_scan_of_a_subdirectory_reports_paths_from_the_root(root: LocalRoot) -> None:
    assert scanned(root, "Music") == ["Music/alias.flac", "Music/track.flac"]


def test_scan_refuses_traversal(root: LocalRoot) -> None:
    with pytest.raises(PathRejectedError) as caught:
        scanned(root, "../outside")
    assert caught.value.reason is PathRejection.TRAVERSAL
    with pytest.raises(PathRejectedError) as caught:
        scanned(root, "escape")
    assert caught.value.reason is PathRejection.OUTSIDE_ROOT


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Heat (1995).mkv", "Heat (1995).mkv"),
        ("../../etc/passwd", "passwd"),
        ("..\\..\\boot.ini", "boot.ini"),
        ("/absolute/movie.mp4", "movie.mp4"),
        (".htaccess", "htaccess"),
        ("..", "download"),
        ("", "download"),
        ("movie.mp4. ", "movie.mp4"),
        ('a:b*c?"d<e>f|g.mkv', "a_b_c__d_e_f_g.mkv"),
        ("bad\x00name\x1f.mp4", "bad_name_.mp4"),
        ("CON.mp4", "_CON.mp4"),
        ("lpt1", "_lpt1"),
        ("Cafe\u0301.mp3", "Café.mp3"),
        ("film\u202evkm.exe", "filmvkm.exe"),  # right-to-left override dropped
        ("zero\u200bwidth.mp4", "zerowidth.mp4"),
    ],
)
def test_safe_filename(raw: str, expected: str) -> None:
    assert safe_filename(raw) == expected


def test_safe_filename_limits_length_and_keeps_extension() -> None:
    name = safe_filename("ä" * 300 + ".mkv")
    assert name.endswith(".mkv")
    assert len(name.encode()) <= 255
    assert len(safe_filename("x" * 300 + ".mkv", max_bytes=250).encode()) <= 250
