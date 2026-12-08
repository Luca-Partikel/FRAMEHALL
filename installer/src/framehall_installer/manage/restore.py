"""Restoring a backup into the installation it belongs to.

The order keeps a way back at every point:

1. the backup is checked before anything changes: a location only root
   can change, every file root's and not writable by group or others,
   the manifest and every checksum. The files stay open, and everything
   later reads them from there (backup.open_backup);
2. a safety backup of the current state is made;
3. the stack is stopped;
4. ``config/``, ``metadata/`` and ``profiles/`` are unpacked next to the
   current ones and swapped in; the current ones stay as ``<dir>.before-restore-<time>``
   until the restore has worked. A format 1 backup has no ``profiles/``:
   it starts empty, as it was then, and the backup's profile pictures are
   in ``metadata/avatars``. The current Compose project
   (``config/compose``) is kept: it belongs to the version installed now,
   and the bundle's ``init-data-root.sh`` prepares the restored data root
   for it, moving such pictures to ``profiles/``. A rollback
   (``version=True``) restores the backup's project and settings too, so
   the version the backup was made with runs again on its data as it was;
5. the database is replaced: PostgreSQL's password is set to the restored
   secret, the database is dropped, created and filled with ``pg_restore``
   in one transaction;
6. the stack starts (an older schema is migrated) and readiness is checked.

If a step fails, the directories are swapped back and, once the database
was touched, the safety backup's database is restored the same way.
"""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
from dataclasses import dataclass, field

from framehall_installer.manage.backup import (
    ARCHIVES,
    BACKED_UP,
    DATABASE,
    DATABASE_DUMP,
    DATABASE_USER,
    DIRECTORY_OWNERS,
    BackupError,
    BackupOwnerError,
    OpenBackup,
    backups_directory,
    create_backup,
    extract_archive,
    open_backup,
    postgres_argv,
    psql_argv,
    start_database,
)
from framehall_installer.manage.installation import Installation, Log
from framehall_installer.manage.operation import Operation, OperationError, Task
from framehall_installer.plan.commands import Commands
from framehall_installer.plan.executor import compose_argv
from framehall_installer.plan.plan import Plan, StepKind

# psql reads the password from the secret inside the container, so it never
# appears on a command line or in the installer's log. The SET lines keep it
# out of PostgreSQL's log too, even if the statement failed or statement
# logging were on (the role is a superuser, so it may change both).
SYNC_PASSWORD_SQL = (
    "SET log_min_error_statement = panic;\n"
    "SET log_statement = 'none';\n"
    "\\set password `cat /run/secrets/postgres_password`\n"
    f"ALTER ROLE {DATABASE_USER} PASSWORD :'password';\n"
)
PROJECT = os.path.join("config", "compose")


def stop_stack(commands: Commands, compose_dir: str, log: Log) -> None:
    """Stop and remove the containers; the data in the data root stays."""
    commands.run(
        compose_argv("down", "--remove-orphans"), cwd=compose_dir, on_line=log, timeout=300
    )


def restore_database(
    commands: Commands, compose_dir: str, backup: OpenBackup, work: str, log: Log
) -> None:
    """Replace the database with the backup's dump, in one transaction.

    ``work``: a root-only directory for the password script.
    """
    start_database(commands, compose_dir, log)
    os.makedirs(work, mode=0o700, exist_ok=True)
    with tempfile.TemporaryFile(dir=work, buffering=0) as script:
        script.write(SYNC_PASSWORD_SQL.encode())
        script.seek(0)
        commands.run(
            postgres_argv(
                "psql",
                f"--username={DATABASE_USER}",
                "--dbname=postgres",
                "--no-psqlrc",
                "--set=ON_ERROR_STOP=1",
                "--file=-",
            ),
            cwd=compose_dir,
            on_line=log,
            stdin=script,
        )
    log("database password set from config/secrets")
    for statement in (
        f"DROP DATABASE IF EXISTS {DATABASE} WITH (FORCE)",
        f"CREATE DATABASE {DATABASE} OWNER {DATABASE_USER}",
    ):
        commands.output(psql_argv(statement, database="postgres"), cwd=compose_dir)
        log(statement)
    commands.run(
        postgres_argv(
            "pg_restore",
            f"--username={DATABASE_USER}",
            f"--dbname={DATABASE}",
            "--exit-on-error",
            "--single-transaction",
        ),
        cwd=compose_dir,
        on_line=log,
        timeout=3600,
        stdin=backup.file(DATABASE_DUMP),
    )
    log(f"database restored from {os.path.join(backup.path, DATABASE_DUMP)}")


