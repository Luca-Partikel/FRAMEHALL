"""Maintenance operations against fake commands: restore, rollback, update, repair, uninstall."""

from __future__ import annotations

import glob
import json
import os
import shutil
import stat
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest

from framehall_installer.manage import backup
from framehall_installer.manage.backup import MANIFEST, list_backups
from framehall_installer.manage.installation import Installation
from framehall_installer.manage.maintenance import removable, repair_operation, uninstall_operation
from framehall_installer.manage.operation import Operation, Task, run_operation
from framehall_installer.manage.restore import (
    SYNC_PASSWORD_SQL,
    backup_operation,
    restore_operation,
)
from framehall_installer.manage.update import project_changes, update_operation
from framehall_installer.plan.commands import CommandFailedError
from framehall_installer.plan.plan import StepKind
from framehall_installer.plan.project import check_bundle, project_content
from framehall_installer.plan.runner import EventKind, RunEvent
from framehall_installer.plan.state import load_state
from tests.fakes import FakeCommands
from tests.manage_support import (
    DEPLOY,
    PICTURE,
    FakeSteps,
    make_commands,
    make_data_root,
    make_installation,
    make_settings,
)

COMPOSE = ("docker", "compose", "--progress", "plain")
PG_DUMP = (*COMPOSE, "exec", "-T", "postgres", "pg_dump")
PG_RESTORE = (*COMPOSE, "exec", "-T", "postgres", "pg_restore")


@pytest.fixture(autouse=True)
def _own_files_are_known(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backup, "KNOWN_OWNERS", backup.KNOWN_OWNERS | {os.getuid(), os.getgid()})
    monkeypatch.setattr(backup, "free_space", lambda _path: 100 * 1024**3)


def run(operation: Operation, tmp_path: Path) -> tuple[bool, list[RunEvent]]:
    events: list[RunEvent] = []
    ok = run_operation(operation, events.append, log_path=str(tmp_path / "installer.log"))
    return ok, events


def failure(events: list[RunEvent]) -> str:
    failed = [event for event in events if event.kind is EventKind.FAILED]
    assert len(failed) == 1
    return failed[0].message


def root_of(installation: Installation) -> Path:
    return Path(installation.data_root)


def make_backup(installation: Installation, tmp_path: Path, dump: bytes = b"original") -> str:
    commands = installation.commands
    assert isinstance(commands, FakeCommands)
    commands.files[PG_DUMP] = dump
    ok, _ = run(backup_operation(installation), tmp_path)
    assert ok
    return list_backups(installation.data_root)[-1].path


def change_everything(installation: Installation) -> None:
    """What happens after a backup: new metadata and pictures, new config, a new project file."""
    root = root_of(installation)
    (root / "metadata/added.jpg").write_bytes(b"new")
    (root / "profiles/avatars/ab" / PICTURE).write_bytes(b"picture-2")
    (root / "config/core/config.toml").write_text("name = 'changed'\n")
    (root / "config/compose/compose.yaml").write_text("services: {current: {}}\n")
    commands = installation.commands
    assert isinstance(commands, FakeCommands)
    commands.files[PG_DUMP] = b"current"


def restores(commands: FakeCommands) -> list[bytes]:
    return [data for argv, data in commands.stdin if argv[: len(PG_RESTORE)] == PG_RESTORE]


def leftovers(root: Path) -> list[str]:
    return sorted(
        name
        for name in os.listdir(root)
        if ".before-" in name or ".failed-" in name or name.startswith(".")
    )


# --- the operation runner -------------------------------------------------------------------


def test_tasks_run_in_order_and_are_logged(tmp_path: Path) -> None:
    done: list[str] = []

    def one(log: Callable[[str], None]) -> None:
        done.append("one")
        log("hello")

    operation = Operation(
        name="demo",
        title="Demo",
        tasks=(
            Task(title="One", action=one),
            Task(title="Two", action=lambda log: done.append("two")),
        ),
        success="Done.",
    )
    ok, events = run(operation, tmp_path)
    assert ok
    assert done == ["one", "two"]
    assert [event.kind for event in events] == [
        EventKind.STEP_STARTED,
        EventKind.LOG,
        EventKind.STEP_FINISHED,
        EventKind.STEP_STARTED,
        EventKind.STEP_FINISHED,
        EventKind.FINISHED,
    ]
    log = (tmp_path / "installer.log").read_text()
    assert "demo log step 1: hello" in log
    assert "demo finished" in log


