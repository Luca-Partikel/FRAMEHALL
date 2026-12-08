"""Who can change what the installer acts on as root (security review I6-1, I6-2).

Owners and modes come from a fake ``lstat`` over a table of paths, so the
tests need neither root nor other users. Two tests use the real filesystem
for what any user can set up: a world-writable directory and a link.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path

import pytest

from framehall_installer.plan.ownership import (
    bundle_problems,
    data_root_problems,
    group_is_private,
    invoking_ids,
    path_problems,
)
from framehall_installer.plan.project import BUNDLE_FILES

DIRECTORY = stat.S_IFDIR
FILE = stat.S_IFREG
LINK = stat.S_IFLNK


@dataclass(frozen=True)
class Entry:
    st_mode: int
    st_uid: int = 0
    st_gid: int = 0


class FakeTree:
    """lstat and realpath over a table; anything not listed does not exist."""

    def __init__(self, entries: dict[str, Entry], links: dict[str, str] | None = None) -> None:
        self.entries = {"/": Entry(DIRECTORY | 0o755), **entries}
        self.links = links or {}

    def lstat(self, path: str) -> Entry:
        if path not in self.entries:
            raise FileNotFoundError(path)
        return self.entries[path]

    def realpath(self, path: str) -> str:
        for link, target in self.links.items():
            if path == link or path.startswith(f"{link}/"):
                return target + path[len(link) :]
        return path


def tree(changes: dict[str, Entry] | None = None) -> FakeTree:
    """A clean installation under /srv/framehall, with ``changes`` applied."""
    entries = {
        "/srv": Entry(DIRECTORY | 0o755),
        "/srv/framehall": Entry(DIRECTORY | 0o755),
        "/srv/framehall/config": Entry(DIRECTORY | 0o755),
        "/srv/framehall/config/compose": Entry(DIRECTORY | 0o750),
        "/srv/framehall/config/secrets": Entry(DIRECTORY | 0o755),
        "/srv/framehall/config/core": Entry(DIRECTORY | 0o750, 10001, 10001),
        "/srv/framehall/config/secrets/postgres_password": Entry(FILE | 0o400, 999, 999),
        "/srv/framehall/config/secrets/database_url": Entry(FILE | 0o400, 10001, 10001),
        "/srv/framehall/config/secrets/valkey.conf": Entry(FILE | 0o400, 999, 999),
        "/srv/framehall/config/secrets/redis_url": Entry(FILE | 0o400, 10001, 10001),
        "/srv/framehall/config/secrets/valkey_users.conf": Entry(FILE | 0o400, 999, 999),
        "/srv/framehall/config/secrets/downloader_db_password": Entry(FILE | 0o400, 10001, 10001),
        "/srv/framehall/config/secrets/downloader_database_url": Entry(FILE | 0o400, 10001, 10001),
        "/srv/framehall/config/secrets/downloader_redis_url": Entry(FILE | 0o400, 10001, 10001),
        "/srv/framehall/config/secrets/worker_db_password": Entry(FILE | 0o400, 10001, 10001),
        "/srv/framehall/config/secrets/worker_database_url": Entry(FILE | 0o400, 10001, 10001),
        "/srv/framehall/config/secrets/worker_redis_url": Entry(FILE | 0o400, 10001, 10001),
        "/srv/framehall/config/secrets/transcoder_db_password": Entry(FILE | 0o400, 10001, 10001),
        "/srv/framehall/config/secrets/transcoder_database_url": Entry(FILE | 0o400, 10001, 10001),
        "/srv/framehall/config/secrets/transcoder_redis_url": Entry(FILE | 0o400, 10001, 10001),
        "/srv/framehall/config/secrets/metadata_db_password": Entry(FILE | 0o400, 10001, 10001),
        "/srv/framehall/config/secrets/metadata_database_url": Entry(FILE | 0o400, 10001, 10001),
        "/srv/framehall/config/secrets/metadata_redis_url": Entry(FILE | 0o400, 10001, 10001),
        "/srv/framehall/config/secrets/subscriptions_db_password": Entry(
            FILE | 0o400, 10001, 10001
        ),
        "/srv/framehall/config/secrets/subscriptions_database_url": Entry(
            FILE | 0o400, 10001, 10001
        ),
        "/srv/framehall/config/secrets/subscriptions_redis_url": Entry(FILE | 0o400, 10001, 10001),
        "/srv/framehall/config/secrets/tmdb_api_key": Entry(FILE | 0o400, 10001, 10001),
    }
    entries.update(changes or {})
    return FakeTree(entries)


def problems(fake: FakeTree, data_root: str = "/srv/framehall") -> list[tuple[str, str]]:
    found = data_root_problems(data_root, lstat=fake.lstat, realpath=fake.realpath)
    return [(problem.path, problem.reason) for problem in found]


# --- data root ------------------------------------------------------------------------------


def test_a_root_owned_installation_is_safe() -> None:
    assert problems(tree()) == []


def test_a_new_data_root_needs_only_safe_parents() -> None:
    assert problems(FakeTree({"/srv": Entry(DIRECTORY | 0o755)}), "/srv/framehall") == []


def test_a_data_root_owned_by_another_user_is_refused() -> None:
    found = data_root_problems(
        "/srv/framehall",
        lstat=tree({"/srv/framehall": Entry(DIRECTORY | 0o755, 65534, 65534)}).lstat,
        realpath=str,
    )
    assert [(p.path, p.reason) for p in found] == [("/srv/framehall", "belongs to uid 65534")]
    assert found[0].hint == (
        "Make it root's: chown root:root /srv/framehall && chmod go-w /srv/framehall, "
        "or choose another directory."
    )


@pytest.mark.parametrize(
    ("mode", "reason"),
    [(0o777, "is writable by every user"), (0o775, "is writable by group 0")],
)
def test_a_writable_data_root_is_refused(mode: int, reason: str) -> None:
    found = problems(tree({"/srv/framehall": Entry(DIRECTORY | mode)}))
    assert found == [("/srv/framehall", reason)]


def test_a_writable_parent_is_refused() -> None:
    # /srv/shared is root's but anyone could rename framehall/ and make a new one.
    fake = FakeTree(
        {
            "/srv": Entry(DIRECTORY | 0o755),
            "/srv/shared": Entry(DIRECTORY | 0o1777),
            "/srv/shared/framehall": Entry(DIRECTORY | 0o755),
        }
    )
    assert problems(fake, "/srv/shared/framehall") == [("/srv/shared", "is writable by every user")]


def test_a_link_to_a_directory_another_user_owns_is_refused() -> None:
    fake = FakeTree(
        {
            "/srv": Entry(DIRECTORY | 0o755),
            "/srv/framehall": Entry(LINK | 0o777),
            "/home": Entry(DIRECTORY | 0o755),
            "/home/alex": Entry(DIRECTORY | 0o755, 1000, 1000),
            "/home/alex/framehall": Entry(DIRECTORY | 0o755, 1000, 1000),
        },
        links={"/srv/framehall": "/home/alex/framehall"},
    )
    assert problems(fake) == [
        ("/home/alex", "belongs to uid 1000"),
        ("/home/alex/framehall", "belongs to uid 1000"),
    ]


def test_planted_project_and_secret_directories_are_refused() -> None:
    found = data_root_problems(
        "/srv/framehall",
        lstat=tree(
            {
                "/srv/framehall/config/compose": Entry(DIRECTORY | 0o755, 1000, 1000),
                "/srv/framehall/config/secrets": Entry(LINK | 0o777),
            }
        ).lstat,
        realpath=str,
    )
    assert [(p.path, p.reason, p.inside) for p in found] == [
        ("/srv/framehall/config/compose", "belongs to uid 1000", True),
        ("/srv/framehall/config/secrets", "is not a directory", True),
    ]
    assert found[0].hint.startswith("It may hold files from another user. Move ")


SECRETS = "/srv/framehall/config/secrets"


def test_secret_files_must_belong_to_root_or_their_service() -> None:
    assert problems(
        tree(
            {
                f"{SECRETS}/postgres_password": Entry(FILE | 0o400, 1000, 1000),
                f"{SECRETS}/redis_url": Entry(FILE | 0o600),
                f"{SECRETS}/database_url": Entry(FILE | 0o644, 10001, 10001),
                f"{SECRETS}/valkey.conf": Entry(LINK | 0o777),
            }
        )
    ) == [
        (f"{SECRETS}/postgres_password", "belongs to uid 1000"),
        (f"{SECRETS}/valkey.conf", "is not a regular file"),
    ]


def test_the_downloaders_secrets_belong_to_root_or_their_service() -> None:
    assert problems(
        tree(
            {
                f"{SECRETS}/valkey_users.conf": Entry(FILE | 0o400, 10001, 10001),
                f"{SECRETS}/downloader_redis_url": Entry(FILE | 0o400, 999, 999),
                f"{SECRETS}/downloader_database_url": Entry(LINK | 0o777),
                f"{SECRETS}/downloader_db_password": Entry(FILE | 0o400),
            }
        )
    ) == [
        (f"{SECRETS}/valkey_users.conf", "belongs to uid 10001"),
        (f"{SECRETS}/downloader_database_url", "is not a regular file"),
        (f"{SECRETS}/downloader_redis_url", "belongs to uid 999"),
    ]


def test_the_tmdb_key_belongs_to_root_or_core() -> None:
    assert problems(tree({f"{SECRETS}/tmdb_api_key": Entry(FILE | 0o400)})) == []
    assert problems(tree({f"{SECRETS}/tmdb_api_key": Entry(FILE | 0o400, 999, 999)})) == [
        (f"{SECRETS}/tmdb_api_key", "belongs to uid 999"),
    ]
    assert problems(tree({f"{SECRETS}/tmdb_api_key": Entry(LINK | 0o777)})) == [
        (f"{SECRETS}/tmdb_api_key", "is not a regular file"),
    ]


def test_service_owned_directories_are_not_judged() -> None:
    # config/core belongs to Core (10001) by design; only root's directories count.
    changes = {"/srv/framehall/config/core": Entry(DIRECTORY | 0o770, 10001)}
    assert problems(tree(changes)) == []


# --- bundle ---------------------------------------------------------------------------------


def bundle_tree(changes: dict[str, Entry] | None = None) -> FakeTree:
    entries = {
        "/home": Entry(DIRECTORY | 0o755),
        "/home/alex": Entry(DIRECTORY | 0o750, 1000, 1000),
        "/home/alex/fh": Entry(DIRECTORY | 0o775, 1000, 1000),
        "/home/alex/fh/deploy": Entry(DIRECTORY | 0o775, 1000, 1000),
        "/home/alex/fh/deploy/caddy": Entry(DIRECTORY | 0o775, 1000, 1000),
        "/home/alex/fh/deploy/scripts": Entry(DIRECTORY | 0o775, 1000, 1000),
    }
    for name in BUNDLE_FILES:
        entries[f"/home/alex/fh/deploy/{name}"] = Entry(FILE | 0o664, 1000, 1000)
    entries.update(changes or {})
    return FakeTree(entries)


def bundle(
    fake: FakeTree, environ: dict[str, str], *, private: bool = True
) -> list[tuple[str, str]]:
    found = bundle_problems(
        "/home/alex/fh/deploy",
        environ=environ,
        lstat=fake.lstat,
        realpath=fake.realpath,
        private_group=lambda _gid, _uid: private,
    )
    return [(problem.path, problem.reason) for problem in found]


SUDO = {"SUDO_UID": "1000", "SUDO_GID": "1000"}


def test_the_administrators_own_checkout_is_accepted_under_sudo() -> None:
    # umask 002 with a private group: group-writable for the administrator's group.
    assert bundle(bundle_tree(), SUDO) == []


def test_a_checkout_of_another_user_is_refused() -> None:
    assert bundle(bundle_tree(), {}) == [
        ("/home/alex", "belongs to uid 1000"),
        ("/home/alex/fh", "belongs to uid 1000"),
        ("/home/alex/fh/deploy", "belongs to uid 1000"),
        ("/home/alex/fh/deploy/compose.yaml", "belongs to uid 1000"),
        ("/home/alex/fh/deploy/compose.caddy.yaml", "belongs to uid 1000"),
        ("/home/alex/fh/deploy/compose.direct.yaml", "belongs to uid 1000"),
        ("/home/alex/fh/deploy/caddy", "belongs to uid 1000"),
        ("/home/alex/fh/deploy/caddy/Caddyfile", "belongs to uid 1000"),
        ("/home/alex/fh/deploy/scripts", "belongs to uid 1000"),
        ("/home/alex/fh/deploy/scripts/init-data-root.sh", "belongs to uid 1000"),
    ]


def test_a_bundle_file_writable_by_others_or_a_shared_group_is_refused() -> None:
    fake = bundle_tree(
        {
            "/home/alex/fh/deploy/scripts/init-data-root.sh": Entry(FILE | 0o666, 1000, 1000),
            # a shared group such as "users" (gid 100), not the administrator's own
            "/home/alex/fh/deploy/caddy": Entry(DIRECTORY | 0o775, 1000, 100),
        }
    )
    assert bundle(fake, SUDO) == [
        ("/home/alex/fh/deploy/caddy", "is writable by group 100"),
        ("/home/alex/fh/deploy/scripts/init-data-root.sh", "is writable by every user"),
    ]


def test_group_write_needs_a_private_group() -> None:
    # Security review I6-7: a shared primary group such as "users" is refused.
    found = bundle(bundle_tree(), SUDO, private=False)
    assert ("/home/alex/fh", "is writable by group 1000") in found
    assert ("/home/alex/fh/deploy/compose.yaml", "is writable by group 1000") in found


def test_group_is_private_reads_the_account_databases(monkeypatch: pytest.MonkeyPatch) -> None:
    import grp
    import pwd

    groups = {
        1000: grp.struct_group(("alex", "x", 1000, [])),
        100: grp.struct_group(("users", "x", 100, ["alex", "sam"])),
        1001: grp.struct_group(("shared", "x", 1001, [])),
    }
    accounts = [
        pwd.struct_passwd(("alex", "x", 1000, 1000, "", "/home/alex", "/bin/sh")),
        pwd.struct_passwd(("sam", "x", 1002, 1001, "", "/home/sam", "/bin/sh")),
        pwd.struct_passwd(("kim", "x", 1003, 1001, "", "/home/kim", "/bin/sh")),
    ]
    monkeypatch.setattr(grp, "getgrgid", groups.__getitem__)
    monkeypatch.setattr(pwd, "getpwuid", {a.pw_uid: a for a in accounts}.__getitem__)
    monkeypatch.setattr(pwd, "getpwall", lambda: accounts)
    assert group_is_private(1000, 1000)
    assert not group_is_private(100, 1000)  # sam is a member
    assert not group_is_private(1001, 1002)  # kim's primary group too
    assert not group_is_private(4242, 1000)  # unknown group


def test_invoking_ids() -> None:
    assert invoking_ids({"SUDO_UID": "1000", "SUDO_GID": "1001"}) == (1000, 1001)
    assert invoking_ids({"SUDO_UID": "", "SUDO_GID": "x"}) == (None, None)
    assert invoking_ids({}) == (None, None)


# --- the real filesystem ----------------------------------------------------------------------


def test_a_world_writable_directory_on_disk_is_refused(tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o777)
    target = shared / "framehall"
    found = path_problems(str(target / "data"), owners=frozenset({os.getuid()}))
    assert (str(shared), "is writable by every user") in [(p.path, p.reason) for p in found]


def test_a_link_on_disk_is_followed(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    real.chmod(0o777)
    link = tmp_path / "link"
    link.symlink_to(real)
    found = path_problems(str(link), owners=frozenset({os.getuid()}))
    paths = [p.path for p in found]
    assert os.path.realpath(real) in paths
    assert str(link) not in paths  # the link itself is not judged
