"""Opening library files for serving: containment is checked at open time."""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from pathlib import Path

import pytest

from framehall.media import (
    MediaFileNotFoundError,
    MediaPathError,
    OpenMediaFile,
    file_fingerprint,
    open_media_file,
)
from framehall.media import files as files_module
from framehall.media.paths import resolve_media_file

CONTENT = b"0123456789" * 100


@pytest.fixture
def library(tmp_path: Path) -> Path:
    root = tmp_path / "library"
    (root / "Films" / "Film (2024)").mkdir(parents=True)
    (root / "Films" / "Film (2024)" / "Film.mkv").write_bytes(CONTENT)
    return root


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    other = tmp_path / "outside"
    (other / "Film (2024)").mkdir(parents=True)
    (other / "Film (2024)" / "Film.mkv").write_bytes(b"secret")
    (other / "passwd").write_bytes(b"root:x:0:0")
    return other


def test_opens_a_file_inside_a_root(library: Path) -> None:
    path = library / "Films" / "Film (2024)" / "Film.mkv"
    with open_media_file(path, [library]) as opened:
        info = path.stat()
        assert opened.path == path.resolve()
        assert opened.size == len(CONTENT)
        assert opened.mtime_ns == info.st_mtime_ns
        assert os.pread(opened.fd, 10, 5) == CONTENT[5:15]
        assert opened.fingerprint == file_fingerprint(len(CONTENT), info.st_mtime_ns)
        assert opened.etag == f'"{len(CONTENT):x}-{info.st_mtime_ns:x}"'
        assert opened.last_modified.endswith(" GMT")
    assert opened.closed
    opened.close()  # idempotent


def test_etag_changes_with_the_content(library: Path) -> None:
    path = library / "Films" / "Film (2024)" / "Film.mkv"
    with open_media_file(path, [library]) as first:
        tag = first.etag
    path.write_bytes(CONTENT + b"more")
    with open_media_file(path, [library]) as second:
        assert second.etag != tag


def test_descriptor_is_not_inherited(library: Path) -> None:
    with open_media_file(library / "Films" / "Film (2024)" / "Film.mkv", [library]) as opened:
        assert not os.get_inheritable(opened.fd)


def test_link_inside_the_root_is_followed(library: Path) -> None:
    link = library / "link.mkv"
    link.symlink_to(library / "Films" / "Film (2024)" / "Film.mkv")
    with open_media_file(link, [library]) as opened:
        assert opened.path == (library / "Films" / "Film (2024)" / "Film.mkv").resolve()


def test_nested_roots_use_the_deepest(library: Path) -> None:
    films = library / "Films"
    with open_media_file(films / "Film (2024)" / "Film.mkv", [library, films]) as opened:
        assert opened.size == len(CONTENT)


@pytest.mark.parametrize("target", ["passwd", "Film (2024)/Film.mkv"])
def test_link_out_of_the_root_is_refused(library: Path, outside: Path, target: str) -> None:
    link = library / "escape.mkv"
    link.symlink_to(outside / target)
    with pytest.raises(MediaPathError):
        open_media_file(link, [library])


def test_refusals(library: Path, outside: Path) -> None:
    with pytest.raises(MediaFileNotFoundError):
        open_media_file(library / "missing.mkv", [library])
    with pytest.raises(MediaPathError):
        open_media_file(outside / "passwd", [library])
    with pytest.raises(MediaPathError):
        open_media_file(library / "Films", [library])
    with pytest.raises(MediaPathError):
        open_media_file("Films/Film (2024)/Film.mkv", [library])
    with pytest.raises(MediaPathError):
        open_media_file(library / "Films" / "Film (2024)" / "Film.mkv", [])


def _swap_after_check(monkeypatch: pytest.MonkeyPatch, swap: Callable[[], object]) -> None:
    """Run ``swap`` right after the path check, before the open (the race window)."""
    check = resolve_media_file

    def checked_then_swapped(path: str | os.PathLike[str], roots: list[Path]) -> Path:
        real = check(path, roots)
        swap()
        return real

    monkeypatch.setattr(files_module, "resolve_media_file", checked_then_swapped)


def test_directory_swapped_for_a_link_is_refused(
    library: Path, outside: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = library / "Films" / "Film (2024)"

    def swap() -> None:
        folder.rename(library / "moved")
        folder.symlink_to(outside / "Film (2024)", target_is_directory=True)

    _swap_after_check(monkeypatch, swap)
    with pytest.raises(MediaPathError, match="cannot be opened"):
        open_media_file(folder / "Film.mkv", [library])


def test_file_swapped_for_a_link_is_refused(
    library: Path, outside: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = library / "Films" / "Film (2024)" / "Film.mkv"

    def swap() -> None:
        path.unlink()
        path.symlink_to(outside / "passwd")

    _swap_after_check(monkeypatch, swap)
    with pytest.raises(MediaPathError, match="cannot be opened"):
        open_media_file(path, [library])


def test_fifo_swapped_in_does_not_block(library: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = library / "Films" / "Film (2024)" / "Film.mkv"

    def swap() -> None:
        path.unlink()
        os.mkfifo(path)

    _swap_after_check(monkeypatch, swap)
    result: list[BaseException | OpenMediaFile] = []

    def run() -> None:
        try:
            result.append(open_media_file(path, [library]))
        except BaseException as exc:
            result.append(exc)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(timeout=5)
    assert not worker.is_alive(), "opening a FIFO blocked"
    assert isinstance(result[0], MediaPathError)
    assert "not a regular file" in str(result[0])


def test_file_removed_after_the_check(library: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = library / "Films" / "Film (2024)" / "Film.mkv"
    _swap_after_check(monkeypatch, path.unlink)
    with pytest.raises(MediaPathError):
        open_media_file(path, [library])
