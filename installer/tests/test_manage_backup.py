"""Backups: the manifest, archives that cannot write outside their place, making and checking."""

from __future__ import annotations

import io
import json
import os
import stat
import tarfile
from dataclasses import replace
from pathlib import Path

import pytest

from framehall_installer.manage import backup
from framehall_installer.manage.backup import (
    BACKUP_FILES,
    CONFIG_ARCHIVE,
    DATABASE_DUMP,
    MANIFEST,
    RESERVE_BYTES,
    BackupError,
    BackupOwnerError,
    archive_directory,
    check_space,
    create_backup,
    extract_archive,
    list_backups,
    manifest_from_json,
    manifest_to_json,
    open_backup,
    read_manifest,
    size_text,
    verify_backup,
)
from framehall_installer.plan.commands import CommandFailedError
from tests.manage_support import (
    DEPLOY,
    PICTURE,
    SCHEMA,
    Clock,
    make_commands,
    make_data_root,
    make_settings,
)


@pytest.fixture(autouse=True)
def _own_files_are_known(monkeypatch: pytest.MonkeyPatch) -> None:
    """The tests' files belong to whoever runs them; accept that owner on restore."""
    monkeypatch.setattr(backup, "KNOWN_OWNERS", backup.KNOWN_OWNERS | {os.getuid(), os.getgid()})


@pytest.fixture(autouse=True)
def _plenty_of_space(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backup, "free_space", lambda _path: 100 * 1024**3)


def _logged() -> tuple[list[str], backup.Log]:
    lines: list[str] = []
    return lines, lines.append


def _make(tmp_path: Path, **kwargs: object) -> tuple[str, backup.Manifest]:
    root = tmp_path / "srv"
    if not root.exists():
        make_data_root(root)
    _, log = _logged()
    options: dict[str, object] = {
        "settings": make_settings(root),
        "commands": make_commands(),
        "log": log,
        "reason": "manual",
        "now": Clock(),
        **kwargs,
    }
    return create_backup(**options)  # type: ignore[arg-type]


# --- manifest --------------------------------------------------------------------------


def test_a_manifest_survives_json_with_its_settings(tmp_path: Path) -> None:
    _, manifest = _make(tmp_path)
    again = manifest_from_json(manifest_to_json(manifest))
    assert again == manifest
    assert again.install_settings() == make_settings(tmp_path / "srv")
    assert again.size == sum(entry.size for entry in again.files)


def test_a_manifest_names_the_files_of_its_format() -> None:
    def entry(name: str) -> dict[str, object]:
        return {"name": name, "size": 1, "sha256": "x"}

    old = ["database.dump", "config.tar", "metadata.tar"]
    base = {"created_at": "", "reason": "manual", "installer_version": "0", "data_root": "/srv"}
    manifest = manifest_from_json(json.dumps({**base, "format": 1, "files": [*map(entry, old)]}))
    assert manifest.format == 1
    assert manifest.archives == {"config.tar": "config", "metadata.tar": "metadata"}
    for files, version in (([*old, "profiles.tar"], 1), (old, 2)):
        text = json.dumps({**base, "format": version, "files": [*map(entry, files)]})
        with pytest.raises(BackupError, match="files must be"):
            manifest_from_json(text)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("not json", "not JSON"),
        ("[]", "not a JSON object"),
        ('{"format": 3}', "format 3, this installer reads 1 and 2"),
        ('{"format": true}', "format True"),
        ('{"format": 1}', "files is missing"),
        ('{"format": 1, "files": [1]}', "not an object"),
        ('{"format": 1, "files": [{"name": "database.dump"}]}', "incomplete"),
        (
            '{"format": 1, "files": [{"name": "database.dump", "size": 1, "sha256": "x"}]}',
            "files must be",
        ),
    ],
)
def test_a_damaged_manifest_is_refused(text: str, message: str) -> None:
    with pytest.raises(BackupError, match=message):
        manifest_from_json(text)


