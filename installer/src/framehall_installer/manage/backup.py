"""Backups of an installation (ADR-0014): the database, ``config/``, ``metadata/``, ``profiles/``.

A backup is a directory in ``<data>/backups`` (root only)::

    framehall-20261208T031500Z-manual/
        manifest.json   format, time, reason, the installation's settings
                        (image, paths, access), schema revision,
                        PostgreSQL version and a SHA-256 for every file
        database.dump   pg_dump in its custom format (compressed)
        config.tar      config/ with owners and modes: the Compose project,
                        the secrets, Core's configuration and Caddy's
                        certificate authority
        metadata.tar    metadata/ (artwork and other downloaded metadata)
        profiles.tar    profiles/ (profile pictures, which only Core
                        mounts; format 2, Security AV-3)

A format 1 backup, from before profiles/, has no profiles.tar; restoring
one leaves profiles/ as it is.

Media is not included (ADR-0014). A backup is written under a hidden name
and renamed once complete, so every listed backup is whole; a failed one
leaves nothing behind. The backups directory is on the data root's disk,
which PostgreSQL also uses, so a backup that would leave less than
``RESERVE_BYTES`` free is refused before it starts. Archives hold only
directories and regular files, none writable by group or others;
extracting one checks every entry and never follows a link, so a damaged or
crafted archive cannot write outside its destination.

A restore reads a backup through :func:`open_backup`: every file is opened
once without following links, must be root's and not writable by group or
others, and is checked against the manifest on that descriptor. Unpacking
and ``pg_restore`` read the same descriptors, so nobody can change a file
between the check and its use.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import posixpath
import shutil
import stat
import tarfile
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from types import TracebackType
from typing import Any, BinaryIO, Self

from framehall_installer import __version__
from framehall_installer.plan.commands import Commands
from framehall_installer.plan.executor import compose_argv
from framehall_installer.plan.project import compose_directory
from framehall_installer.plan.settings import InstallSettings
from framehall_installer.plan.state import StateError, settings_from_dict, settings_to_dict

FORMAT = 2
MANIFEST = "manifest.json"
DATABASE_DUMP = "database.dump"
CONFIG_ARCHIVE = "config.tar"
METADATA_ARCHIVE = "metadata.tar"
PROFILES_ARCHIVE = "profiles.tar"
# Archive name -> the directory of the data root it holds, by format.
FORMAT_ARCHIVES = {
    1: {CONFIG_ARCHIVE: "config", METADATA_ARCHIVE: "metadata"},
    2: {CONFIG_ARCHIVE: "config", METADATA_ARCHIVE: "metadata", PROFILES_ARCHIVE: "profiles"},
}
ARCHIVES = FORMAT_ARCHIVES[FORMAT]
BACKUP_FILES = (DATABASE_DUMP, *ARCHIVES)
# What a backup holds, for task titles and help texts.
BACKED_UP = "the database, config/, metadata/ and profiles/"
# Owners in the data root (deploy/scripts/init-data-root.sh): root, PostgreSQL
# and Valkey, Core, Caddy. A restored entry must have one of them.
KNOWN_OWNERS = frozenset({0, 999, 10001, 10002})
# The permission bits an archive may hold: never group or other write, never
# set-id or sticky.
ARCHIVE_MODE_BITS = 0o755
# Owner (uid, gid) and mode of each archived directory, as init-data-root.sh
# creates it: used when the directory is missing at backup time.
DIRECTORY_OWNERS = {
    "config": (0, 0, 0o755),
    "metadata": (10001, 10001, 0o750),
    "profiles": (10001, 10001, 0o750),
}
MAX_MANIFEST_BYTES = 1024 * 1024
DATABASE = "framehall"
DATABASE_USER = "framehall"
CHUNK = 1024 * 1024
# Space a backup must leave free on the data root's disk.
RESERVE_BYTES = 2 * 1024**3

Log = Callable[[str], None]


class BackupError(Exception):
    """A backup cannot be made, read or restored; the message says why."""


class BackupOwnerError(BackupError):
    """A file of a backup is not root's alone: another user could change it."""