def test_a_failure_runs_recovery_and_says_what_it_did(tmp_path: Path) -> None:
    def boom(_log: object) -> None:
        raise ValueError("disk on fire")

    operation = Operation(
        name="demo",
        title="Demo",
        tasks=(Task(title="Burn", action=boom), Task(title="Never", action=lambda log: None)),
        success="Done.",
        recover=lambda log: "Put out.",
    )
    ok, events = run(operation, tmp_path)
    assert not ok
    assert failure(events) == "Burn failed: disk on fire. Put out."
    assert not any(event.message == "Never" for event in events)


def test_a_failing_recovery_is_reported_not_hidden(tmp_path: Path) -> None:
    def boom(_log: object) -> None:
        raise ValueError("first")

    def worse(_log: object) -> str:
        raise ValueError("second")

    operation = Operation(
        name="demo",
        title="Demo",
        tasks=(Task(title="Burn", action=boom),),
        success="Done.",
        recover=worse,
    )
    _, events = run(operation, tmp_path)
    assert failure(events) == "Burn failed: first. Putting things back failed too: second"


def test_an_abort_stops_before_the_next_task(tmp_path: Path) -> None:
    operation = Operation(
        name="demo", title="Demo", tasks=(Task(title="One", action=lambda log: None),), success=""
    )
    events: list[RunEvent] = []
    assert not run_operation(operation, events.append, lambda: True, log_path=None)
    assert events[-1].kind is EventKind.ABORTED


def test_an_unusable_log_file_stops_before_anything_runs(tmp_path: Path) -> None:
    (tmp_path / "target").write_text("")
    (tmp_path / "installer.log").symlink_to(tmp_path / "target")
    done: list[str] = []
    operation = Operation(
        name="demo",
        title="Demo",
        tasks=(Task(title="One", action=lambda log: done.append("x")),),
        success="",
    )
    ok, events = run(operation, tmp_path)
    assert not ok
    assert done == []
    assert "Cannot open the log file" in failure(events)


# --- restore -----------------------------------------------------------------------------------


def test_a_restore_brings_back_data_and_keeps_the_installed_project(tmp_path: Path) -> None:
    installation = make_installation(tmp_path)
    root = root_of(installation)
    saved = make_backup(installation, tmp_path)
    change_everything(installation)
    commands = installation.commands
    assert isinstance(commands, FakeCommands)
    commands.calls.clear()

    ok, events = run(restore_operation(installation, saved), tmp_path)

    assert ok, events
    assert not (root / "metadata/added.jpg").exists()
    assert (root / "metadata/artwork/poster.jpg").read_bytes() == b"poster-1"
    assert (root / "profiles/avatars/ab" / PICTURE).read_bytes() == b"picture-1"
    assert (root / "config/core/config.toml").read_text() == "name = 'old'\n"
    assert (root / "config/compose/compose.yaml").read_text() == "services: {current: {}}\n"
    assert (root / "media/movies/film.mkv").read_bytes() == b"film"
    assert leftovers(root) == []
    reasons = [entry.manifest.reason for entry in list_backups(str(root)) if entry.manifest]
    assert reasons == ["manual", "before-restore"]
    argvs = commands.argvs()
    down = argvs.index((*COMPOSE, "down", "--remove-orphans"))
    assert argvs.index(next(a for a in argvs if "pg_restore" in a)) > down
    assert [data for argv, data in commands.stdin if "--file=-" in argv] == [
        SYNC_PASSWORD_SQL.encode()
    ]
    assert restores(commands) == [b"original"]
    assert (*COMPOSE, "exec", "-T", "postgres", "psql", "--username=framehall", "--dbname=postgres",
            "--no-psqlrc", "--tuples-only", "--no-align", "--set=ON_ERROR_STOP=1",
            "--command=DROP DATABASE IF EXISTS framehall WITH (FORCE)") in argvs  # fmt: skip
    steps = installation.deploy
    assert isinstance(steps, FakeSteps)
    # The installed version's data root: init-data-root.sh runs before the start.
    assert steps.kinds() == [StepKind.PREPARE_DATA_ROOT, StepKind.START, StepKind.CHECK_READY]
    assert {image for _, image, _ in steps.calls} == {"framehall-core:old"}


