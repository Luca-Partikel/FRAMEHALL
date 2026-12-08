"""Work directories of running downloads and the step that puts a finished
file into its destination folder (security review notes S5-1, S5-2, DJ-1,
DJ-2, IR-3 to IR-5).

A destination root is the downloads folder or an import root inside a
library. Every attempt of a download writes into
``<root>/.framehall-staging/<download id>/``: inside the root, so the
finished file is moved with a hard link on the same file system (a rename
between two bind mounts fails with ``EXDEV`` even on one disk), and in a dot
folder, which the library scanner skips. Retries and resumed attempts use
the same work directory and continue its partial files.

Share users may be able to write in an import root, and yt-dlp opens files
by name. So:

- Folders are opened one component at a time relative to the descriptor of
  the folder above, with ``O_NOFOLLOW``: a link planted in place of a folder
  is refused, not followed.
- The staging folder and the work directory must be owned by this process's
  user with mode 0700, checked with ``fstat`` on the open descriptor.
- Before an attempt resumes, every file in the work directory must be a
  regular file of ours with one link (``check_work_directory``); a hard link
  to someone else's file would otherwise be appended to and published.
- An attempt holds its work directory open (``hold_work_directory``) and
  gives the provider ``/proc/<pid>/fd/<n>`` instead of the folder's path
  (DJ-7c): that path names the opened folder itself, so renaming or
  replacing the root or a folder above it while a download runs cannot
  redirect what the provider, or a program it starts as this user, writes.
- The finished file is checked the same way from an open descriptor, made
  mode 0640 and hard-linked into place, never replacing a file.
- When a check fails, nothing is deleted.
"""

from __future__ import annotations

import ctypes
import errno
import os
import shutil
import stat
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

from framehall.sources.errors import DestinationError
from framehall.sources.paths import MAX_NAME_BYTES

STAGING_FOLDER: Final = ".framehall-staging"
PARTIAL_SUFFIXES: Final = (".part", ".part.validator", ".ytdl")
MAX_NAME_CLASHES: Final = 99
MAX_WORK_DEPTH: Final = 3
FILE_MODE: Final = 0o640
FOLDER_MODE: Final = 0o750
PRIVATE_MODE: Final = 0o700
# Names the library scanner reads as artwork or metadata (IR-5).
SIDECAR_STEMS: Final = frozenset({"poster", "folder", "fanart", "cover", "banner", "logo", "thumb"})
_ID_CHARACTERS: Final = frozenset("0123456789abcdef-")

type RootIdentity = tuple[int, int]
"""``(st_dev, st_ino)`` of an import root as Core sees it (IR-10)."""
_DIRECTORY_FLAGS: Final = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE_FLAGS: Final = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK | os.O_NOCTTY


def _unsafe() -> DestinationError:
    return DestinationError("unsafe_path")


def _open_directory(name: str | Path, *, dir_fd: int | None = None) -> int:
    try:
        return os.open(name, _DIRECTORY_FLAGS, dir_fd=dir_fd)
    except FileNotFoundError:
        raise DestinationError("unavailable") from None
    except OSError as error:
        if error.errno in (errno.ELOOP, errno.ENOTDIR):
            raise _unsafe() from None
        raise


def _check_name(name: str) -> str:
    if (
        name in ("", ".", "..")
        or "/" in name
        or "\\" in name
        or not name.isprintable()
        or len(name.encode("utf-8")) > MAX_NAME_BYTES
    ):
        raise _unsafe()
    return name


def _check_private(fd: int) -> None:
    """A folder of this process's user that nobody else can enter (DJ-1)."""
    info = os.fstat(fd)
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or stat.S_IMODE(info.st_mode) != PRIVATE_MODE
    ):
        raise _unsafe()


def _open_child(parent_fd: int, name: str, *, create: bool, private: bool) -> int:
    _check_name(name)
    if create:
        try:
            os.mkdir(name, PRIVATE_MODE if private else FOLDER_MODE, dir_fd=parent_fd)
        except FileExistsError:
            pass
        except OSError as error:
            if error.errno == errno.EXDEV:  # pragma: no cover - only on odd mounts
                raise DestinationError("cross_device") from None
            raise
    fd = _open_directory(name, dir_fd=parent_fd)
    if private:
        try:
            _check_private(fd)
        except BaseException:
            os.close(fd)
            raise
    return fd