@dataclass(frozen=True, slots=True, kw_only=True)
class BackupFile:
    name: str
    size: int
    sha256: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Manifest:
    format: int
    created_at: str
    # manual, before-update, before-restore, before-uninstall
    reason: str
    installer_version: str
    image: str | None
    schema_revision: str | None
    postgres_version: str | None
    data_root: str
    files: tuple[BackupFile, ...]
    # The installation's settings when the backup was made (no secrets):
    # what a rollback goes back to.
    settings: dict[str, Any] | None = None

    def file(self, name: str) -> BackupFile:
        for entry in self.files:
            if entry.name == name:
                return entry
        raise BackupError(f"the manifest lists no {name}")

    @property
    def size(self) -> int:
        return sum(entry.size for entry in self.files)

    @property
    def archives(self) -> dict[str, str]:
        """Archive name -> data root directory, for this backup's format."""
        return FORMAT_ARCHIVES[self.format]

    def install_settings(self) -> InstallSettings:
        """The settings the backup was made with; raises if it has none."""
        if self.settings is None:
            raise BackupError("the backup does not record the installation's settings")
        try:
            return settings_from_dict(self.settings)
        except (StateError, ValueError) as exc:
            raise BackupError(f"manifest: {exc}") from exc


@dataclass(frozen=True, slots=True, kw_only=True)
class BackupEntry:
    """A backup in the backups directory, or why it cannot be read."""

    path: str
    manifest: Manifest | None
    problem: str | None = None


def manifest_to_json(manifest: Manifest) -> str:
    data = asdict(manifest)
    data["files"] = [asdict(entry) for entry in manifest.files]
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


def _text(data: dict[str, Any], key: str, *, optional: bool = False) -> str | None:
    value = data.get(key)
    if value is None and optional:
        return None
    if not isinstance(value, str):
        raise BackupError(f"manifest: {key} is missing or not text")
    return value


def manifest_from_json(text: str) -> Manifest:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise BackupError(f"manifest: not JSON ({exc.msg})") from exc
    if not isinstance(data, dict):
        raise BackupError("manifest: not a JSON object")
    backup_format = data.get("format")
    if isinstance(backup_format, bool) or backup_format not in FORMAT_ARCHIVES:
        readable = " and ".join(str(number) for number in FORMAT_ARCHIVES)
        raise BackupError(f"manifest: format {backup_format!r}, this installer reads {readable}")
    expected = (DATABASE_DUMP, *FORMAT_ARCHIVES[backup_format])
    files = data.get("files")
    if not isinstance(files, list):
        raise BackupError("manifest: files is missing")
    entries = []
    for item in files:
        if not isinstance(item, dict):
            raise BackupError("manifest: a file entry is not an object")
        name, size, digest = item.get("name"), item.get("size"), item.get("sha256")
        if (
            not isinstance(name, str)
            or not isinstance(size, int)
            or size < 0
            or not isinstance(digest, str)
        ):
            raise BackupError("manifest: a file entry is incomplete")
        entries.append(BackupFile(name=name, size=size, sha256=digest))
    if sorted(entry.name for entry in entries) != sorted(expected):
        raise BackupError(f"manifest: files must be {', '.join(expected)}")
    settings = data.get("settings")
    if settings is not None and not isinstance(settings, dict):
        raise BackupError("manifest: settings is not an object")
    return Manifest(
        format=backup_format,
        created_at=_text(data, "created_at") or "",
        reason=_text(data, "reason") or "",
        installer_version=_text(data, "installer_version") or "",
        image=_text(data, "image", optional=True),
        schema_revision=_text(data, "schema_revision", optional=True),
        postgres_version=_text(data, "postgres_version", optional=True),
        data_root=_text(data, "data_root") or "",
        files=tuple(entries),
        settings=settings,
    )