def _as_format_1(path: str) -> None:
    """Turn a backup into one from before profiles/ (format 1, no profiles.tar)."""
    manifest = json.loads(Path(path, MANIFEST).read_text())
    manifest["format"] = 1
    manifest["files"] = [entry for entry in manifest["files"] if entry["name"] != "profiles.tar"]
    Path(path, MANIFEST).write_text(json.dumps(manifest))
    Path(path, "profiles.tar").unlink()


def test_a_backup_from_before_profiles_restores_with_profiles_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A format 1 backup keeps its profile pictures in metadata/avatars, so
    # profiles/ starts empty, as it was then; init-data-root.sh (the step
    # before the start) moves the pictures for the installed version.
    owner = (os.getuid(), os.getgid(), stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP)
    monkeypatch.setitem(backup.DIRECTORY_OWNERS, "profiles", owner)
    installation = make_installation(tmp_path)
    root = root_of(installation)
    saved = make_backup(installation, tmp_path)
    _as_format_1(saved)
    change_everything(installation)
    ok, events = run(restore_operation(installation, saved, safety_backup=False), tmp_path)
    assert ok, events
    assert not (root / "metadata/added.jpg").exists()
    profiles = root / "profiles"
    assert list(profiles.iterdir()) == []
    status = profiles.stat()
    assert (status.st_uid, status.st_gid, stat.S_IMODE(status.st_mode)) == owner
    assert any(event.message == "profiles/ starts empty: the backup is older than it"
               for event in events)  # fmt: skip
    kept = leftovers(root)
    assert [name.split(".")[0] for name in kept] == ["config", "metadata", "profiles"]
    assert (root / kept[2] / "avatars/ab" / PICTURE).read_bytes() == b"picture-2"
    steps = installation.deploy
    assert isinstance(steps, FakeSteps)
    assert steps.kinds()[0] is StepKind.PREPARE_DATA_ROOT


def test_without_a_safety_backup_the_previous_directories_stay(tmp_path: Path) -> None:
    installation = make_installation(tmp_path)
    root = root_of(installation)
    saved = make_backup(installation, tmp_path)
    change_everything(installation)
    ok, events = run(restore_operation(installation, saved, safety_backup=False), tmp_path)
    assert ok
    kept = leftovers(root)
    assert [name.split(".")[0] for name in kept] == ["config", "metadata", "profiles"]
    assert (root / kept[1] / "added.jpg").read_bytes() == b"new"
    assert any("delete it once all is well" in event.message for event in events)


def test_a_failed_restore_puts_files_and_database_back(tmp_path: Path) -> None:
    steps = FakeSteps(fail_times={StepKind.START: 1})
    installation = make_installation(tmp_path, steps=steps)
    root = root_of(installation)
    saved = make_backup(installation, tmp_path)
    change_everything(installation)

    ok, events = run(restore_operation(installation, saved), tmp_path)

    assert not ok
    message = failure(events)
    assert message.startswith("Start FRAMEHALL failed: start failed.")
    assert "config/, metadata/ and profiles/ are back as they were" in message
    assert "the database is back from the safety backup" in message
    assert "FRAMEHALL runs again with its previous data" in message
    assert (root / "metadata/added.jpg").read_bytes() == b"new"
    assert (root / "config/core/config.toml").read_text() == "name = 'changed'\n"
    commands = installation.commands
    assert isinstance(commands, FakeCommands)
    assert restores(commands) == [b"original", b"current"]
    assert steps.kinds() == [StepKind.PREPARE_DATA_ROOT, StepKind.START, StepKind.START]
    aside = [name.split(".", 1) for name in leftovers(root)]
    assert [directory for directory, _ in aside] == ["config", "metadata", "profiles"]
    assert len({suffix for _, suffix in aside}) == 1
    assert aside[0][1].startswith("failed-restore-")


def test_a_backup_others_could_change_is_not_restored(tmp_path: Path) -> None:
    installation = make_installation(tmp_path)
    saved = make_backup(installation, tmp_path)
    risky = replace(installation, path_check=lambda _path: [_Problem()])  # type: ignore[list-item]
    commands = installation.commands
    assert isinstance(commands, FakeCommands)
    commands.calls.clear()
    ok, events = run(restore_operation(risky, saved), tmp_path)
    assert not ok
    assert "another user could change this backup" in failure(events)
    assert "Nothing was changed." in failure(events)
    assert commands.calls == []


