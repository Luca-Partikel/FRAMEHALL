"""Repair and uninstall.

Repair runs the installation's steps again with the saved settings: every
step is idempotent, so it installs Docker if it went missing, recreates
missing directories and ownership, rewrites the Compose project from the
bundle (changed files are kept as ``<file>.previous``), downloads missing
images, recreates the containers and checks readiness. The data stays.

Uninstall removes FRAMEHALL's containers and networks and forgets the
installation. The data root stays unless ``remove_data`` is set; even then
``media/``, ``downloads/`` and ``backups/`` stay, and so does a media
directory elsewhere. Docker stays installed.
"""

from __future__ import annotations

import fnmatch
import os
import shutil

from framehall_installer.detect.installation import MANAGED_DIRECTORIES, PROFILES_MOVE
from framehall_installer.manage.backup import BACKED_UP, create_backup
from framehall_installer.manage.installation import Installation, Log
from framehall_installer.manage.operation import Operation, Task
from framehall_installer.plan.commands import CommandFailedError
from framehall_installer.plan.executor import compose_argv
from framehall_installer.plan.plan import StepKind

# Directories of the data root that uninstall --remove-data deletes.
REMOVED_DIRECTORIES = (*MANAGED_DIRECTORIES, PROFILES_MOVE)
# What it keeps: the user's media and downloads, and the backups.
KEPT_DIRECTORIES = ("media", "downloads", "backups")
# Left by restores, rollbacks and updates.
LEFTOVER_PATTERNS = (
    "config.before-restore-*",
    "metadata.before-restore-*",
    "profiles.before-restore-*",
    "config.failed-*",
    "metadata.failed-*",
    "profiles.failed-*",
    ".restore-*",
    ".rollback-*",
    ".update-*",
)


def avatars_move_pending(data_root: str) -> bool:
    """Profile pictures wait in metadata/avatars for init-data-root.sh to move them."""
    old = os.path.join(data_root, "metadata", "avatars")
    new = os.path.join(data_root, "profiles", "avatars")
    return os.path.isdir(old) and not os.path.islink(old) and not os.path.lexists(new)


def _stop_metadata_worker(installation: Installation, log: Log) -> None:
    """Stop the metadata worker, which can write metadata/, while pictures move.

    init-data-root.sh renames the pictures out of metadata/avatars; with the
    worker stopped, nothing can swap a folder there meanwhile (Security MV-1).
    The start step starts it again.
    """
    try:
        installation.commands.run(
            compose_argv("stop", "metadata"),
            cwd=installation.compose_dir,
            on_line=log,
            timeout=120,
        )
    except (CommandFailedError, OSError) as exc:
        # No project, no such service or no Docker: then no worker runs either.
        log(f"the metadata worker was not stopped ({exc})")
        return
    log("stopped the metadata worker while profile pictures move to profiles/")


def repair_operation(installation: Installation) -> Operation:
    tasks = []
    for step in installation.plan.steps:

        def run(log: Log, kind: StepKind = step.kind) -> None:
            if kind is StepKind.PREPARE_DATA_ROOT and avatars_move_pending(installation.data_root):
                _stop_metadata_worker(installation, log)
            installation.step(kind, log)

        tasks.append(Task(title=step.title, action=run, details=step.details))
    return Operation(
        name="repair",
        title="Repair FRAMEHALL with its saved settings",
        tasks=tuple(tasks),
        success="FRAMEHALL is repaired and ready.",
    )


def removable(data_root: str, media_root: str | None) -> list[str]:
    """What ``uninstall --remove-data`` deletes in the data root, in order."""
    root = data_root.rstrip("/")
    try:
        names = sorted(os.listdir(root))
    except FileNotFoundError:
        return []
    chosen = [name for name in REMOVED_DIRECTORIES if name in names]
    chosen += [
        name
        for name in names
        if name not in chosen
        and any(fnmatch.fnmatchcase(name, pattern) for pattern in LEFTOVER_PATTERNS)
    ]
    paths = [os.path.join(root, name) for name in chosen]
    if media_root is not None:
        # Both sides resolved: the data root may be reached through a link.
        media = os.path.realpath(media_root)
        paths = [path for path in paths if not _holds(os.path.realpath(path), media)]
    return paths


def _holds(directory: str, path: str) -> bool:
    return path == directory or path.startswith(f"{directory.rstrip('/')}/")


def _remove(path: str) -> None:
    """Delete ``path``; a link is removed itself, never what it points to."""
    if os.path.islink(path) or not os.path.isdir(path):
        os.unlink(path)
    else:
        shutil.rmtree(path)


def uninstall_operation(
    installation: Installation,
    *,
    remove_data: bool = False,
    remove_images: bool = False,
    backup: bool = True,
) -> Operation:
    root = installation.data_root
    settings = installation.settings
    commands = installation.commands
    kept: list[str] = []

    def back_up(log: Log) -> None:
        create_backup(
            settings=settings,
            commands=commands,
            log=log,
            reason="before-uninstall",
            now=installation.now,
        )

    def remove_stack(log: Log) -> None:
        argv = ["down", "--remove-orphans"]
        if remove_images:
            argv += ["--rmi", "all"]
        if os.path.isdir(installation.compose_dir):
            commands.run(
                compose_argv(*argv), cwd=installation.compose_dir, on_line=log, timeout=600
            )
        else:
            log(f"no Compose project in {installation.compose_dir}: no containers to remove")

    def delete_data(log: Log) -> None:
        for path in removable(root, settings.media_root):
            _remove(path)
            log(f"removed {path}")

    def forget(log: Log) -> None:
        try:
            os.unlink(installation.state_path)
            log(f"removed {installation.state_path}")
        except FileNotFoundError:
            log(f"{installation.state_path} was already gone")
        for name in KEPT_DIRECTORIES if remove_data else ("",):
            path = os.path.join(root, name) if name else root
            if os.path.isdir(path):
                kept.append(path)
        if settings.media_root is not None:
            kept.append(settings.media_root)
        for path in kept:
            log(f"kept {path}")
        log("Docker stays installed")

    tasks = []
    if remove_data and backup:
        tasks.append(Task(title=f"Back up {BACKED_UP}", action=back_up))
    tasks.append(
        Task(
            title="Remove FRAMEHALL's containers and networks"
            + (" and its images" if remove_images else ""),
            action=remove_stack,
        )
    )
    if remove_data:
        tasks.append(
            Task(
                title="Delete the database, config/, metadata/, profiles/, cache/, transcode/ "
                "and logs/",
                action=delete_data,
            )
        )
    tasks.append(Task(title="Forget the installation", action=forget))
    if remove_data:
        success = (
            f"FRAMEHALL is uninstalled. {root} keeps media/, downloads/ and backups/; "
            "delete them by hand if you no longer need them."
        )
    else:
        success = (
            f"FRAMEHALL is uninstalled; its data stays in {root}. Installing again with the "
            "same data directory continues with it."
        )
    return Operation(
        name="uninstall",
        title="Uninstall FRAMEHALL" + (" and delete its data" if remove_data else ""),
        tasks=tuple(tasks),
        success=success,
    )


__all__ = [
    "KEPT_DIRECTORIES",
    "REMOVED_DIRECTORIES",
    "removable",
    "repair_operation",
    "uninstall_operation",
]