def backups_directory(data_root: str) -> str:
    return f"{data_root.rstrip('/')}/backups"


def backup_name(created: datetime, reason: str) -> str:
    return f"framehall-{created.astimezone(UTC):%Y%m%dT%H%M%SZ}-{reason}"


def size_text(size: int) -> str:
    value = float(size)
    for unit in ("bytes", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.0f} {unit}" if unit == "bytes" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TiB"  # pragma: no cover - the loop returns


def sha256_file(path: str) -> str:
    with open(path, "rb") as handle:
        return _sha256(handle)


def _sha256(handle: BinaryIO) -> str:
    digest = hashlib.sha256()
    while chunk := handle.read(CHUNK):
        digest.update(chunk)
    return digest.hexdigest()


# --- the database ------------------------------------------------------------------------


def postgres_argv(program: str, *arguments: str) -> list[str]:
    """``program`` in the running PostgreSQL container, as its user, no TTY."""
    return compose_argv("exec", "-T", "postgres", program, *arguments)


def psql_argv(sql: str, *, database: str = DATABASE) -> list[str]:
    return postgres_argv(
        "psql",
        f"--username={DATABASE_USER}",
        f"--dbname={database}",
        "--no-psqlrc",
        "--tuples-only",
        "--no-align",
        "--set=ON_ERROR_STOP=1",
        f"--command={sql}",
    )


def start_database(commands: Commands, compose_dir: str, log: Log) -> None:
    """Start PostgreSQL alone (a no-op when the stack runs) and wait for it."""
    commands.run(
        compose_argv("up", "--detach", "--wait", "--wait-timeout", "120", "postgres"),
        cwd=compose_dir,
        on_line=log,
        timeout=300,
    )


def database_facts(commands: Commands, compose_dir: str) -> tuple[str | None, str | None]:
    """PostgreSQL's version and the schema revision (None before migrations)."""
    version = commands.output(psql_argv("SHOW server_version"), cwd=compose_dir).strip() or None
    exists = commands.output(
        psql_argv("SELECT to_regclass('public.alembic_version') IS NOT NULL"), cwd=compose_dir
    ).strip()
    revision = None
    if exists == "t":
        rows = commands.output(
            psql_argv("SELECT version_num FROM alembic_version ORDER BY 1"), cwd=compose_dir
        )
        revision = ",".join(line.strip() for line in rows.splitlines() if line.strip()) or None
    return version, revision


def database_size(commands: Commands, compose_dir: str) -> int:
    """The database's size on disk in bytes (a dump is smaller)."""
    text = commands.output(
        psql_argv(f"SELECT pg_database_size('{DATABASE}')"), cwd=compose_dir
    ).strip()
    try:
        return int(text)
    except ValueError as exc:
        raise BackupError(f"cannot read the database size: {text!r}") from exc


def directory_size(path: str) -> int:
    """Bytes in the regular files below ``path`` (links not followed)."""
    total = 0
    for directory, _, files in os.walk(path, followlinks=False):
        for name in files:
            try:
                status = os.lstat(os.path.join(directory, name))
            except FileNotFoundError:
                continue
            if stat.S_ISREG(status.st_mode):
                total += status.st_size
    return total


FreeSpace = Callable[[str], int]


def free_space(path: str) -> int:
    return shutil.disk_usage(path).free


def check_space(path: str, needed: int, free: FreeSpace | None = None) -> None:
    """Refuse a backup that would leave less than RESERVE_BYTES on the disk."""
    available = (free or free_space)(path)
    if needed + RESERVE_BYTES > available:
        raise BackupError(
            f"not enough space for a backup in {path}: it needs about {size_text(needed)} and "
            f"{size_text(RESERVE_BYTES)} must stay free for the database, "
            f"{size_text(available)} are free. Delete old backups (see 'backups') or free space."
        )


