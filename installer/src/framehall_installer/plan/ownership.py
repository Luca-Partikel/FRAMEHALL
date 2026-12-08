"""Can anyone but root change what the installer acts on as root?

The installer runs as root. It runs ``docker compose`` in the data
directory's ``config/compose`` and reads the deployment bundle, whose
``init-data-root.sh`` it runs. A user who can change those directories, or a
directory above them, chooses what root runs: for example a Compose file with
a privileged container. So, before it changes anything:

- the data directory, every directory above it and the directories the
  installer keeps its project and secrets in must belong to root and must not
  be writable by group or others; existing secret files must belong to root
  or the service that reads them;
- the bundle's files and every directory above them must belong to root or to
  the administrator who started the installer with sudo (``SUDO_UID``), and
  must not be writable by others. Group write is accepted only for that
  administrator's own private group (``SUDO_GID`` under umask 002): no other
  account is a member of it or has it as its primary group.

Both the path as typed and the path after resolving symbolic links are
checked. A symbolic link itself is not judged: the directory that holds it
is, and so is its target.
"""

from __future__ import annotations

import grp
import os
import posixpath
import pwd
import stat
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Protocol

from framehall_installer.plan.project import BUNDLE_FILES


class StatResult(Protocol):
    @property
    def st_mode(self) -> int: ...
    @property
    def st_uid(self) -> int: ...
    @property
    def st_gid(self) -> int: ...


# lstat: does not follow a symbolic link. Tests pass a fake.
Stat = Callable[[str], StatResult]
RealPath = Callable[[str], str]

# Directories in the data root that only root may change, and the secret
# files with the uid of the service that reads each (init-data-root.sh).
ROOT_DIRECTORIES = ("config", "config/compose", "config/compose/caddy", "config/secrets")
SECRET_OWNERS = {
    "config/secrets/postgres_password": 999,
    "config/secrets/database_url": 10001,
    "config/secrets/valkey.conf": 999,
    "config/secrets/redis_url": 10001,
    "config/secrets/valkey_users.conf": 999,
    "config/secrets/downloader_db_password": 10001,
    "config/secrets/downloader_database_url": 10001,
    "config/secrets/downloader_redis_url": 10001,
    "config/secrets/worker_db_password": 10001,
    "config/secrets/worker_database_url": 10001,
    "config/secrets/worker_redis_url": 10001,
    "config/secrets/transcoder_db_password": 10001,
    "config/secrets/transcoder_database_url": 10001,
    "config/secrets/transcoder_redis_url": 10001,
    "config/secrets/metadata_db_password": 10001,
    "config/secrets/metadata_database_url": 10001,
    "config/secrets/metadata_redis_url": 10001,
    "config/secrets/subscriptions_db_password": 10001,
    "config/secrets/subscriptions_database_url": 10001,
    "config/secrets/subscriptions_redis_url": 10001,
    "config/secrets/tmdb_api_key": 10001,
}


@dataclass(frozen=True, slots=True)
class OwnershipProblem:
    path: str
    reason: str
    # True: the path is inside the data directory and may already hold files
    # from someone else, so changing its owner is not enough.
    inside: bool = False

    @property
    def message(self) -> str:
        return f"{self.path} {self.reason}."

    @property
    def hint(self) -> str:
        if self.inside:
            return (
                f"It may hold files from another user. Move {self.path} away and run the "
                "installer again, or choose another data directory."
            )
        return (
            f"Make it root's: chown root:root {self.path} && chmod go-w {self.path}, "
            "or choose another directory."
        )


def _lexical_components(path: str) -> list[str]:
    """``/`` and each prefix of an absolute path, down to the path itself."""
    normalized = posixpath.normpath(path)
    parts = [part for part in normalized.split("/") if part]
    return ["/", *("/" + "/".join(parts[: index + 1]) for index in range(len(parts)))]


def _existing(paths: Iterable[str], lstat: Stat) -> list[tuple[str, StatResult]]:
    """The paths up to the first one that does not exist, with their status."""
    found: list[tuple[str, StatResult]] = []
    for path in paths:
        try:
            found.append((path, lstat(path)))
        except FileNotFoundError:
            break
    return found


def _judge(
    path: str,
    status: StatResult,
    *,
    owners: frozenset[int],
    writable_groups: frozenset[int],
    inside: bool = False,
) -> OwnershipProblem | None:
    if status.st_uid not in owners:
        return OwnershipProblem(path, f"belongs to uid {status.st_uid}", inside)
    if status.st_mode & stat.S_IWOTH:
        return OwnershipProblem(path, "is writable by every user", inside)
    if status.st_mode & stat.S_IWGRP and status.st_gid not in writable_groups:
        return OwnershipProblem(path, f"is writable by group {status.st_gid}", inside)
    return None