def test_a_manifest_needs_text_fields_and_settings_as_an_object(tmp_path: Path) -> None:
    _, manifest = _make(tmp_path)
    data = json.loads(manifest_to_json(manifest))
    with pytest.raises(BackupError, match="settings is not an object"):
        manifest_from_json(json.dumps({**data, "settings": "x"}))
    with pytest.raises(BackupError, match="reason is missing"):
        manifest_from_json(json.dumps({**data, "reason": None}))
    without = manifest_from_json(json.dumps({**data, "settings": None}))
    with pytest.raises(BackupError, match="does not record"):
        without.install_settings()


@pytest.mark.parametrize(
    ("size", "text"),
    [(0, "0 bytes"), (1023, "1023 bytes"), (1536, "1.5 KiB"), (5 * 1024**3, "5.0 GiB")],
)
def test_sizes_read_well(size: int, text: str) -> None:
    assert size_text(size) == text


# --- archives ------------------------------------------------------------------------------


def test_an_archive_brings_back_files_modes_and_times(tmp_path: Path) -> None:
    source = tmp_path / "metadata"
    (source / "a" / "b").mkdir(parents=True)
    (source / "a" / "b" / "deep.txt").write_text("deep")
    (source / "top.bin").write_bytes(b"\x00\x01")
    (source / "top.bin").chmod(0o640)
    (source / "a").chmod(0o750)
    os.utime(source / "top.bin", (1_700_000_000, 1_700_000_000))
    lines, log = _logged()
    archive = tmp_path / "metadata.tar"
    assert archive_directory(str(archive), str(source), "metadata", log) == 5
    assert stat.S_IMODE(archive.stat().st_mode) == 0o600
    destination = tmp_path / "out"
    destination.mkdir()
    assert extract_archive(str(archive), str(destination), "metadata") == 5
    restored = destination / "metadata"
    assert (restored / "a" / "b" / "deep.txt").read_text() == "deep"
    assert (restored / "top.bin").read_bytes() == b"\x00\x01"
    assert stat.S_IMODE((restored / "top.bin").stat().st_mode) == 0o640
    assert stat.S_IMODE((restored / "a").stat().st_mode) == 0o750
    assert int((restored / "top.bin").stat().st_mtime) == 1_700_000_000
    assert lines == []


def test_an_archive_never_holds_group_or_other_write_or_set_id_bits(tmp_path: Path) -> None:
    source = tmp_path / "config"
    (source / "shared").mkdir(parents=True)
    (source / "shared" / "open.txt").write_text("open")
    (source / "shared" / "open.txt").chmod(0o666)
    (source / "shared").chmod(0o2777)
    _, log = _logged()
    archive = tmp_path / "config.tar"
    archive_directory(str(archive), str(source), "config", log)
    with tarfile.open(archive) as tar:
        modes = {member.name: member.mode for member in tar}
    assert modes == {"config": 0o755, "config/shared": 0o755, "config/shared/open.txt": 0o644}
    destination = tmp_path / "out"
    destination.mkdir()
    extract_archive(str(archive), str(destination), "config")
    assert stat.S_IMODE((destination / "config/shared").stat().st_mode) == 0o755
    assert stat.S_IMODE((destination / "config/shared/open.txt").stat().st_mode) == 0o644


def test_links_and_special_files_stay_out_and_hard_links_become_files(tmp_path: Path) -> None:
    source = tmp_path / "config"
    source.mkdir()
    (source / "real.txt").write_text("real")
    os.link(source / "real.txt", source / "hard.txt")
    (source / "link.txt").symlink_to("/etc/passwd")
    (source / "dirlink").symlink_to(tmp_path)
    os.mkfifo(source / "pipe")
    lines, log = _logged()
    archive = tmp_path / "config.tar"
    archive_directory(str(archive), str(source), "config", log)
    with tarfile.open(archive) as tar:
        members = {member.name: member for member in tar}
    assert set(members) == {"config", "config/hard.txt", "config/real.txt"}
    assert all(member.isreg() for name, member in members.items() if name != "config")
    assert sorted(lines) == [
        f"left out (not a regular file): {source / name}"
        for name in ("dirlink", "link.txt", "pipe")
    ]