# --- archives ------------------------------------------------------------------------------


def archive_directory(
    tar_path: str,
    source: str,
    arc_root: str,
    log: Log,
    *,
    missing: tuple[int, int, int] = (0, 0, 0o755),
) -> int:
    """Write ``source`` to a new tar file as ``arc_root/...``; returns the entry count.

    Owners (numeric), modes and times are kept, without group and other
    write and without set-id and sticky bits (ARCHIVE_MODE_BITS). Links,
    sockets and devices are left out and named in the log: a restore creates
    only directories and regular files. ``missing``: owner, group and mode
    of an empty directory to record when ``source`` does not exist.
    """
    descriptor = os.open(tar_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    count = 0
    with (
        os.fdopen(descriptor, "wb") as handle,
        tarfile.open(fileobj=handle, mode="w", format=tarfile.PAX_FORMAT) as tar,
    ):
        if not os.path.isdir(source):
            # A missing directory is an empty one (metadata/ before first use).
            info = tarfile.TarInfo(arc_root)
            info.type = tarfile.DIRTYPE
            info.uid, info.gid, mode = missing
            info.mode = mode & ARCHIVE_MODE_BITS
            tar.addfile(info)
            return 1
        for directory, subdirectories, files in os.walk(source, followlinks=False):
            subdirectories.sort()
            relative = os.path.relpath(directory, source)
            base = arc_root if relative == "." else posixpath.join(arc_root, relative)
            _add_directory(tar, directory, base)
            count += 1
            for name in sorted(files) + [d for d in subdirectories if _is_link(directory, d)]:
                path = os.path.join(directory, name)
                if _add_file(tar, path, posixpath.join(base, name)):
                    count += 1
                else:
                    log(f"left out (not a regular file): {path}")
            subdirectories[:] = [d for d in subdirectories if not _is_link(directory, d)]
        handle.flush()
        os.fsync(handle.fileno())
    return count


def _is_link(directory: str, name: str) -> bool:
    return os.path.islink(os.path.join(directory, name))


def _add_directory(tar: tarfile.TarFile, path: str, arcname: str) -> None:
    status = os.stat(path)  # source itself may be a link to the directory
    info = tarfile.TarInfo(arcname)
    info.type = tarfile.DIRTYPE
    info.mode = stat.S_IMODE(status.st_mode) & ARCHIVE_MODE_BITS
    info.uid, info.gid = status.st_uid, status.st_gid
    info.mtime = int(status.st_mtime)
    tar.addfile(info)


def _add_file(tar: tarfile.TarFile, path: str, arcname: str) -> bool:
    """Add a regular file (a hard link too, as a file of its own); False otherwise."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:  # a link (ELOOP), or gone
        return False
    with os.fdopen(descriptor, "rb") as handle:
        status = os.fstat(handle.fileno())
        if not stat.S_ISREG(status.st_mode):
            return False
        info = tar.tarinfo(arcname)
        info.type = tarfile.REGTYPE
        info.size = status.st_size
        info.mode = stat.S_IMODE(status.st_mode) & ARCHIVE_MODE_BITS
        info.uid, info.gid = status.st_uid, status.st_gid
        info.mtime = int(status.st_mtime)
        tar.addfile(info, handle)
    return True


def _member_path(member: tarfile.TarInfo, arc_root: str) -> str:
    name = member.name
    normalized = posixpath.normpath(name)
    if (
        name.startswith("/")
        or ".." in name.split("/")
        or not (normalized == arc_root or normalized.startswith(f"{arc_root}/"))
    ):
        raise BackupError(f"archive entry outside {arc_root}/: {name!r}")
    return normalized


def extract_archive(archive: str | BinaryIO, destination: str, arc_root: str) -> int:
    """Create ``destination/arc_root`` from an archive made by :func:`archive_directory`.

    ``archive``: its path, or a file open for reading (read from its
    current position). ``destination`` must exist and be writable by root
    only; ``arc_root`` must not exist in it. Only directories and plain
    regular files (not sparse) are created, each with its owner (one of
    KNOWN_OWNERS) and permission bits; an entry with bits outside
    ARCHIVE_MODE_BITS is refused. Returns the entry count.
    """
    label = archive if isinstance(archive, str) else f"the archive of {arc_root}/"
    target_root = os.path.join(destination, arc_root)
    if os.path.lexists(target_root):
        raise BackupError(f"{target_root} exists")
    directories: list[tuple[str, tarfile.TarInfo]] = []
    count = 0
    by_path, by_file = (archive, None) if isinstance(archive, str) else (None, archive)
    with tarfile.open(by_path, mode="r:", fileobj=by_file) as tar:
        for member in tar:
            relative = _member_path(member, arc_root)
            _check_member(member)
            path = os.path.join(destination, relative)
            parent = os.path.dirname(path)
            if relative != arc_root and not os.path.isdir(parent):
                raise BackupError(f"archive entry {member.name!r} comes before its directory")
            if member.type == tarfile.DIRTYPE:
                os.mkdir(path, 0o700)
                directories.append((path, member))
            else:
                _extract_file(tar, member, path)
            count += 1
    if not directories:
        raise BackupError(f"{label} holds no {arc_root}/ directory")
    # Owners and modes of directories last, deepest first, once their content exists.
    for path, member in reversed(directories):
        os.chown(path, member.uid, member.gid, follow_symlinks=False)
        os.chmod(path, member.mode)
        os.utime(path, (member.mtime, member.mtime))
    return count


def _check_member(member: tarfile.TarInfo) -> None:
    plain_file = member.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and not member.issparse()
    if member.type != tarfile.DIRTYPE and not plain_file:
        raise BackupError(f"archive entry {member.name!r} is not a directory or plain regular file")
    if member.uid not in KNOWN_OWNERS or member.gid not in KNOWN_OWNERS:
        raise BackupError(f"archive entry {member.name!r} has owner {member.uid}")
    if member.mode & ~ARCHIVE_MODE_BITS:
        raise BackupError(
            f"archive entry {member.name!r} has mode {member.mode:o}: writable by group or "
            "others, or set-id (this installer never archives such modes)"
        )


def _extract_file(tar: tarfile.TarFile, member: tarfile.TarInfo, path: str) -> None:
    source = tar.extractfile(member)
    if source is None:  # pragma: no cover - regular members have data
        raise BackupError(f"archive entry {member.name!r} has no data")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        while chunk := source.read(CHUNK):
            handle.write(chunk)
        os.fchown(handle.fileno(), member.uid, member.gid)
        os.fchmod(handle.fileno(), member.mode)
    os.utime(path, (member.mtime, member.mtime), follow_symlinks=False)


# --- making, checking and listing backups -------------------------------------------------


def create_backup(
    *,
    settings: InstallSettings,
    commands: Commands,
    log: Log,
    reason: str,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    free: FreeSpace | None = None,
) -> tuple[str, Manifest]:
    """Back up the database, config/, metadata/ and profiles/; returns the path and manifest.

    PostgreSQL must be able to run (it is started when it is not); Core may
    keep running: pg_dump reads one consistent snapshot.
    """
    root = settings.data_root.rstrip("/")
    compose_dir = compose_directory(root)
    backups = backups_directory(root)
    if not os.path.lexists(backups):
        os.mkdir(backups, 0o700)
    status = os.lstat(backups)
    if not stat.S_ISDIR(status.st_mode) or status.st_uid != os.geteuid() or status.st_mode & 0o022:
        raise BackupError(
            f"{backups} must be a directory that only root can change: "
            f"chown root:root {backups} && chmod 700 {backups}"
        )
    created = now()
    name = backup_name(created, reason)
    final = os.path.join(backups, name)
    work = os.path.join(backups, f".{name}.incomplete")
    if os.path.lexists(final) or os.path.lexists(work):
        raise BackupError(f"{final} exists; wait a second and try again")

    start_database(commands, compose_dir, log)
    needed = database_size(commands, compose_dir) + sum(
        directory_size(os.path.join(root, directory)) for directory in ARCHIVES.values()
    )
    check_space(backups, needed, free or free_space)
    os.mkdir(work, 0o700)
    try:
        manifest = _write_backup(
            work, settings=settings, commands=commands, log=log, reason=reason, created=created
        )
        os.rename(work, final)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    _fsync_directory(backups)
    log(f"backup complete: {final} ({size_text(manifest.size)})")
    return final, manifest


def _write_backup(
    work: str,
    *,
    settings: InstallSettings,
    commands: Commands,
    log: Log,
    reason: str,
    created: datetime,
) -> Manifest:
    root = settings.data_root.rstrip("/")
    compose_dir = compose_directory(root)
    postgres_version, schema_revision = database_facts(commands, compose_dir)
    log(f"PostgreSQL {postgres_version or 'unknown'}, schema {schema_revision or 'empty'}")
    dump = os.path.join(work, DATABASE_DUMP)
    commands.to_file(
        postgres_argv(
            "pg_dump", "--format=custom", f"--username={DATABASE_USER}", f"--dbname={DATABASE}"
        ),
        dump,
        cwd=compose_dir,
    )
    log(f"{DATABASE_DUMP}: {size_text(os.path.getsize(dump))}")
    for archive, directory in ARCHIVES.items():
        path = os.path.join(work, archive)
        entries = archive_directory(
            path,
            os.path.join(root, directory),
            directory,
            log,
            missing=DIRECTORY_OWNERS[directory],
        )
        log(f"{archive}: {directory}/, {entries} entries, {size_text(os.path.getsize(path))}")

    manifest = Manifest(
        format=FORMAT,
        created_at=created.astimezone(UTC).isoformat(timespec="seconds"),
        reason=reason,
        installer_version=__version__,
        image=settings.core_image,
        schema_revision=schema_revision,
        postgres_version=postgres_version,
        data_root=root,
        files=tuple(
            BackupFile(
                name=file,
                size=os.path.getsize(os.path.join(work, file)),
                sha256=sha256_file(os.path.join(work, file)),
            )
            for file in BACKUP_FILES
        ),
        settings=settings_to_dict(settings),
    )
    descriptor = os.open(
        os.path.join(work, MANIFEST), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600
    )
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(manifest_to_json(manifest))
        handle.flush()
        os.fsync(handle.fileno())
    return manifest


def _fsync_directory(path: str) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def read_manifest(path: str) -> Manifest:
    manifest_path = os.path.join(path, MANIFEST)
    try:
        descriptor = os.open(manifest_path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        raise BackupError(f"{manifest_path}: {exc.strerror or exc}") from exc
    with os.fdopen(descriptor, "rb") as handle:
        data = handle.read(MAX_MANIFEST_BYTES + 1)
    if len(data) > MAX_MANIFEST_BYTES:
        raise BackupError(f"{manifest_path} is too large")
    return manifest_from_json(data.decode("utf-8", "replace"))


@dataclass(slots=True, kw_only=True)
class OpenBackup:
    """A checked backup: its manifest and one open file per entry of BACKUP_FILES.

    Every file was opened once without following links and checked on that
    descriptor: a regular file, root's, not writable by group or others,
    size and SHA-256 as in the manifest. A restore reads only these files,
    so replacing or renaming one afterwards changes nothing.
    """

    path: str
    manifest: Manifest
    files: dict[str, BinaryIO]

    def file(self, name: str) -> BinaryIO:
        """The open file ``name``, at its start."""
        handle = self.files[name]
        handle.seek(0)
        return handle

    def close(self) -> None:
        for handle in self.files.values():
            handle.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


def _owner_name(uid: int) -> str:
    return "root" if uid == 0 else f"user {uid}"


def _status_problem(status: os.stat_result, *, directory: bool = False) -> str | None:
    """Why a backup's directory or file is not root's alone, or None."""
    if directory and not stat.S_ISDIR(status.st_mode):
        return "is not a directory"
    if not directory and not stat.S_ISREG(status.st_mode):
        return "is not a regular file"
    owner = os.geteuid()  # root: the installer runs as root
    if status.st_uid != owner:
        return f"belongs to {_owner_name(status.st_uid)}, not {_owner_name(owner)}"
    if status.st_mode & 0o022:
        return "can be changed by its group or other users"
    return None


def _open_checked(directory: int, path: str, name: str) -> BinaryIO:
    """``name`` in the open ``directory`` (``path``), opened without following links."""
    file = os.path.join(path, name)
    try:
        # O_NONBLOCK: a FIFO must not block the open; fstat refuses it below.
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise BackupOwnerError(f"{file} is a symbolic link") from exc
        raise BackupError(f"{file}: {exc.strerror or exc}") from exc
    # Unbuffered: a command given the file as standard input reads its
    # descriptor from the position set here (OpenBackup.file seeks to 0).
    handle = os.fdopen(descriptor, "rb", buffering=0)
    try:
        problem = _status_problem(os.fstat(descriptor))
        if problem is not None:
            raise BackupOwnerError(f"{file} {problem}")
        os.set_blocking(descriptor, True)
    except BaseException:
        handle.close()
        raise
    return handle


def open_backup(path: str) -> OpenBackup:
    """Open and check a backup (see :class:`OpenBackup`); the caller closes it."""
    try:
        directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    except OSError as exc:
        raise BackupError(f"{path}: {exc.strerror or exc}") from exc
    files: dict[str, BinaryIO] = {}
    try:
        problem = _status_problem(os.fstat(directory), directory=True)
        if problem is not None:
            raise BackupOwnerError(f"{path} {problem}")
        with _open_checked(directory, path, MANIFEST) as handle:
            data = handle.read(MAX_MANIFEST_BYTES + 1)
        if len(data) > MAX_MANIFEST_BYTES:
            raise BackupError(f"{os.path.join(path, MANIFEST)} is too large")
        manifest = manifest_from_json(data.decode("utf-8", "replace"))
        for entry in manifest.files:
            files[entry.name] = handle = _open_checked(directory, path, entry.name)
            file = os.path.join(path, entry.name)
            size = os.fstat(handle.fileno()).st_size
            if size != entry.size:
                raise BackupError(f"{file} has {size} bytes, the manifest {entry.size}")
            if _sha256(handle) != entry.sha256:
                raise BackupError(f"{file} does not match its checksum: the backup is damaged")
            handle.seek(0)
    except BaseException:
        for handle in files.values():
            handle.close()
        raise
    finally:
        os.close(directory)
    return OpenBackup(path=path, manifest=manifest, files=files)


def verify_backup(path: str) -> Manifest:
    """The manifest, after the checks of :func:`open_backup`."""
    with open_backup(path) as opened:
        return opened.manifest


def list_backups(data_root: str) -> list[BackupEntry]:
    """Complete backups, oldest first (checksums are checked on restore)."""
    backups = backups_directory(data_root)
    try:
        names = sorted(os.listdir(backups))
    except FileNotFoundError:
        return []
    entries = []
    for name in names:
        path = os.path.join(backups, name)
        if name.startswith(".") or not os.path.isdir(path) or os.path.islink(path):
            continue
        try:
            entries.append(BackupEntry(path=path, manifest=read_manifest(path)))
        except BackupError as exc:
            entries.append(BackupEntry(path=path, manifest=None, problem=str(exc)))
    return entries