def path_problems(
    path: str,
    *,
    owners: frozenset[int],
    writable_groups: frozenset[int] = frozenset(),
    lstat: Stat = os.lstat,
    realpath: RealPath = os.path.realpath,
) -> list[OwnershipProblem]:
    """Problems with ``path`` and every directory above it, as typed and resolved."""
    problems: list[OwnershipProblem] = []
    seen: set[str] = set()
    for candidate in (path, realpath(path)):
        for component, status in _existing(_lexical_components(candidate), lstat):
            if component in seen or stat.S_ISLNK(status.st_mode):
                continue
            seen.add(component)
            problem = _judge(component, status, owners=owners, writable_groups=writable_groups)
            if problem is not None:
                problems.append(problem)
    return problems


def data_root_problems(
    data_root: str, *, lstat: Stat = os.lstat, realpath: RealPath = os.path.realpath
) -> tuple[OwnershipProblem, ...]:
    """Problems that would let someone other than root steer the installation."""
    root_only = frozenset({0})
    problems = path_problems(data_root, owners=root_only, lstat=lstat, realpath=realpath)
    if problems:
        return tuple(problems)
    base = realpath(data_root)
    for name in ROOT_DIRECTORIES:
        path = posixpath.join(base, name)
        try:
            status = lstat(path)
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(status.st_mode):
            problems.append(OwnershipProblem(path, "is not a directory", inside=True))
            continue
        problem = _judge(path, status, owners=root_only, writable_groups=frozenset(), inside=True)
        if problem is not None:
            problems.append(problem)
    for name, service_uid in SECRET_OWNERS.items():
        path = posixpath.join(base, name)
        try:
            status = lstat(path)
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(status.st_mode):
            problems.append(OwnershipProblem(path, "is not a regular file", inside=True))
            continue
        problem = _judge(
            path,
            status,
            owners=frozenset({0, service_uid}),
            writable_groups=frozenset(),
            inside=True,
        )
        if problem is not None:
            problems.append(problem)
    return tuple(problems)


def group_is_private(gid: int, uid: int) -> bool:
    """True if no account but ``uid`` belongs to group ``gid``."""
    try:
        group = grp.getgrgid(gid)
        owner = pwd.getpwuid(uid).pw_name
    except KeyError:
        return False
    if any(member != owner for member in group.gr_mem):
        return False
    return all(entry.pw_uid == uid for entry in pwd.getpwall() if entry.pw_gid == gid)


def invoking_ids(environ: Mapping[str, str]) -> tuple[int | None, int | None]:
    """uid and gid of the administrator who ran the installer with sudo."""

    def number(name: str) -> int | None:
        value = environ.get(name, "")
        return int(value) if value.isdigit() else None

    return number("SUDO_UID"), number("SUDO_GID")


def bundle_hint(bundle: str) -> str:
    """What to do about a bundle someone else could change: use a copy of your own.

    Not chown or chmod: they keep the files, and a write handle another user
    opened while they were writable keeps working.
    """
    return (
        "If you trust its content, copy it to a directory of your own "
        f"(cp -r {bundle} ~/framehall-deploy) and pass --deploy-dir with the copy; "
        "changing its owner or mode is not enough."
    )


def bundle_problems(
    bundle: str,
    *,
    environ: Mapping[str, str] | None = None,
    lstat: Stat = os.lstat,
    realpath: RealPath = os.path.realpath,
    private_group: Callable[[int, int], bool] = group_is_private,
) -> tuple[OwnershipProblem, ...]:
    """Problems that would let someone else change the files root reads and runs."""
    uid, gid = invoking_ids(os.environ if environ is None else environ)
    owners = frozenset({0} if uid is None else {0, uid})
    groups = (
        frozenset({gid})
        if uid is not None and gid is not None and private_group(gid, uid)
        else frozenset()
    )
    problems: list[OwnershipProblem] = []
    reported: set[str] = set()
    for name in BUNDLE_FILES:
        for problem in path_problems(
            posixpath.join(bundle, name),
            owners=owners,
            writable_groups=groups,
            lstat=lstat,
            realpath=realpath,
        ):
            if problem.path not in reported:
                reported.add(problem.path)
                problems.append(problem)
    return tuple(problems)