class _Problem:
    message = "/srv is writable by others."


def test_a_backup_with_a_file_others_can_change_is_not_restored(tmp_path: Path) -> None:
    installation = make_installation(tmp_path)
    saved = make_backup(installation, tmp_path)
    Path(saved, "config.tar").chmod(0o666)
    commands = installation.commands
    assert isinstance(commands, FakeCommands)
    commands.calls.clear()
    ok, events = run(restore_operation(installation, saved), tmp_path)
    assert not ok
    message = failure(events)
    assert "another user could change this backup" in message
    assert "config.tar can be changed by its group or other users." in message
    assert f"sudo cp -r {saved} {root_of(installation)}/backups/" in message
    assert "chown" not in message  # a process holding a file open keeps write access
    assert "Nothing was changed." in message
    assert commands.calls == []


@dataclass
class _SwappingCommands(FakeCommands):
    """Replaces the backup's files when FRAMEHALL stops, after the check."""

    backup: str = ""

    def run(self, argv: Sequence[str], **options: Any) -> None:
        if "down" in argv and self.backup:
            for name in ("database.dump", "config.tar"):
                Path(self.backup, name).unlink()
                Path(self.backup, name).write_bytes(b"swapped")
            self.backup = ""
        super().run(argv, **options)


def test_a_restore_uses_the_files_it_checked_even_if_they_are_replaced(tmp_path: Path) -> None:
    commands = _SwappingCommands(outputs=make_commands().outputs)
    installation = make_installation(tmp_path, commands=commands)
    root = root_of(installation)
    saved = make_backup(installation, tmp_path)
    change_everything(installation)
    commands.backup = saved

    ok, events = run(restore_operation(installation, saved, safety_backup=False), tmp_path)

    assert ok, events
    assert Path(saved, "database.dump").read_bytes() == b"swapped"
    assert restores(commands) == [b"original"]
    assert (root / "config/core/config.toml").read_text() == "name = 'old'\n"


def test_the_password_sync_keeps_the_password_out_of_postgres_logs() -> None:
    lines = SYNC_PASSWORD_SQL.splitlines()
    assert lines[:2] == ["SET log_min_error_statement = panic;", "SET log_statement = 'none';"]
    assert lines[-1] == "ALTER ROLE framehall PASSWORD :'password';"


def test_a_damaged_backup_changes_nothing(tmp_path: Path) -> None:
    installation = make_installation(tmp_path)
    saved = make_backup(installation, tmp_path)
    Path(saved, "config.tar").write_bytes(b"damaged")
    commands = installation.commands
    assert isinstance(commands, FakeCommands)
    commands.calls.clear()
    ok, events = run(restore_operation(installation, saved), tmp_path)
    assert not ok
    assert "checksum" in failure(events) or "bytes" in failure(events)
    assert commands.calls == []


# --- rollback ----------------------------------------------------------------------------------


def test_a_rollback_brings_back_the_version_and_its_settings(tmp_path: Path) -> None:
    old = make_installation(tmp_path)
    saved = make_backup(old, tmp_path)
    change_everything(old)
    steps = FakeSteps()
    newer = make_installation(
        tmp_path,
        commands=old.commands,  # type: ignore[arg-type]
        steps=steps,
        settings=make_settings(root_of(old), core_image="framehall-core:new"),
    )
    ok, events = run(restore_operation(newer, saved, version=True), tmp_path)
    assert ok, events
    root = root_of(old)
    assert (root / "config/compose/compose.yaml").read_text() == "services: {}\n"
    assert steps.kinds() == [StepKind.PULL_IMAGES, StepKind.START, StepKind.CHECK_READY]
    assert {image for _, image, _ in steps.calls} == {"framehall-core:old"}
    state = load_state(newer.state_path)
    assert state is not None
    assert state.settings.core_image == "framehall-core:old"
    assert state.message.startswith("rolled back with framehall-")


def test_a_rollback_only_goes_back_within_the_same_data_root(tmp_path: Path) -> None:
    first = make_installation(tmp_path / "a")
    saved = make_backup(first, tmp_path)
    other = make_installation(tmp_path / "b")
    ok, events = run(restore_operation(other, saved, version=True), tmp_path)
    assert not ok
    assert "comes from the data root" in failure(events)


# --- update ------------------------------------------------------------------------------------