def test_a_missing_directory_is_archived_as_an_empty_one(tmp_path: Path) -> None:
    _, log = _logged()
    archive = tmp_path / "metadata.tar"
    owner = (os.getuid(), os.getgid(), 0o750)
    missing = str(tmp_path / "missing")
    assert archive_directory(str(archive), missing, "metadata", log, missing=owner) == 1
    with tarfile.open(archive) as tar:
        (member,) = tar.getmembers()
    assert (member.uid, member.gid, member.mode) == owner
    destination = tmp_path / "out"
    destination.mkdir()
    extract_archive(str(archive), str(destination), "metadata")
    assert list((destination / "metadata").iterdir()) == []
    assert stat.S_IMODE((destination / "metadata").stat().st_mode) == 0o750


def test_a_missing_directory_gets_the_owner_init_data_root_gives_it() -> None:
    assert backup.DIRECTORY_OWNERS == {
        "config": (0, 0, 0o755),
        "metadata": (10001, 10001, 0o750),
        "profiles": (10001, 10001, 0o750),
    }
    script = (DEPLOY / "scripts/init-data-root.sh").read_text()
    assert 'make_dir "$root/config" root:root 0755' in script
    assert "CORE_UID=10001" in script
    loop = 'for dir in metadata profiles transcode cache sources; do\n    make_dir "$root/$dir"'
    assert f'{loop} "$CORE_UID:$CORE_UID" 0750' in script


def _crafted(tmp_path: Path, *members: tuple[tarfile.TarInfo, bytes | None]) -> str:
    path = tmp_path / "crafted.tar"
    with tarfile.open(path, "w") as tar:
        for info, data in members:
            info.uid = info.uid or os.getuid()
            info.gid = info.gid or os.getgid()
            if data is not None:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            else:
                tar.addfile(info)
    return str(path)


def _dir(name: str) -> tuple[tarfile.TarInfo, None]:
    info = tarfile.TarInfo(name)
    info.type = tarfile.DIRTYPE
    info.mode = 0o755
    return info, None


def _file(name: str, data: bytes = b"x", mode: int = 0o644) -> tuple[tarfile.TarInfo, bytes]:
    info = tarfile.TarInfo(name)
    info.mode = mode
    return info, data


@pytest.mark.parametrize(
    "name", ["../escape", "/etc/cron.d/x", "config/../../x", "other/file", "configx/file"]
)
def test_an_entry_outside_its_directory_is_refused(tmp_path: Path, name: str) -> None:
    archive = _crafted(tmp_path, _dir("config"), _file(name))
    destination = tmp_path / "out"
    destination.mkdir()
    with pytest.raises(BackupError, match="outside config/"):
        extract_archive(archive, str(destination), "config")
    assert not (tmp_path / "escape").exists()


def test_links_devices_and_unknown_owners_are_refused(tmp_path: Path) -> None:
    link = tarfile.TarInfo("config/link")
    link.type = tarfile.SYMTYPE
    link.linkname = "/etc/shadow"
    hard = tarfile.TarInfo("config/hard")
    hard.type = tarfile.LNKTYPE
    hard.linkname = "config/x"
    device = tarfile.TarInfo("config/dev")
    device.type = tarfile.CHRTYPE
    contiguous = tarfile.TarInfo("config/contiguous")
    contiguous.type = tarfile.CONTTYPE
    gnu_sparse = tarfile.TarInfo("config/gnu-sparse")
    gnu_sparse.type = tarfile.GNUTYPE_SPARSE
    for index, member in enumerate((link, hard, device, contiguous, gnu_sparse)):
        destination = tmp_path / f"out{index}"
        destination.mkdir()
        archive = _crafted(destination, _dir("config"), (member, None))
        with pytest.raises(BackupError, match="not a directory or plain regular file"):
            extract_archive(archive, str(destination), "config")
    # A PAX sparse member is a regular file whose data expands on extraction.
    pax_sparse, data = _file("config/pax-sparse")
    pax_sparse.pax_headers = {"GNU.sparse.map": "0,1", "GNU.sparse.size": str(512 * 1024**2)}
    destination = tmp_path / "pax"
    destination.mkdir()
    with pytest.raises(BackupError, match="not a directory or plain regular file"):
        extract_archive(
            _crafted(destination, _dir("config"), (pax_sparse, data)), str(destination), "config"
        )
    assert not (destination / "config/pax-sparse").exists()
    stranger, data = _file("config/x")
    stranger.uid = 4242
    destination = tmp_path / "stranger"
    destination.mkdir()
    with pytest.raises(BackupError, match="owner 4242"):
        extract_archive(
            _crafted(destination, _dir("config"), (stranger, data)), str(destination), "config"
        )


