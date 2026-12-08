"""Updating an installation to this installer's bundle and a new Core image.

1. The new Compose project is written to ``<data>/.update-<time>/compose``
   (root only, outside what a backup holds), checked with ``docker compose
   config`` and its images are downloaded, while the current version keeps
   running. Nothing has changed yet.
2. FRAMEHALL stops.
3. A backup is made (reason ``before-update``). With the stack stopped it
   holds exactly the state the update starts from.
4. ``config/compose`` becomes ``config/compose.before-update-<time>`` and the
   new project takes its place; the new bundle prepares the data root
   (directories a new version needs).
5. The new version starts and migrates the database.
6. Readiness is checked, the installer records the new settings and the old
   project is removed (the backup holds it).

If a step before the switch fails, the new project is removed and the
current version starts again. After the switch, the update rolls back: the
stack stops, ``config/`` (with the old project), ``metadata/``,
``profiles/`` and the database come back from the before-update backup, and
the old version starts and is checked. ``rollback`` does the same by hand, later.
"""

from __future__ import annotations

import glob
import os
import shutil
from dataclasses import dataclass

from framehall_installer.manage.backup import BACKED_UP, create_backup, open_backup
from framehall_installer.manage.installation import Installation, Log
from framehall_installer.manage.operation import Operation, OperationError, Task
from framehall_installer.manage.restore import FilesRestore, restore_database, stop_stack
from framehall_installer.plan.executor import compose_argv
from framehall_installer.plan.plan import Plan, StepKind
from framehall_installer.plan.project import (
    check_bundle,
    env_content,
    project_content,
    search_lookups_note,
)

WORK_PREFIX = ".update-"


def project_changes(installation: Installation, plan: Plan) -> list[str]:
    """Files of the Compose project that ``plan`` would change ([] = up to date)."""
    current = installation.compose_dir
    changed = []
    for name, content in project_content(plan, check_bundle(installation.bundle)).items():
        path = os.path.join(current, name)
        try:
            with open(path, "rb") as handle:
                if handle.read() == content:
                    continue
        except FileNotFoundError:
            pass
        changed.append(name)
    return changed


@dataclass
class _Progress:
    stopped: bool = False
    backup: str | None = None
    switched: bool = False
    saved: bool = False


def update_operation(installation: Installation, plan: Plan) -> Operation:
    """Update the installation to ``plan`` (new settings, this installer's bundle)."""
    old = installation.plan
    compose_dir = installation.compose_dir
    commands = installation.commands
    stamp = installation.stamp()
    work = os.path.join(installation.data_root, f"{WORK_PREFIX}{stamp}")
    staged = os.path.join(work, "compose")
    previous_project = f"{compose_dir}.before-update-{stamp}"
    progress = _Progress()

    def prepare(log: Log) -> None:
        for leftover in sorted(glob.glob(os.path.join(installation.data_root, f"{WORK_PREFIX}*"))):
            shutil.rmtree(leftover)
            log(f"removed {leftover} left from an earlier attempt")
        os.mkdir(work, 0o700)
        os.mkdir(staged, 0o755)
        installation.step(StepKind.WRITE_PROJECT, log, plan, directory=staged)
        commands.output(compose_argv("config", "--quiet"), cwd=staged)
        log("the new Compose project is valid")
        installation.step(StepKind.PULL_IMAGES, log, plan, directory=staged)

    def stop(log: Log) -> None:
        progress.stopped = True
        stop_stack(commands, compose_dir, log)

    def backup(log: Log) -> None:
        progress.backup, _ = create_backup(
            settings=old.settings,
            commands=commands,
            log=log,
            reason="before-update",
            now=installation.now,
        )
        # The backup started PostgreSQL; the switch needs everything stopped.
        stop_stack(commands, compose_dir, log)

    def switch(log: Log) -> None:
        os.rename(compose_dir, previous_project)
        progress.switched = True
        os.rename(staged, compose_dir)
        shutil.rmtree(work)
        log(f"the new Compose project is in place (previous one in {previous_project})")
        installation.step(StepKind.PREPARE_DATA_ROOT, log, plan)

    def start(log: Log) -> None:
        installation.step(StepKind.START, log, plan)

    def ready(log: Log) -> None:
        installation.step(StepKind.CHECK_READY, log, plan)
        installation.save(plan, f"updated to {plan.settings.core_image}")
        progress.saved = True
        log(f"the installer now records {plan.settings.core_image}")
        shutil.rmtree(previous_project)
        log(f"removed {previous_project} (the backup {progress.backup} holds it)")

    def recover(log: Log) -> str:
        if progress.saved:
            return "The update worked; only cleaning up failed."
        if not progress.switched:
            shutil.rmtree(work, ignore_errors=True)
            if not progress.stopped:
                return "Nothing was changed: FRAMEHALL keeps running the current version."
            installation.step(StepKind.START, log)
            return "Nothing was changed: FRAMEHALL runs the current version again."
        if progress.backup is None:  # pragma: no cover - the switch comes after the backup
            raise OperationError("there is no backup to roll back to")
        try:
            roll_back(installation, progress.backup, stamp, log)
        except Exception as exc:
            raise OperationError(
                f"{exc}. Roll back by hand: framehall-installer rollback "
                f"{os.path.basename(progress.backup)} --yes"
            ) from exc
        return (
            f"Rolled back: FRAMEHALL runs {old.settings.core_image} again with its data from "
            f"before the update ({progress.backup})."
        )

    return Operation(
        name="update",
        title=f"Update FRAMEHALL to {plan.settings.core_image}",
        tasks=(
            Task(title="Prepare the new version (FRAMEHALL keeps running)", action=prepare),
            Task(title="Stop FRAMEHALL", action=stop),
            Task(title=f"Back up {BACKED_UP}", action=backup),
            Task(title="Switch to the new version", action=switch),
            Task(title="Start the new version (migrates the database)", action=start),
            Task(title="Check that FRAMEHALL is ready", action=ready),
        ),
        success=" ".join(
            (
                f"FRAMEHALL is updated to {plan.settings.core_image} and ready.",
                *_search_note(plan),
            )
        ),
        recover=recover,
    )


def _search_note(plan: Plan) -> tuple[str, ...]:
    note = search_lookups_note(env_content(plan), plan.settings.data_root)
    return () if note is None else (note,)


def roll_back(installation: Installation, backup: str, stamp: str, log: Log) -> None:
    """Put the before-update backup back with its version, start and check it."""
    commands = installation.commands
    log(f"rolling back to {backup}")
    stop_stack(commands, installation.compose_dir, log)
    files = FilesRestore(
        root=installation.data_root,
        work=os.path.join(installation.data_root, f".rollback-{stamp}"),
        aside=f"failed-update-{stamp}",
        keep_project=False,
    )
    with open_backup(backup) as opened:
        files.run(opened, log)
        restore_database(commands, installation.compose_dir, opened, files.work, log)
    installation.step(StepKind.START, log)
    installation.step(StepKind.CHECK_READY, log)
    files.discard(log)
    files.clean()


__all__ = ["WORK_PREFIX", "project_changes", "roll_back", "update_operation"]
