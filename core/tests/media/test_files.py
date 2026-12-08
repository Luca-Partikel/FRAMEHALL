"""Opening library files for serving: roots are pinned, containment is checked at open time."""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from pathlib import Path

import pytest

from framehall.media import (
    MediaFileNotFoundError,
    MediaPathError,
    MediaRoot,
    OpenMediaFile,
    file_fingerprint,
    open_media_file,
    pin_roots,
)
from framehall.media import files as files_module
from framehall.media.paths import resolve_media_file

CONTENT = b"0123456789" * 100


def pinned(*roots: Path) -> list[MediaRoot]:
    return [MediaRoot.pin(root) for root in roots]


@pytest.fixture
def library(tmp_path: Path) -> Path:
    root = tmp_path.resolve() / "library"
    (root / "Films" / "Film (2024)").mkdir(parents=True)
    (root / "Films" / "Film (2024)" / "Film.mkv").write_bytes(CONTENT)
    return root


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    other = tmp_path.resolve() / "outside"
    (other / "Film (2024)").mkdir(parents=True)
    (other / "Film (2024)" / "Film.mkv").write_bytes(b"secret")
    (other / "passwd").write_bytes(b"root:x:0:0")
    return other


def test_opens_a_file_inside_a_root(library: Path) -> None:
    path = library / "Films" / "Film (2024)" / "Film.mkv"
    with open_media_file(path, pinned(library)) as opened:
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
    with open_media_file(path, pinned(library)) as first:
        tag = first.etag
    path.write_bytes(CONTENT + b"more")
    with open_media_file(path, pinned(library)) as second:
        assert second.etag != tag


def test_descriptor_is_not_inherited(library: Path) -> None:
    with open_media_file(library / "Films" / "Film (2024)" / "Film.mkv", pinned(library)) as opened:
        assert not os.get_inheritable(opened.fd)


def test_link_inside_the_root_is_followed(library: Path) -> None:
    link = library / "link.mkv"
    link.symlink_to(library / "Films" / "Film (2024)" / "Film.mkv")
    with open_media_file(link, pinned(library)) as opened:
        assert opened.path == (library / "Films" / "Film (2024)" / "Film.mkv").resolve()


def test_nested_roots_use_the_deepest(library: Path) -> None:
    films = library / "Films"
    with open_media_file(films / "Film (2024)" / "Film.mkv", pinned(library, films)) as opened:
        assert opened.size == len(CONTENT)


@pytest.mark.parametrize("target", ["passwd", "Film (2024)/Film.mkv"])
def test_link_out_of_the_root_is_refused(library: Path, outside: Path, target: str) -> None:
    link = library / "escape.mkv"
    link.symlink_to(outside / target)
    with pytest.raises(MediaPathError):
        open_media_file(link, pinned(library))


def test_refusals(library: Path, outside: Path) -> None:
    with pytest.raises(MediaFileNotFoundError):
        open_media_file(library / "missing.mkv", pinned(library))
    with pytest.raises(MediaPathError):
        open_media_file(outside / "passwd", pinned(library))
    with pytest.raises(MediaPathError):
        open_media_file(library / "Films", pinned(library))
    with pytest.raises(MediaPathError):
        open_media_file("Films/Film (2024)/Film.mkv", pinned(library))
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
        open_media_file(folder / "Film.mkv", pinned(library))