@contextmanager
def open_root(root: Path, identity: RootIdentity | None = None) -> Iterator[int]:
    """A descriptor of the destination root, which must be a real folder.

    ``root`` is the path stored with the download; a link in its place, or a
    root that no longer resolves to itself, is refused. ``identity`` is the
    device and inode Core recorded for an import root (IR-10): a mounted
    folder that is not that one is refused with ``import_root_changed``
    before anything is written.

    A root that others may write to is refused with ``writable_by_others``
    unless it has the sticky bit (DJ-7): providers write into the work
    directory by name, and whoever can rename entries in the root could swap
    the staging folder for a link while a download runs. The sticky bit does
    not hold back the folder's owner, so the root must also belong to this
    process's user or to root (DJ-7b), else ``root_not_owned``.
    """
    if not root.is_absolute():
        raise _unsafe()
    try:
        if root.resolve(strict=True) != root:
            raise _unsafe()
    except FileNotFoundError:
        raise DestinationError("unavailable") from None
    fd = _open_directory(root)
    try:
        info = os.fstat(fd)
        if identity is not None and (info.st_dev, info.st_ino) != identity:
            raise DestinationError("import_root_changed")
        if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH) and not info.st_mode & stat.S_ISVTX:
            raise DestinationError("writable_by_others")
        if info.st_uid not in {os.geteuid(), 0}:
            raise DestinationError("root_not_owned")
        yield fd
    finally:
        os.close(fd)


def _check_id(download_id: str) -> str:
    if not 1 <= len(download_id) <= 64 or not set(download_id) <= _ID_CHARACTERS:
        msg = "download ids are UUIDs"
        raise ValueError(msg)
    return download_id


@contextmanager
def _open_work(
    root: Path, download_id: str, *, create: bool, identity: RootIdentity | None
) -> Iterator[tuple[int, int, int]]:
    """Descriptors of the root, the staging folder and the work directory, all checked."""
    name = _check_id(download_id)
    with ExitStack() as stack, open_root(root, identity) as root_fd:
        staging_fd = _open_child(root_fd, STAGING_FOLDER, create=create, private=True)
        stack.callback(os.close, staging_fd)
        work_fd = _open_child(staging_fd, name, create=create, private=True)
        stack.callback(os.close, work_fd)
        yield root_fd, staging_fd, work_fd


def work_directory(root: Path, download_id: str, identity: RootIdentity | None = None) -> Path:
    """Create (or reuse) the private work directory of a download; return its path."""
    with _open_work(root, download_id, create=True, identity=identity):
        return root / STAGING_FOLDER / download_id


@contextmanager
def hold_work_directory(
    root: Path, download_id: str, identity: RootIdentity | None = None
) -> Iterator[Path]:
    """Create (or reuse) a download's work directory and keep it open (DJ-7c).

    Checks its contents as :func:`check_work_directory` does, then yields
    ``/proc/<pid>/fd/<n>`` of the open folder, valid until the block ends.
    Without such paths (no ``/proc``) it fails closed with
    ``descriptor_paths_unavailable``.
    """
    with _open_work(root, download_id, create=True, identity=identity) as (_, _, work_fd):
        _check_tree(work_fd, 0)
        held = os.dup(work_fd)
    try:
        path = Path(f"/proc/{os.getpid()}/fd/{held}")
        opened = os.fstat(held)
        try:
            named = os.stat(path)
        except OSError:
            raise DestinationError("descriptor_paths_unavailable") from None
        if (named.st_dev, named.st_ino) != (opened.st_dev, opened.st_ino):
            raise DestinationError("descriptor_paths_unavailable")
        yield path
    finally:
        os.close(held)


def _check_own_file(info: os.stat_result) -> None:
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1:
        raise _unsafe()


def _check_tree(fd: int, depth: int) -> None:
    for entry in os.scandir(fd):
        info = entry.stat(follow_symlinks=False)
        if stat.S_ISDIR(info.st_mode):
            if depth >= MAX_WORK_DEPTH or info.st_uid != os.geteuid():
                raise _unsafe()
            child = _open_directory(entry.name, dir_fd=fd)
            try:
                _check_tree(child, depth + 1)
            finally:
                os.close(child)
        else:
            _check_own_file(info)


def check_work_directory(
    root: Path, download_id: str, identity: RootIdentity | None = None
) -> None:
    """Before an attempt resumes: everything in the work directory is ours (DJ-1).

    Every file must be a regular file of this process's user with a single
    link, every folder ours; links and other file types are refused.
    """
    with _open_work(root, download_id, create=False, identity=identity) as (_, _, work_fd):
        _check_tree(work_fd, 0)


def finished_file(directory: Path) -> Path | None:
    """The finished file in a work directory, if the provider has produced one.

    Providers write partial files with a ``.part`` suffix (YouTube: in its
    own staging folder) and give the finished file its final name only when
    it is complete. Anything else (two finished files, a link) is refused.
    """
    found: list[Path] = []
    try:
        entries = list(os.scandir(directory))
    except FileNotFoundError:
        return None
    for entry in entries:
        if entry.name.startswith(".") or entry.name.endswith(PARTIAL_SUFFIXES):
            continue
        if entry.is_dir(follow_symlinks=False):
            continue
        if not entry.is_file(follow_symlinks=False):
            raise _unsafe()
        found.append(Path(entry.path))
    if len(found) > 1:
        raise _unsafe()
    return found[0] if found else None