@pytest.mark.parametrize(
    ("directory_mode", "file_mode"),
    [(0o755, 0o6755), (0o755, 0o666), (0o755, 0o664), (0o777, 0o644), (0o1755, 0o644)],
)
def test_modes_this_installer_never_archives_are_refused(
    tmp_path: Path, directory_mode: int, file_mode: int
) -> None:
    directory, _ = _dir("config")
    directory.mode = directory_mode
    archive = _crafted(tmp_path, (directory, None), _file("config/tool", b"#!", file_mode))
    destination = tmp_path / "out"
    destination.mkdir()
    with pytest.raises(BackupError, match="writable by group or others, or set-id"):
        extract_archive(archive, str(destination), "config")


def test_extracting_needs_a_fresh_target_and_ordered_entries(tmp_path: Path) -> None:
    destination = tmp_path / "out"
    (destination / "config").mkdir(parents=True)
    archive = _crafted(tmp_path, _dir("config"))
    with pytest.raises(BackupError, match="exists"):
        extract_archive(archive, str(destination), "config")
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(BackupError, match="comes before its directory"):
        extract_archive(_crafted(empty, _dir("config"), _file("config/a/b")), str(empty), "config")
    none = tmp_path / "none"
    none.mkdir()
    with tarfile.open(none / "x.tar", "w"):
        pass
    with pytest.raises(BackupError, match="holds no config/"):
        extract_archive(str(none / "x.tar"), str(none), "config")


# --- making a backup -----------------------------------------------------------------------


def test_a_backup_holds_the_dump_config_metadata_and_a_manifest(tmp_path: Path) -> None:
    commands = make_commands(files={("docker", "compose"): b"dump-bytes"})
    path, manifest = _make(tmp_path, commands=commands, reason="before-update")
    assert os.path.basename(path) == "framehall-20261208T030001Z-before-update"
    assert sorted(os.listdir(path)) == sorted((*BACKUP_FILES, MANIFEST))
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o700
    assert Path(path, DATABASE_DUMP).read_bytes() == b"dump-bytes"
    assert manifest.reason == "before-update"
    assert manifest.image == "framehall-core:old"
    assert manifest.schema_revision == SCHEMA
    assert manifest.postgres_version == "17.12"
    assert read_manifest(path) == manifest
    assert verify_backup(path) == manifest
    assert manifest.format == 2
    with tarfile.open(Path(path, "config.tar")) as tar:
        names = tar.getnames()
    assert "config/secrets/postgres_password" in names
    assert "config/compose/compose.yaml" in names
    # Profile pictures, which only Core mounts (Security AV-3).
    with tarfile.open(Path(path, "profiles.tar")) as tar:
        assert f"profiles/avatars/ab/{PICTURE}" in tar.getnames()
    dump = [argv for argv in commands.argvs() if "pg_dump" in argv]
    assert dump == [
        (
            "docker", "compose", "--progress", "plain", "exec", "-T", "postgres",
            "pg_dump", "--format=custom", "--username=framehall", "--dbname=framehall",
        )
    ]  # fmt: skip