def updated(installation: Installation, image: str = "framehall-core:new") -> Operation:
    plan = installation.planner(replace(installation.settings, core_image=image))
    return update_operation(installation, plan)


def test_an_update_prepares_backs_up_switches_and_records_the_version(tmp_path: Path) -> None:
    steps = FakeSteps()
    installation = make_installation(tmp_path, steps=steps)
    root = root_of(installation)
    commands = installation.commands
    assert isinstance(commands, FakeCommands)

    ok, events = run(updated(installation), tmp_path)

    assert ok, events
    assert steps.kinds() == [
        StepKind.WRITE_PROJECT,
        StepKind.PULL_IMAGES,
        StepKind.PREPARE_DATA_ROOT,
        StepKind.START,
        StepKind.CHECK_READY,
    ]
    assert {image for _, image, _ in steps.calls} == {"framehall-core:new"}
    staged = steps.calls[0][2]
    assert staged is not None
    assert staged.startswith(f"{root}/.update-")
    assert steps.calls[1][2] == staged
    validation = [cwd for argv, cwd, _ in commands.calls if argv[4:] == ("config", "--quiet")]
    assert validation == [staged]
    assert (root / "config/compose/.env").read_text() == "FRAMEHALL_IMAGE='framehall-core:new'\n"
    assert leftovers(root) == []
    assert not glob.glob(f"{root}/config/compose.before-update-*")
    reasons = [entry.manifest.reason for entry in list_backups(str(root)) if entry.manifest]
    assert reasons == ["before-update"]
    with open(Path(list_backups(str(root))[0].path, "manifest.json")) as handle:
        assert '"core_image": "framehall-core:old"' in handle.read()
    state = load_state(installation.state_path)
    assert state is not None
    assert state.settings.core_image == "framehall-core:new"


@pytest.mark.parametrize(
    ("own_lines", "noted"),
    [("", True), ("FRAMEHALL_SEARCH_LOOKUPS=false\n", False)],
)
def test_an_update_says_what_search_may_send(tmp_path: Path, own_lines: str, noted: bool) -> None:
    installation = make_installation(tmp_path)
    env = root_of(installation) / "config/compose/.env"
    env.write_text(env.read_text() + own_lines)
    ok, events = run(updated(installation), tmp_path)
    assert ok, events
    finished = events[-1]
    assert finished.kind is EventKind.FINISHED
    assert finished.message.startswith("FRAMEHALL is updated to framehall-core:new and ready.")
    assert ("FRAMEHALL_SEARCH_LOOKUPS=false" in finished.message) is noted


def test_an_update_that_fails_to_prepare_changes_nothing(tmp_path: Path) -> None:
    steps = FakeSteps(fail={StepKind.PULL_IMAGES: CommandFailedError(["docker"], "no network")})
    installation = make_installation(tmp_path, steps=steps)
    root = root_of(installation)
    commands = installation.commands
    assert isinstance(commands, FakeCommands)
    ok, events = run(updated(installation), tmp_path)
    assert not ok
    assert failure(events).endswith(
        "Nothing was changed: FRAMEHALL keeps running the current version."
    )
    assert not any("down" in argv for argv in commands.argvs())
    assert (root / "config/compose/compose.yaml").read_text() == "services: {}\n"
    assert leftovers(root) == []
    assert list_backups(str(root)) == []


def test_an_update_whose_backup_fails_starts_the_current_version_again(tmp_path: Path) -> None:
    steps = FakeSteps()
    commands = make_commands(fail={PG_DUMP: "disk full"})
    installation = make_installation(tmp_path, steps=steps, commands=commands)
    ok, events = run(updated(installation), tmp_path)
    assert not ok
    assert failure(events).endswith(
        "Nothing was changed: FRAMEHALL runs the current version again."
    )
    assert steps.calls[-1] == (StepKind.START, "framehall-core:old", None)
    assert leftovers(root_of(installation)) == []