def _check_stem(target_stem: PurePosixPath) -> tuple[str, ...]:
    parts = target_stem.parts
    if not parts or target_stem.is_absolute():
        raise _unsafe()
    for part in parts:
        _check_name(part)
        if part.startswith("."):
            raise _unsafe()  # hidden from the library scanner (IR-5)
    if parts[-1].lower() in SIDECAR_STEMS:
        raise _unsafe()
    return parts


def _candidates(stem: str, extension: str) -> Iterator[str]:
    for number in range(1, MAX_NAME_CLASHES + 1):
        name = stem if number == 1 else f"{stem} ({number})"
        yield _check_name(f"{name}{extension}")


def place(
    root: Path,
    download_id: str,
    source: Path,
    target_stem: PurePosixPath,
    extension: str,
    identity: RootIdentity | None = None,
) -> PurePosixPath:
    """Link the finished ``source`` to ``<root>/<target_stem><extension>``.

    ``source`` must be directly in the download's work directory (by path or
    through :func:`hold_work_directory`; the folder opened from ``root`` must
    be the same one), and ``extension`` comes from probing the file, not from
    the provider (IR-5).
    Creates the template's folders one at a time without following links
    (S5-1). An existing file is never replaced: the name gets `` (2)``,
    `` (3)`` and so on (DJ-2). Returns the path relative to the root.
    """
    parts = _check_stem(target_stem)
    if extension and (not extension.startswith(".") or not extension[1:].isalnum()):
        raise _unsafe()
    work = _open_work(root, download_id, create=False, identity=identity)
    with ExitStack() as stack, work as (root_fd, _, work_fd):
        try:
            folder = os.stat(source.parent)
        except OSError:
            raise _unsafe() from None
        opened_work = os.fstat(work_fd)
        if (folder.st_dev, folder.st_ino) != (opened_work.st_dev, opened_work.st_ino):
            raise _unsafe()  # the root or a folder above it was replaced meanwhile
        file_fd = os.open(source.name, _FILE_FLAGS, dir_fd=work_fd)
        stack.callback(os.close, file_fd)
        opened = os.fstat(file_fd)
        _check_own_file(opened)
        os.fchmod(file_fd, FILE_MODE)
        folder_fd = root_fd
        for part in parts[:-1]:
            folder_fd = _open_child(folder_fd, part, create=True, private=False)
            stack.callback(os.close, folder_fd)
        for name in _candidates(parts[-1], extension):
            outcome = _link(source.name, work_fd, name, folder_fd)
            if outcome != "exists":
                break
        else:
            raise DestinationError("name_clash")
        placed = os.stat(name, dir_fd=folder_fd, follow_symlinks=False)
        if (placed.st_dev, placed.st_ino) != (opened.st_dev, opened.st_ino):
            raise _unsafe()  # pragma: no cover - only if swapped in between
        if outcome == "linked":
            os.unlink(source.name, dir_fd=work_fd)
    return PurePosixPath(*parts[:-1], name)


def _link(source: str, source_fd: int, target: str, target_fd: int) -> str:
    """Hard-link without replacing: ``linked``, ``renamed`` or ``exists``."""
    try:
        os.link(source, target, src_dir_fd=source_fd, dst_dir_fd=target_fd, follow_symlinks=False)
    except FileExistsError:
        return "exists"
    except OSError as error:
        if error.errno == errno.EXDEV:
            raise DestinationError("cross_device") from None
        if error.errno not in (errno.EPERM, errno.EOPNOTSUPP, errno.EMLINK):
            raise
        # File systems without hard links (some network shares). There is no
        # rename that refuses to replace in the standard library, so a file
        # created between this check and the rename would be replaced.
        try:
            os.stat(target, dir_fd=target_fd, follow_symlinks=False)
        except FileNotFoundError:
            os.rename(source, target, src_dir_fd=source_fd, dst_dir_fd=target_fd)
            return "renamed"
        return "exists"
    return "linked"


def remove_work_directory(
    root: Path, download_id: str, identity: RootIdentity | None = None
) -> None:
    """Delete a download's work directory and its partial files, if any.

    Only a work directory that passes the ownership checks is removed, with
    a descriptor-based ``rmtree`` that never follows links (IR-3).
    """
    name = _check_id(download_id)
    try:
        with _open_work(root, download_id, create=False, identity=identity) as (_, staging_fd, _):
            # rmtree with dir_fd never follows links (``rmtree.avoids_symlink_attacks``).
            shutil.rmtree(name, dir_fd=staging_fd)
    except DestinationError as error:
        if error.reason != "unavailable":
            raise