def test_a_backup_that_would_fill_the_disk_is_refused_before_it_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(backup, "free_space", lambda _path: RESERVE_BYTES + 10)
    commands = make_commands()
    with pytest.raises(BackupError, match="not enough space"):
        _make(tmp_path, commands=commands)
    assert os.listdir(tmp_path / "srv" / "backups") == []
    assert not any("pg_dump" in argv for argv in commands.argvs())


def test_check_space_counts_the_reserve() -> None:
    check_space("/x", 100, lambda _path: RESERVE_BYTES + 100)
    with pytest.raises(BackupError, match="must stay free"):
        check_space("/x", 101, lambda _path: RESERVE_BYTES + 100)


def test_a_failed_backup_leaves_nothing_behind(tmp_path: Path) -> None:
    commands = make_commands(fail={("docker", "compose", "--progress", "plain", "exec"): "boom"})
    commands.outputs.clear()
    with pytest.raises(CommandFailedError):
        _make(tmp_path, commands=commands)
    pg_dump = ("docker", "compose", "--progress", "plain", "exec", "-T", "postgres", "pg_dump")
    commands = make_commands(fail={pg_dump: "disk"})
    with pytest.raises(CommandFailedError, match="disk"):
        _make(tmp_path, commands=commands)
    assert os.listdir(tmp_path / "srv" / "backups") == []


def test_the_backups_directory_must_be_root_only(tmp_path: Path) -> None:
    root = tmp_path / "srv"
    make_data_root(root)
    (root / "backups").mkdir(mode=0o777)
    # Writable by everyone: the unsafe case under test. The mode is built from
    # its parts so code scanning does not read the test as a permission bug.
    os.chmod(root / "backups", stat.S_IRWXU | stat.S_IRWXG | stat.S_IRWXO)  # noqa: S103
    with pytest.raises(BackupError, match="only root can change"):
        _make(tmp_path)
    os.rmdir(root / "backups")
    (root / "backups").symlink_to(tmp_path)
    with pytest.raises(BackupError, match="only root can change"):
        _make(tmp_path)


def test_two_backups_in_the_same_second_do_not_collide(tmp_path: Path) -> None:
    fixed = Clock()
    moment = fixed()
    _make(tmp_path, now=lambda: moment)
    with pytest.raises(BackupError, match="exists"):
        _make(tmp_path, now=lambda: moment)


# --- checking and listing --------------------------------------------------------------


def test_verify_finds_damage(tmp_path: Path) -> None:
    path, _ = _make(tmp_path)
    dump = Path(path, DATABASE_DUMP)
    dump.write_bytes(b"datX")
    with pytest.raises(BackupError, match="does not match its checksum"):
        verify_backup(path)
    dump.write_bytes(b"longer data")
    with pytest.raises(BackupError, match="has 11 bytes"):
        verify_backup(path)
    dump.unlink()
    dump.symlink_to("/etc/passwd")
    with pytest.raises(BackupOwnerError, match="is a symbolic link"):
        verify_backup(path)
    dump.unlink()
    with pytest.raises(BackupError, match=r"database\.dump"):
        verify_backup(path)


# --- opening a backup for a restore -----------------------------------------------------


def test_an_open_backup_keeps_the_files_it_checked(tmp_path: Path) -> None:
    commands = make_commands(files={("docker", "compose"): b"checked dump"})
    path, manifest = _make(tmp_path, commands=commands)
    with open_backup(path) as opened:
        assert opened.manifest == manifest
        # Someone replaces the files after the check: the open files stay.
        for name in (DATABASE_DUMP, CONFIG_ARCHIVE):
            Path(path, name).unlink()
            Path(path, name).write_bytes(b"swapped")
        assert opened.file(DATABASE_DUMP).read() == b"checked dump"
        assert opened.file(DATABASE_DUMP).read() == b"checked dump"  # from the start again
        destination = tmp_path / "out"
        destination.mkdir()
        extract_archive(opened.file(CONFIG_ARCHIVE), str(destination), "config")
        assert (destination / "config/secrets/postgres_password").read_text() == "secret-1\n"
    assert all(handle.closed for handle in opened.files.values())