@dataclass
class FilesRestore:
    """Puts a backup's ``config/``, ``metadata/`` and ``profiles/`` in place, and can undo that.

    The current directories are renamed to ``<dir>.<aside>`` (same disk, so
    nothing is copied) and stay until :meth:`discard` or :meth:`undo`.
    """

    root: str
    # A root-only directory on the data root's disk, created here.
    work: str
    # Suffix for the current directories: "before-restore-<time>".
    aside: str
    # Keep the current Compose project instead of the backup's.
    keep_project: bool = True
    swapped: list[tuple[str, str | None]] = field(default_factory=list)

    def run(self, backup: OpenBackup, log: Log) -> None:
        os.makedirs(self.work, mode=0o700, exist_ok=True)
        archives = backup.manifest.archives
        for archive, directory in archives.items():
            entries = extract_archive(backup.file(archive), self.work, directory)
            log(f"unpacked {directory}/ ({entries} entries)")
        for directory in ARCHIVES.values():
            if directory not in archives.values():
                # A format 1 backup is older than profiles/: its profile
                # pictures are in metadata/avatars, and profiles/ starts
                # empty, as it was then.
                path = os.path.join(self.work, directory)
                uid, gid, mode = DIRECTORY_OWNERS[directory]
                os.mkdir(path, stat.S_IRWXU)
                os.chown(path, uid, gid)
                os.chmod(path, mode)
                log(f"{directory}/ starts empty: the backup is older than it")
        restored_project = os.path.join(self.work, PROJECT)
        if self.keep_project:
            if os.path.lexists(restored_project):
                shutil.rmtree(restored_project)
            shutil.copytree(os.path.join(self.root, PROJECT), restored_project, symlinks=True)
            log("kept this installation's Compose project (config/compose)")
        elif not os.path.isdir(restored_project):
            raise BackupError("the backup holds no Compose project (config/compose)")
        else:
            log("restored the backup's Compose project (config/compose)")
        for directory in ARCHIVES.values():
            current = os.path.join(self.root, directory)
            aside = None
            if os.path.lexists(current):
                aside = f"{current}.{self.aside}"
                os.rename(current, aside)
            self.swapped.append((current, aside))
            os.rename(os.path.join(self.work, directory), current)
            log(f"restored {current}" + (f" (previous version in {aside})" if aside else ""))

    def asides(self) -> list[str]:
        return [aside for _, aside in self.swapped if aside]

    def undo(self, failed: str) -> bool:
        """Put the previous directories back; the restored ones become ``<dir>.<failed>``."""
        for current, aside in reversed(self.swapped):
            if os.path.lexists(current):
                os.rename(current, f"{current}.{failed}")
            if aside:
                os.rename(aside, current)
        undone = bool(self.swapped)
        self.swapped.clear()
        return undone

    def discard(self, log: Log) -> None:
        """Delete the previous directories (once a backup holds them)."""
        for aside in self.asides():
            shutil.rmtree(aside)
            log(f"removed {aside}")
        self.swapped.clear()

    def clean(self) -> None:
        shutil.rmtree(self.work, ignore_errors=True)


@dataclass
class _Progress:
    """What the restore changed so far, for putting it back."""

    # The checked backup, open until the operation ends.
    opened: OpenBackup | None = None
    safety_backup: str | None = None
    stopped: bool = False
    database_touched: bool = False
    saved: bool = False

    def backup(self) -> OpenBackup:
        if self.opened is None:  # pragma: no cover - the check task comes first
            raise OperationError("the backup was not checked")
        return self.opened

    def close(self) -> None:
        if self.opened is not None:
            self.opened.close()