# Joining language versions (docs/sources/LANGUAGE_VERSIONS.md)

RENAME_NOREPLACE: Final = 1
RENAME_EXCHANGE: Final = 2
_libc = ctypes.CDLL(None, use_errno=True)
_renameat2 = getattr(_libc, "renameat2", None)
if _renameat2 is not None:
    _renameat2.argtypes = (
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    )
    _renameat2.restype = ctypes.c_int


def renameat2(src_dir_fd: int, src: str, dst_dir_fd: int, dst: str, flags: int) -> None:
    """Linux ``renameat2``: with :data:`RENAME_EXCHANGE` two names swap their
    files atomically, with :data:`RENAME_NOREPLACE` an existing target is
    never replaced (``FileExistsError``). Raises ``OSError`` with ``ENOSYS``
    where the C library has no such call, ``EINVAL`` where the file system
    does not support the flag."""
    if _renameat2 is None:
        raise OSError(errno.ENOSYS, os.strerror(errno.ENOSYS))
    result = _renameat2(
        src_dir_fd, os.fsencode(_check_name(src)), dst_dir_fd, os.fsencode(_check_name(dst)), flags
    )
    if result != 0:
        code = ctypes.get_errno()
        if code == errno.EEXIST:
            raise FileExistsError(code, os.strerror(code), dst)
        raise OSError(code, os.strerror(code))


@dataclass(frozen=True, slots=True)
class FileIdentity:
    """What a placed file was when it was checked: compared again before it
    is moved or removed (security conditions C1 and C2)."""

    device: int
    inode: int
    size: int
    owner: int

    @classmethod
    def of(cls, info: os.stat_result) -> FileIdentity:
        return cls(info.st_dev, info.st_ino, info.st_size, info.st_uid)

    def matches(self, info: os.stat_result) -> bool:
        return (
            stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1
            and FileIdentity.of(info) == self
            and info.st_uid == os.geteuid()
        )


@dataclass(frozen=True, slots=True)
class PlacedFile:
    """A file the downloader placed, opened without following links."""

    folder_fd: int
    name: str
    file_fd: int
    identity: FileIdentity


@contextmanager
def open_placed(root_fd: int, relative: PurePosixPath, size: int) -> Iterator[PlacedFile]:
    """The file at ``relative`` below the root, if it is still the one the
    downloader placed: a regular file of this user with one link and the
    recorded ``size``, reached without following links. Else ``unsafe_path``
    (a file that was moved, replaced, linked or changed is never touched)."""
    parts = relative.parts
    if not parts or relative.is_absolute():
        raise _unsafe()
    with ExitStack() as stack:
        folder_fd = os.dup(root_fd)
        stack.callback(os.close, folder_fd)
        for part in parts[:-1]:
            folder_fd = _open_child(folder_fd, part, create=False, private=False)
            stack.callback(os.close, folder_fd)
        name = _check_name(parts[-1])
        try:
            file_fd = os.open(name, _FILE_FLAGS, dir_fd=folder_fd)
        except FileNotFoundError:
            raise DestinationError("unavailable") from None
        except OSError as error:
            if error.errno == errno.ELOOP:
                raise _unsafe() from None
            raise
        stack.callback(os.close, file_fd)
        info = os.fstat(file_fd)
        identity = FileIdentity.of(info)
        if not identity.matches(info) or info.st_size != size:
            raise _unsafe()
        yield PlacedFile(folder_fd, name, file_fd, identity)


def open_held_work(held: Path) -> int:
    """A descriptor of a held work directory (``/proc/<pid>/fd/<n>``, see
    :func:`hold_work_directory`), checked to be private to this user."""
    fd = os.open(held, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        _check_private(fd)
    except BaseException:
        os.close(fd)
        raise
    return fd


def identity_in(folder_fd: int, name: str) -> os.stat_result:
    """``fstat`` of ``name`` in ``folder_fd``, opened without following links."""
    fd = os.open(_check_name(name), _FILE_FLAGS, dir_fd=folder_fd)
    try:
        return os.fstat(fd)
    finally:
        os.close(fd)


def put_back(work_fd: int, name: str, folder_fd: int, original: str) -> str:
    """Move a file that turned out not to be ours back into its folder,
    never replacing anything: under its name, or ``<stem> (2)…`` if that was
    taken meanwhile. Returns the name it got."""
    stem, dot, extension = original.rpartition(".")
    if not dot:
        stem, extension = original, ""
    suffix = f".{extension}" if extension else ""
    for candidate in _candidates(stem, suffix):
        try:
            renameat2(work_fd, name, folder_fd, candidate, RENAME_NOREPLACE)
        except FileExistsError:
            continue
        return candidate
    raise DestinationError("name_clash")