def test_an_update_that_does_not_start_rolls_back_with_the_backup(tmp_path: Path) -> None:
    steps = FakeSteps(fail_times={StepKind.START: 1})
    installation = make_installation(tmp_path, steps=steps)
    root = root_of(installation)
    commands = installation.commands
    assert isinstance(commands, FakeCommands)
    commands.files[PG_DUMP] = b"before-update"

    ok, events = run(updated(installation), tmp_path)

    assert not ok
    message = failure(events)
    assert message.startswith("Start the new version (migrates the database) failed")
    assert "Rolled back: FRAMEHALL runs framehall-core:old again" in message
    assert (root / "config/compose/compose.yaml").read_text() == "services: {}\n"
    assert (root / "config/compose/.env").read_text() == "FRAMEHALL_IMAGE='framehall-core:old'\n"
    assert restores(commands) == [b"before-update"]
    assert steps.calls[-2:] == [
        (StepKind.START, "framehall-core:old", None),
        (StepKind.CHECK_READY, "framehall-core:old", None),
    ]
    assert leftovers(root) == []
    assert load_state(installation.state_path) is None


def test_a_rollback_that_fails_too_says_how_to_roll_back_by_hand(tmp_path: Path) -> None:
    steps = FakeSteps(fail={StepKind.START: RuntimeError("no start")})
    installation = make_installation(tmp_path, steps=steps)
    ok, events = run(updated(installation), tmp_path)
    assert not ok
    message = failure(events)
    assert "Putting things back failed too: no start." in message
    assert "Roll back by hand: framehall-installer rollback framehall-" in message


