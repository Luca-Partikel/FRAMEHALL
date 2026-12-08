from __future__ import annotations

import os
from pathlib import Path

import pytest

from framehall.media import MediaFileNotFoundError, MediaPathError, resolve_media_file


@pytest.fixture
def root(tmp_path: Path) -> Path:
    library = tmp_path / "library"
    (library / "Movies").mkdir(parents=True)
    return library


@pytest.fixture
def movie(root: Path) -> Path:
    path = root / "Movies" / "film.mkv"
    path.write_bytes(b"media")
    return path


def test_file_inside_a_root(root: Path, movie: Path) -> None:
    assert resolve_media_file(movie, [root]) == movie.resolve()
    assert resolve_media_file(str(movie), [Path("/nonexistent-root"), root]) == movie.resolve()


def test_file_outside_every_root(tmp_path: Path, root: Path) -> None:
    other = tmp_path / "secret.mkv"
    other.write_bytes(b"x")
    with pytest.raises(MediaPathError, match="outside the library roots"):
        resolve_media_file(other, [root])


def test_parent_traversal_is_resolved_first(tmp_path: Path, root: Path) -> None:
    other = tmp_path / "secret.mkv"
    other.write_bytes(b"x")
    with pytest.raises(MediaPathError, match="outside"):
        resolve_media_file(root / "Movies" / ".." / ".." / "secret.mkv", [root])


def test_symlink_escaping_the_root(tmp_path: Path, root: Path) -> None:
    other = tmp_path / "secret.mkv"
    other.write_bytes(b"x")
    link = root / "Movies" / "innocent.mkv"
    link.symlink_to(other)
    with pytest.raises(MediaPathError, match="outside"):
        resolve_media_file(link, [root])


def test_symlinked_directory_escaping_the_root(tmp_path: Path, root: Path) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "film.mkv").write_bytes(b"x")
    (root / "linked").symlink_to(outside, target_is_directory=True)
    with pytest.raises(MediaPathError, match="outside"):
        resolve_media_file(root / "linked" / "film.mkv", [root])


def test_symlink_within_the_root(root: Path, movie: Path) -> None:
    link = root / "alias.mkv"
    link.symlink_to(movie)
    assert resolve_media_file(link, [root]) == movie.resolve()


def test_root_given_through_a_symlink(tmp_path: Path, root: Path, movie: Path) -> None:
    alias = tmp_path / "alias-root"
    alias.symlink_to(root, target_is_directory=True)
    assert resolve_media_file(alias / "Movies" / "film.mkv", [alias]) == movie.resolve()


def test_missing_file(root: Path) -> None:
    with pytest.raises(MediaFileNotFoundError):
        resolve_media_file(root / "missing.mkv", [root])


def test_dangling_symlink(root: Path) -> None:
    link = root / "dangling.mkv"
    link.symlink_to(root / "nowhere.mkv")
    with pytest.raises(MediaFileNotFoundError):
        resolve_media_file(link, [root])


def test_symlink_loop(root: Path) -> None:
    first = root / "a.mkv"
    second = root / "b.mkv"
    first.symlink_to(second)
    second.symlink_to(first)
    with pytest.raises(MediaPathError):
        resolve_media_file(first, [root])


def test_directory_is_not_a_media_file(root: Path) -> None:
    with pytest.raises(MediaPathError, match="not a regular file"):
        resolve_media_file(root / "Movies", [root])


def test_fifo_is_not_a_media_file(root: Path) -> None:
    fifo = root / "pipe.mkv"
    os.mkfifo(fifo)
    with pytest.raises(MediaPathError, match="not a regular file"):
        resolve_media_file(fifo, [root])


@pytest.mark.parametrize("value", ["Movies/film.mkv", "film.mkv", ""])
def test_relative_paths_are_rejected(root: Path, movie: Path, value: str) -> None:
    with pytest.raises(MediaPathError, match="must be absolute"):
        resolve_media_file(value, [root])


def test_nul_character(root: Path) -> None:
    with pytest.raises(MediaPathError, match="NUL"):
        resolve_media_file(str(root) + "/film\x00.mkv", [root])


def test_no_roots(movie: Path) -> None:
    with pytest.raises(MediaPathError, match="no library roots"):
        resolve_media_file(movie, [])


def test_missing_root_allows_nothing(tmp_path: Path, movie: Path) -> None:
    with pytest.raises(MediaPathError, match="outside"):
        resolve_media_file(movie, [tmp_path / "does-not-exist"])