def restore_operation(
    installation: Installation,
    backup: str,
    *,
    safety_backup: bool = True,
    version: bool = False,
) -> Operation:
    """Restore ``backup``; with ``version``, also the version it was made with."""
    root = installation.data_root
    compose_dir = installation.compose_dir
    commands = installation.commands
    stamp = installation.stamp()
    files = FilesRestore(
        root=root,
        # On the data root's filesystem, so the unpacked directories move in by rename.
        work=os.path.join(root, f".restore-{stamp}"),
        aside=f"before-restore-{stamp}",
        keep_project=not version,
    )
    progress = _Progress()
    target: list[Plan] = [installation.plan]

    def check(log: Log) -> None:
        problems = [problem.message for problem in installation.path_check(backup)]
        if not problems:
            try:
                progress.opened = open_backup(backup)
            except BackupOwnerError as exc:
                problems = [f"{exc}."]
        if problems:
            raise OperationError(
                "another user could change this backup, and restoring it runs its files as "
                f"root: {' '.join(problems)} {_owner_hint(backup, root)}"
            )
        manifest = progress.backup().manifest
        log(f"backup of {manifest.created_at} ({manifest.reason}), every checksum matches")
        log(f"made with {manifest.image or 'an unknown image'}, schema {manifest.schema_revision}")
        if version:
            settings = manifest.install_settings()
            if settings.data_root.rstrip("/") != root:
                raise OperationError(
                    f"this backup comes from the data root {settings.data_root}, this installation "
                    f"uses {root}: restore it without going back to its version"
                )
            target[0] = installation.planner(settings)
            log(f"goes back to {settings.core_image} with the settings of that time")
        elif manifest.image and manifest.image != installation.settings.core_image:
            log(
                f"note: this installation runs {installation.settings.core_image}; an older "
                "schema is migrated when FRAMEHALL starts"
            )

    def safety(log: Log) -> None:
        path, _ = create_backup(
            settings=installation.settings,
            commands=commands,
            log=log,
            reason="before-restore",
            now=installation.now,
        )
        progress.safety_backup = path

    def stop(log: Log) -> None:
        progress.stopped = True
        stop_stack(commands, compose_dir, log)

    def unpack(log: Log) -> None:
        files.run(progress.backup(), log)
        if not version:
            # The installed version keeps profile pictures in profiles/: the
            # bundle's script moves those of an older backup there from
            # metadata/avatars (Security AV-3) and adds missing directories.
            installation.step(StepKind.PREPARE_DATA_ROOT, log, target[0])

    def database(log: Log) -> None:
        progress.database_touched = True
        restore_database(commands, compose_dir, progress.backup(), files.work, log)

    def pull(log: Log) -> None:
        installation.step(StepKind.PULL_IMAGES, log, target[0])

    def start(log: Log) -> None:
        installation.step(StepKind.START, log, target[0])

    def ready(log: Log) -> None:
        installation.step(StepKind.CHECK_READY, log, target[0])
        if version:
            installation.save(target[0], f"rolled back with {os.path.basename(backup)}")
            progress.saved = True
            log(f"the installer now records {target[0].settings.core_image}")
        if progress.safety_backup is not None:
            files.discard(log)
        else:
            for aside in files.asides():
                log(f"the previous version stays in {aside}: delete it once all is well")
        files.clean()

    def recover(log: Log) -> str:
        done: list[str] = []
        if progress.saved:
            return "The restore worked; only cleaning up failed."
        if files.swapped or progress.database_touched:
            stop_stack(commands, compose_dir, log)
        if files.undo(f"failed-restore-{stamp}"):
            done.append("config/, metadata/ and profiles/ are back as they were")
        if progress.database_touched:
            if progress.safety_backup is None:
                files.clean()
                return " ".join(f"{line}." for line in done) + (
                    " The database may be incomplete: restore a backup again before using "
                    "FRAMEHALL."
                )
            with open_backup(progress.safety_backup) as safety_files:
                restore_database(commands, compose_dir, safety_files, files.work, log)
            done.append(f"the database is back from the safety backup {progress.safety_backup}")
        if progress.stopped:
            installation.step(StepKind.START, log)
            done.append("FRAMEHALL runs again with its previous data")
        files.clean()
        return (". ".join(done) + ".") if done else "Nothing was changed."

    tasks = [Task(title="Check the backup", action=check)]
    if safety_backup:
        tasks.append(Task(title="Back up the current installation first", action=safety))
    tasks += [
        Task(title="Stop FRAMEHALL", action=stop),
        Task(
            title="Restore config/, metadata/ and profiles/"
            + (" with the Compose project" if version else ""),
            action=unpack,
        ),
        Task(title="Restore the database", action=database),
    ]
    if version:
        tasks.append(Task(title="Download missing images", action=pull))
    tasks += [
        Task(title="Start FRAMEHALL", action=start),
        Task(title="Check that FRAMEHALL is ready", action=ready),
    ]
    name = os.path.basename(backup.rstrip("/"))
    return Operation(
        name="rollback" if version else "restore",
        title=f"Go back to the version of {name}" if version else f"Restore {name}",
        tasks=tuple(tasks),
        success=(
            "FRAMEHALL runs the version of the backup again, with its data."
            if version
            else "The backup is restored and FRAMEHALL is ready."
        ),
        recover=recover,
        cleanup=progress.close,
    )


def _owner_hint(backup: str, root: str) -> str:
    # Only a copy: chown keeps the files, and a process of their former owner
    # that holds one open for writing could still change it after the check.
    return (
        "Restore it only if you trust its content: copy it as root into the backups "
        f"directory (sudo cp -r {backup} {backups_directory(root)}/), which makes new files "
        "only root can change, and restore the copy."
    )


def backup_operation(installation: Installation, *, reason: str = "manual") -> Operation:
    def backup(log: Log) -> None:
        create_backup(
            settings=installation.settings,
            commands=installation.commands,
            log=log,
            reason=reason,
            now=installation.now,
        )

    return Operation(
        name="backup",
        title="Back up FRAMEHALL",
        tasks=(Task(title=f"Back up {BACKED_UP}", action=backup),),
        success="The backup is complete.",
    )


__all__ = [
    "BackupError",
    "FilesRestore",
    "backup_operation",
    "restore_database",
    "restore_operation",
    "stop_stack",
]