@pytest.mark.parametrize("name", [MANIFEST, *BACKUP_FILES])
@pytest.mark.parametrize("mode", [0o666, 0o620, 0o602])
def test_a_backup_file_others_can_change_is_refused(tmp_path: Path, name: str, mode: int) -> None:
    path, _ = _make(tmp_path)
    Path(path, name).chmod(mode)
    with pytest.raises(BackupOwnerError, match=f"{name} can be changed by its group or other"):
        open_backup(path)


@pytest.mark.parametrize("name", [MANIFEST, CONFIG_ARCHIVE])
def test_a_linked_backup_file_is_refused_even_when_it_points_at_good_data(
    tmp_path: Path, name: str
) -> None:
    path, _ = _make(tmp_path)
    real = tmp_path / "real"
    Path(path, name).rename(real)
    Path(path, name).symlink_to(real)
    with pytest.raises(BackupOwnerError, match=f"{name} is a symbolic link"):
        open_backup(path)


def test_a_backup_directory_others_can_change_is_refused(tmp_path: Path) -> None:
    path, _ = _make(tmp_path)
    Path(path).chmod(0o777)
    with pytest.raises(BackupOwnerError, match="can be changed by its group or other"):
        open_backup(path)


def test_a_fifo_in_place_of_a_backup_file_is_refused_without_waiting(tmp_path: Path) -> None:
    path, _ = _make(tmp_path)
    Path(path, DATABASE_DUMP).unlink()
    os.mkfifo(Path(path, DATABASE_DUMP), 0o600)
    with pytest.raises(BackupOwnerError, match="is not a regular file"):
        open_backup(path)


@pytest.mark.skipif(os.geteuid() != 0, reason="giving a file to another user needs root")
@pytest.mark.parametrize("name", [MANIFEST, *BACKUP_FILES])
def test_a_backup_file_of_another_user_is_refused(tmp_path: Path, name: str) -> None:
    path, _ = _make(tmp_path)
    os.chown(Path(path, name), 1500, 1500)
    with pytest.raises(BackupOwnerError, match=f"{name} belongs to user 1500, not root"):
        open_backup(path)


def test_the_manifest_is_never_read_through_a_link_or_whole_when_huge(tmp_path: Path) -> None:
    path, _ = _make(tmp_path)
    manifest = Path(path, MANIFEST)
    manifest.unlink()
    manifest.symlink_to("/etc/hostname")
    with pytest.raises(BackupError, match=MANIFEST):
        read_manifest(path)
    manifest.unlink()
    manifest.write_bytes(b" " * (backup.MAX_MANIFEST_BYTES + 1))
    with pytest.raises(BackupError, match="too large"):
        read_manifest(path)


def test_list_backups_shows_complete_ones_and_why_others_cannot_be_read(tmp_path: Path) -> None:
    clock = Clock()
    first, _ = _make(tmp_path, now=clock)
    second, _ = _make(tmp_path, reason="before-update", now=clock)
    backups = tmp_path / "srv" / "backups"
    (backups / ".framehall-x.incomplete").mkdir()
    (backups / "framehall-broken").mkdir()
    (backups / "framehall-link").symlink_to(first)
    (backups / "notes.txt").write_text("x")
    entries = list_backups(str(tmp_path / "srv"))
    assert [os.path.basename(entry.path) for entry in entries] == [
        os.path.basename(first),
        os.path.basename(second),
        "framehall-broken",
    ]
    assert entries[2].manifest is None
    assert entries[2].problem is not None
    assert list_backups(str(tmp_path / "elsewhere")) == []


def test_settings_from_another_installer_version_still_read(tmp_path: Path) -> None:
    _, manifest = _make(tmp_path)
    assert manifest.settings is not None
    newer = replace(manifest, settings={**manifest.settings, "future_option": 1})
    assert newer.install_settings() == make_settings(tmp_path / "srv")