def test_project_changes_compares_with_the_bundle(tmp_path: Path) -> None:
    installation = make_installation(tmp_path)
    plan = installation.plan
    assert project_changes(installation, plan) == ["compose.yaml", "compose.caddy.yaml",
                                                   "caddy/Caddyfile", ".env"]  # fmt: skip
    for name, content in project_content(plan, check_bundle(str(DEPLOY))).items():
        path = Path(installation.compose_dir, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    assert project_changes(installation, plan) == []
    newer = installation.planner(replace(installation.settings, core_image="framehall-core:new"))
    assert project_changes(installation, newer) == [".env"]


# --- repair and uninstall --------------------------------------------------------------------


def test_repair_runs_every_installation_step_with_the_saved_settings(tmp_path: Path) -> None:
    steps = FakeSteps()
    installation = make_installation(tmp_path, steps=steps)
    operation = repair_operation(installation)
    assert [task.title for task in operation.tasks] == [
        step.title for step in installation.plan.steps
    ]
    ok, _ = run(operation, tmp_path)
    assert ok
    assert steps.kinds() == [step.kind for step in installation.plan.steps]


STOP_METADATA = ("docker", "compose", "--progress", "plain", "stop", "metadata")


def test_repair_stops_the_metadata_worker_while_profile_pictures_move(tmp_path: Path) -> None:
    # Security MV-1: with the worker stopped, nothing swaps a folder in
    # metadata/avatars while init-data-root.sh renames pictures out of it.
    commands = make_commands()
    installation = make_installation(tmp_path, commands=commands)
    root = root_of(installation)
    shutil.rmtree(root / "profiles/avatars")
    (root / "metadata/avatars/ab").mkdir(parents=True)
    ok, events = run(repair_operation(installation), tmp_path)
    assert ok, events
    assert isinstance(commands, FakeCommands)
    assert STOP_METADATA in commands.argvs()
    assert any("stopped the metadata worker" in event.message for event in events)
    # Once profiles/avatars exists, no move is pending: the worker keeps running.
    (root / "profiles/avatars").mkdir()
    commands.calls.clear()
    ok, _ = run(repair_operation(installation), tmp_path)
    assert ok
    assert STOP_METADATA not in commands.argvs()


def test_repair_goes_on_when_the_metadata_worker_cannot_be_stopped(tmp_path: Path) -> None:
    commands = make_commands(fail={STOP_METADATA: "no such service: metadata"})
    steps = FakeSteps()
    installation = make_installation(tmp_path, commands=commands, steps=steps)
    shutil.rmtree(root_of(installation) / "profiles/avatars")
    (root_of(installation) / "metadata/avatars").mkdir(parents=True)
    ok, events = run(repair_operation(installation), tmp_path)
    assert ok, events
    assert any("was not stopped (" in event.message for event in events)
    assert steps.kinds() == [step.kind for step in installation.plan.steps]


def test_uninstall_keeps_the_data_by_default(tmp_path: Path) -> None:
    installation = make_installation(tmp_path)
    installation.save(installation.plan, "installed")
    root = root_of(installation)
    before = sorted(os.listdir(root))
    ok, events = run(uninstall_operation(installation), tmp_path)
    assert ok
    commands = installation.commands
    assert isinstance(commands, FakeCommands)
    assert commands.calls == [
        ((*COMPOSE, "down", "--remove-orphans"), installation.compose_dir, {}),
    ]
    assert sorted(os.listdir(root)) == before
    assert not os.path.exists(installation.state_path)
    assert any(event.message == f"kept {root}" for event in events)


def test_uninstall_can_remove_the_images(tmp_path: Path) -> None:
    installation = make_installation(tmp_path)
    run(uninstall_operation(installation, remove_images=True), tmp_path)
    commands = installation.commands
    assert isinstance(commands, FakeCommands)
    assert commands.argvs() == [(*COMPOSE, "down", "--remove-orphans", "--rmi", "all")]


def test_uninstall_with_data_removal_keeps_media_downloads_and_backups(tmp_path: Path) -> None:
    installation = make_installation(tmp_path)
    root = root_of(installation)
    (root / "config.before-restore-20261208T000000Z").mkdir()
    (root / ".update-20261208T000000Z").mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    os.rmdir(root / "logs")
    (root / "logs").symlink_to(outside)

    ok, events = run(uninstall_operation(installation, remove_data=True), tmp_path)

    assert ok, events
    assert sorted(os.listdir(root)) == ["backups", "downloads", "media"]
    assert (root / "media/movies/film.mkv").read_bytes() == b"film"
    assert (outside / "keep.txt").read_text() == "keep"
    reasons = [entry.manifest.reason for entry in list_backups(str(root)) if entry.manifest]
    assert reasons == ["before-uninstall"]


def test_uninstall_deletes_an_interrupted_move_of_profile_pictures(tmp_path: Path) -> None:
    installation = make_installation(tmp_path)
    root = root_of(installation)
    (root / ".profiles-moving" / "avatars").mkdir(parents=True)
    assert str(root / ".profiles-moving") in removable(str(root), None)
    ok, _ = run(uninstall_operation(installation, remove_data=True, backup=False), tmp_path)
    assert ok
    assert not (root / ".profiles-moving").exists()
    assert not (root / "profiles").exists()


def test_uninstall_never_deletes_a_media_directory_inside_what_it_removes(tmp_path: Path) -> None:
    root = tmp_path / "srv"
    installation = make_installation(
        tmp_path, settings=make_settings(root, media_root=str(root / "metadata" / "library"))
    )
    (root / "metadata" / "library").mkdir()
    paths = removable(str(root), installation.settings.media_root)
    assert str(root / "metadata") not in paths
    assert str(root / "database") in paths
    ok, _ = run(uninstall_operation(installation, remove_data=True, backup=False), tmp_path)
    assert ok
    assert (root / "metadata" / "library").is_dir()
    assert list_backups(str(root)) == []


def test_uninstall_keeps_media_inside_a_removed_directory_of_a_linked_data_root(
    tmp_path: Path,
) -> None:
    real = tmp_path / "disk" / "framehall"
    make_data_root(real)
    (real / "cache" / "library").mkdir()
    (real / "cache" / "library" / "film.mkv").write_bytes(b"film")
    linked = tmp_path / "srv"
    linked.symlink_to(real)
    # Typed through the link or as the real path: the media directory stays.
    for media in (real / "cache" / "library", linked / "cache" / "library"):
        paths = removable(str(linked), str(media))
        assert str(linked / "cache") not in paths
        assert str(linked / "database") in paths
        paths = removable(str(real), str(media))
        assert str(real / "cache") not in paths
    settings = make_settings(linked, media_root=str(real / "cache" / "library"))
    installation = make_installation(tmp_path, settings=settings)
    ok, _ = run(uninstall_operation(installation, remove_data=True, backup=False), tmp_path)
    assert ok
    assert (real / "cache" / "library" / "film.mkv").read_bytes() == b"film"
    assert not (real / "database").exists()


def test_uninstall_without_a_compose_project_still_forgets_the_installation(
    tmp_path: Path,
) -> None:
    installation = make_installation(tmp_path)
    installation.save(installation.plan, "installed")
    for path in sorted(Path(installation.compose_dir).rglob("*"), reverse=True):
        path.rmdir() if path.is_dir() else path.unlink()
    os.rmdir(installation.compose_dir)
    ok, events = run(uninstall_operation(installation), tmp_path)
    assert ok
    assert any("no Compose project" in event.message for event in events)
    assert not os.path.exists(installation.state_path)