def test_file_swapped_for_a_link_is_refused(
    library: Path, outside: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = library / "Films" / "Film (2024)" / "Film.mkv"

    def swap() -> None:
        path.unlink()
        path.symlink_to(outside / "passwd")

    _swap_after_check(monkeypatch, swap)
    with pytest.raises(MediaPathError, match="cannot be opened"):
        open_media_file(path, pinned(library))


def test_fifo_swapped_in_does_not_block(library: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = library / "Films" / "Film (2024)" / "Film.mkv"

    def swap() -> None:
        path.unlink()
        os.mkfifo(path)

    _swap_after_check(monkeypatch, swap)
    result: list[BaseException | OpenMediaFile] = []

    def run() -> None:
        try:
            result.append(open_media_file(path, pinned(library)))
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
        open_media_file(path, pinned(library))


# Pinned roots (Security M7-3) ----------------------------------------------


def test_pin_records_the_directory(library: Path) -> None:
    root = MediaRoot.pin(library)
    info = library.stat()
    assert (root.path, root.device, root.inode) == (library, info.st_dev, info.st_ino)


def test_pin_refuses_paths_that_are_not_real(library: Path, tmp_path: Path) -> None:
    link = tmp_path.resolve() / "link"
    link.symlink_to(library, target_is_directory=True)
    for path in (
        link,  # a link as the root
        link / "Films",  # a link above the root
        Path("library"),
        library / ".." / "library",
        library / "missing",
        library / "Films" / "Film (2024)" / "Film.mkv",
    ):
        with pytest.raises(MediaPathError):
            MediaRoot.pin(path)


def test_pin_roots_resolves_links_and_leaves_out_missing_roots(
    library: Path, tmp_path: Path
) -> None:
    link = tmp_path.resolve() / "link"
    link.symlink_to(library, target_is_directory=True)
    roots = pin_roots([link, tmp_path / "missing"])
    assert [root.path for root in roots] == [library]


def _private_copy(tmp_path: Path) -> Path:
    private = tmp_path.resolve() / "private"
    (private / "Films" / "Film (2024)").mkdir(parents=True)
    (private / "Films" / "Film (2024)" / "Film.mkv").write_bytes(b"PRIVATE")
    return private


def test_root_replaced_by_a_link_is_refused(library: Path, tmp_path: Path) -> None:
    # Security probe root_link_probe.py: the library folder renamed and
    # replaced by a link to a folder with the same relative paths.
    roots = pinned(library)
    private = _private_copy(tmp_path)
    library.rename(library.with_name("library.old"))
    library.symlink_to(private, target_is_directory=True)
    with pytest.raises(MediaPathError):
        open_media_file(library / "Films" / "Film (2024)" / "Film.mkv", roots)


def test_root_replaced_by_another_folder_is_refused(library: Path, tmp_path: Path) -> None:
    roots = pinned(library)
    private = _private_copy(tmp_path)
    library.rename(library.with_name("library.old"))
    private.rename(library)
    with pytest.raises(MediaPathError, match="no longer the pinned folder"):
        open_media_file(library / "Films" / "Film (2024)" / "Film.mkv", roots)


def test_root_swapped_for_a_link_after_the_check_is_refused(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Security probe root_swap_probe.py, without the race: the swap happens
    # right after the path check.
    roots = pinned(library)
    private = _private_copy(tmp_path)

    def swap() -> None:
        library.rename(library.with_name("library.old"))
        library.symlink_to(private, target_is_directory=True)

    _swap_after_check(monkeypatch, swap)
    with pytest.raises(MediaPathError, match="without following links"):
        open_media_file(library / "Films" / "Film (2024)" / "Film.mkv", roots)


def test_link_above_the_root_swapped_in_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    share = tmp_path.resolve() / "share"
    library = share / "Movies"
    (library / "Film").mkdir(parents=True)
    (library / "Film" / "a.mkv").write_bytes(CONTENT)
    other = tmp_path.resolve() / "other"
    (other / "Movies" / "Film").mkdir(parents=True)
    (other / "Movies" / "Film" / "a.mkv").write_bytes(b"PRIVATE")
    roots = pinned(library)

    def swap() -> None:
        share.rename(share.with_name("share.old"))
        share.symlink_to(other, target_is_directory=True)

    _swap_after_check(monkeypatch, swap)
    with pytest.raises(MediaPathError):
        open_media_file(library / "Film" / "a.mkv", roots)
