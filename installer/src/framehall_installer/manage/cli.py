"""Command line of the maintenance operations.

backup, backups, restore, update, rollback, repair, tmdb-key and uninstall
act on the installation recorded in the installer's state file, with its
saved settings, and print and log the same way as ``install --yes``.
Commands that stop FRAMEHALL or replace data show what they will do and need
``--yes``. diagnose only reads.
"""

from __future__ import annotations

import argparse
import dataclasses
import getpass
import os
import sys
from collections.abc import Callable, Sequence
from typing import TextIO

from framehall_installer.detect import LocalHost, collect_system_report
from framehall_installer.manage import diagnose
from framehall_installer.manage.backup import BackupEntry, list_backups, size_text
from framehall_installer.manage.installation import Installation
from framehall_installer.manage.maintenance import (
    removable,
    repair_operation,
    uninstall_operation,
)
from framehall_installer.manage.metadata import compose_services, tmdb_key_operation
from framehall_installer.manage.operation import Operation, run_operation
from framehall_installer.manage.restore import backup_operation, restore_operation
from framehall_installer.manage.update import project_changes, update_operation
from framehall_installer.plan.checks import engine_problem
from framehall_installer.plan.commands import CommandFailedError, LocalCommands
from framehall_installer.plan.executor import DeployRunner
from framehall_installer.plan.ownership import bundle_hint, bundle_problems, data_root_problems
from framehall_installer.plan.plan import build_plan, env_problems
from framehall_installer.plan.project import (
    BundleError,
    check_bundle,
    compose_directory,
    kept_env_names,
)
from framehall_installer.plan.ready import check_ready
from framehall_installer.plan.runlog import LOG_PATH
from framehall_installer.plan.runner import RunEvent
from framehall_installer.plan.state import InstallStatus, StateError, load_state
from framehall_installer.plan.tmdb import (
    MAX_KEY_FILE_BYTES,
    TmdbKeyError,
    check_tmdb_key,
    read_tmdb_key_file,
)
from framehall_installer.unattended import EXIT_BLOCKED, EXIT_FAILED, EXIT_OK, event_printer

DefaultBundle = Callable[[], str | None]
Printer = Callable[[str], None]


def _deploy_dir(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--deploy-dir", metavar="DIR", help="deployment bundle (default: deploy/ here)"
    )


def add_parsers(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    _deploy_dir(sub.add_parser("backup", help="back up the database, config/ and metadata/"))
    _deploy_dir(sub.add_parser("backups", help="list the backups of this installation"))

    restore = sub.add_parser(
        "restore", help="restore a backup's data (stops FRAMEHALL; makes a safety backup first)"
    )
    restore.add_argument("backup", metavar="BACKUP", help="backup name or directory")
    restore.add_argument("--yes", action="store_true", help="restore without asking")
    restore.add_argument(
        "--no-safety-backup",
        action="store_true",
        help="do not back up the current state first (no way back if the restore fails)",
    )
    _deploy_dir(restore)

    update = sub.add_parser(
        "update",
        help="update to this installer's bundle and a Core image (backs up first, rolls back "
        "on failure)",
    )
    update.add_argument(
        "--image", metavar="IMAGE", help="Core image to run (default: keep the current one)"
    )
    update.add_argument("--yes", action="store_true", help="update without asking")
    _deploy_dir(update)

    rollback = sub.add_parser(
        "rollback",
        help="go back to the version and data of a before-update backup (the latest by default)",
    )
    rollback.add_argument("backup", metavar="BACKUP", nargs="?", help="backup name or directory")
    rollback.add_argument("--yes", action="store_true", help="roll back without asking")
    rollback.add_argument(
        "--no-safety-backup", action="store_true", help="do not back up the current state first"
    )
    _deploy_dir(rollback)

    repair = sub.add_parser(
        "repair",
        help="run the installation again with the saved settings (keeps the data)",
    )
    repair.add_argument("--yes", action="store_true", help="repair without asking")
    _deploy_dir(repair)

    tmdb = sub.add_parser(
        "tmdb-key",
        help="store the TMDB key for movie details and covers (restarts Core and the "
        "metadata worker)",
    )
    tmdb.add_argument(
        "--file", metavar="FILE", help="read the key from FILE (default: ask, or standard input)"
    )
    tmdb.add_argument(
        "--remove", action="store_true", help="remove the key: only TVmaze answers (shows)"
    )
    tmdb.add_argument("--yes", action="store_true", help="store it without asking")
    _deploy_dir(tmdb)

    diagnostics = sub.add_parser("diagnose", help="check the installation (read-only)")
    diagnostics.add_argument(
        "--output",
        metavar="FILE",
        help="also write the report with recent logs to FILE (new, root only)",
    )

    uninstall = sub.add_parser(
        "uninstall", help="remove FRAMEHALL's containers; keeps the data unless told otherwise"
    )
    uninstall.add_argument(
        "--remove-data",
        action="store_true",
        help="also delete the database, config/, metadata/, cache/, transcode/ and logs/ "
        "(media/, downloads/ and backups/ stay)",
    )
    uninstall.add_argument(
        "--remove-images", action="store_true", help="also delete FRAMEHALL's container images"
    )
    uninstall.add_argument(
        "--no-backup",
        action="store_true",
        help="with --remove-data: do not back up first",
    )
    uninstall.add_argument("--yes", action="store_true", help="uninstall without asking")
    _deploy_dir(uninstall)


def _fail(message: str) -> int:
    print(f"framehall-installer: {message}", file=sys.stderr)
    return 1


def load_installation(
    args: argparse.Namespace, default_bundle: DefaultBundle, *, finished: bool = True
) -> tuple[Installation | None, str | None]:
    """The installation from the state file, or why there is none.

    ``finished``: only a complete installation (uninstall takes any).
    """
    if os.geteuid() != 0:
        return None, "this needs root: run it with sudo"
    try:
        state = load_state()
    except StateError as exc:
        return None, str(exc)
    if state is None:
        return None, "there is no installation here"
    if finished and state.status is not InstallStatus.COMPLETE:
        return None, (
            "the installation is not finished: continue it with 'install --resume' (see 'diagnose')"
        )
    bundle = args.deploy_dir or default_bundle()
    if bundle is None:
        return None, "pass --deploy-dir with the deployment bundle (the Compose files)"
    try:
        check_bundle(bundle)
    except BundleError as exc:
        return None, str(exc)
    unsafe_bundle = bundle_problems(bundle)
    unsafe = (*unsafe_bundle, *data_root_problems(state.settings.data_root))
    if unsafe:
        details = " ".join(problem.message for problem in unsafe)
        hint = bundle_hint(bundle) if unsafe_bundle else unsafe[0].hint
        return None, f"another user could change what this runs as root: {details} {hint}"
    print("Checking this system (read-only) ...", file=sys.stderr)
    report = collect_system_report(LocalHost(), data_root=state.settings.data_root)
    return (
        Installation(
            plan=build_plan(state.settings, report),
            deploy=DeployRunner(report=report, bundle=bundle),
            commands=LocalCommands(),
            planner=lambda settings: build_plan(settings, report),
            bundle=bundle,
            report=report,
        ),
        None,
    )


def engine_refusal(installation: Installation) -> str | None:
    """Why update and repair do not run on this Docker Engine, if they do not."""
    return None if installation.report is None else engine_problem(installation.report)


def print_tasks(operation: Operation, say: Printer) -> None:
    say(f"{operation.title}:")
    for index, task in enumerate(operation.tasks, start=1):
        say(f"  {index}. {task.title}")
    say("")


def run_printed(
    operation: Operation,
    *,
    run: Callable[..., bool] = run_operation,
    out: TextIO | None = None,
) -> int:
    stream = out or sys.stdout

    def say(line: str = "") -> None:
        print(line, file=stream, flush=True)

    print_tasks(operation, say)
    result: list[RunEvent] = []
    ok = run(operation, event_printer(say, result))
    return EXIT_OK if ok else EXIT_FAILED


def confirm_or_show(operation: Operation, args: argparse.Namespace, notes: Sequence[str]) -> int:
    """Run the operation with --yes; without, show what it would do."""
    if args.yes:
        return run_printed(operation)
    print_tasks(operation, print)
    for note in notes:
        print(note)
    print("Run again with --yes to go ahead.")
    return EXIT_BLOCKED


def backup_command(args: argparse.Namespace, default_bundle: DefaultBundle) -> int:
    installation, problem = load_installation(args, default_bundle)
    if installation is None:
        return _fail(problem or "no installation")
    return run_printed(backup_operation(installation))


def backup_lines(entries: Sequence[BackupEntry]) -> list[str]:
    width = max(len(os.path.basename(entry.path)) for entry in entries)
    lines = []
    for entry in entries:
        name = os.path.basename(entry.path)
        manifest = entry.manifest
        if manifest is None:
            lines.append(f"  {name:<{width}}  unreadable: {entry.problem}")
            continue
        lines.append(
            f"  {name:<{width}}  {manifest.reason:<15} {size_text(manifest.size):>10}  "
            f"{manifest.image or 'unknown image'}"
        )
    return lines


def backups_command(args: argparse.Namespace, default_bundle: DefaultBundle) -> int:
    installation, problem = load_installation(args, default_bundle)
    if installation is None:
        return _fail(problem or "no installation")
    entries = list_backups(installation.data_root)
    if not entries:
        print(f"No backups in {installation.data_root}/backups yet ('backup' makes one).")
        return EXIT_OK
    print(f"Backups in {installation.data_root}/backups (oldest first):")
    for line in backup_lines(entries):
        print(line)
    return EXIT_OK


def resolve_backup(installation: Installation, name: str) -> str:
    """A backup directory from a name in <data>/backups or a path."""
    if os.sep not in name and not os.path.isdir(name):
        return os.path.join(installation.data_root, "backups", name)
    return os.path.abspath(name)


def restore_command(args: argparse.Namespace, default_bundle: DefaultBundle) -> int:
    installation, problem = load_installation(args, default_bundle)
    if installation is None:
        return _fail(problem or "no installation")
    backup = resolve_backup(installation, args.backup)
    operation = restore_operation(installation, backup, safety_backup=not args.no_safety_backup)
    return confirm_or_show(
        operation,
        args,
        (
            "This replaces the database, config/ and metadata/ of this installation with the "
            "backup's and stops FRAMEHALL while it runs. The installed version stays.",
        ),
    )


def latest_before_update(installation: Installation) -> str | None:
    for entry in reversed(list_backups(installation.data_root)):
        if entry.manifest is not None and entry.manifest.reason == "before-update":
            return entry.path
    return None


def rollback_command(args: argparse.Namespace, default_bundle: DefaultBundle) -> int:
    installation, problem = load_installation(args, default_bundle)
    if installation is None:
        return _fail(problem or "no installation")
    if args.backup:
        backup = resolve_backup(installation, args.backup)
    else:
        found = latest_before_update(installation)
        if found is None:
            return _fail("there is no before-update backup to go back to; name one (see 'backups')")
        backup = found
    operation = restore_operation(
        installation, backup, safety_backup=not args.no_safety_backup, version=True
    )
    return confirm_or_show(
        operation,
        args,
        (
            f"This goes back to the version and data of {os.path.basename(backup)}: changes "
            "made since then are replaced (the safety backup keeps them).",
        ),
    )


def update_command(args: argparse.Namespace, default_bundle: DefaultBundle) -> int:
    installation, problem = load_installation(args, default_bundle)
    if installation is None:
        return _fail(problem or "no installation")
    refused = engine_refusal(installation)
    if refused:
        return _fail(refused)
    settings = installation.settings
    if args.image:
        settings = dataclasses.replace(settings, core_image=args.image)
        unsafe = env_problems(settings)
        if unsafe:
            return _fail(f"--image: {unsafe[0].message}")
    plan = installation.planner(settings)
    changes = project_changes(installation, plan)
    if not changes:
        print(
            f"FRAMEHALL already runs {settings.core_image} with this bundle: nothing to "
            "update. ('repair' starts it again with the same version.)"
        )
        return EXIT_OK
    notes = [
        f"Core image: {installation.settings.core_image} -> {settings.core_image}"
        if settings.core_image != installation.settings.core_image
        else f"Core image: {settings.core_image} (unchanged)",
        f"Changed in the Compose project: {', '.join(changes)}",
        "FRAMEHALL stops for the backup and the switch; if the new version does not "
        "become ready, the update rolls back to this version and its data.",
    ]
    kept = kept_env_names(plan)
    if kept:
        # Such a line wins over the bundle, image digests included (II-3).
        notes.append(f"Kept as set in .env, over the bundle's defaults: {', '.join(kept)}")
    return confirm_or_show(update_operation(installation, plan), args, notes)


def repair_command(args: argparse.Namespace, default_bundle: DefaultBundle) -> int:
    installation, problem = load_installation(args, default_bundle)
    if installation is None:
        return _fail(problem or "no installation")
    refused = engine_refusal(installation)
    if refused:
        return _fail(refused)
    plan = installation.plan
    changes = project_changes(installation, plan)
    notes = [
        "Repair keeps the data and the version; FRAMEHALL restarts the containers that changed.",
    ]
    if changes:
        notes.append(
            f"Written again from the bundle: {', '.join(changes)} (each changed file is kept "
            "as <file>.previous). A newer bundle is an update: use 'update' for that."
        )
    return confirm_or_show(repair_operation(installation), args, notes)


KEY_PROMPT = "TMDB API read access token (starts with eyJ) or API key: "


def read_key(stream: TextIO, ask: Callable[[str], str]) -> str:
    """The key typed at a terminal (not shown), else the first line of ``stream``."""
    if stream.isatty():
        return ask(KEY_PROMPT)
    return stream.readline(MAX_KEY_FILE_BYTES + 1)


def tmdb_key_command(
    args: argparse.Namespace,
    default_bundle: DefaultBundle,
    *,
    stream: TextIO | None = None,
    ask: Callable[[str], str] | None = None,
) -> int:
    if args.remove and args.file:
        return _fail("--remove takes no --file")
    installation, problem = load_installation(args, default_bundle)
    if installation is None:
        return _fail(problem or "no installation")
    try:
        services = compose_services(installation)
    except CommandFailedError as exc:
        return _fail(f"cannot read the Compose project in {installation.compose_dir}: {exc}")
    if "metadata" not in services:
        return _fail(
            "this installation has no metadata worker yet: run 'update' with this installer "
            "first, then this again"
        )
    if not args.yes:
        # What it would do; the key is asked for only with --yes.
        print_tasks(tmdb_key_operation(installation, None if args.remove else "-"), print)
        print("Core and the metadata worker restart: Core does not answer for a few seconds.")
        print("Run again with --yes to go ahead.")
        return EXIT_BLOCKED
    key = None
    if not args.remove:
        try:
            if args.file:
                key = read_tmdb_key_file(args.file)
            else:
                key = check_tmdb_key(read_key(stream or sys.stdin, ask or getpass.getpass))
        except (OSError, TmdbKeyError) as exc:
            reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else exc
            return _fail(f"the TMDB key{f' in {args.file}' if args.file else ''}: {reason}")
    return run_printed(tmdb_key_operation(installation, key))


def diagnose_command(args: argparse.Namespace, default_bundle: DefaultBundle) -> int:
    if os.geteuid() != 0:
        return _fail("this needs root: run it with sudo")
    try:
        state = load_state()
    except StateError as exc:
        return _fail(str(exc))
    data_root = state.settings.data_root if state else "/srv/framehall"
    print("Checking this system (read-only) ...", file=sys.stderr)
    report = collect_system_report(LocalHost(), data_root=data_root)
    commands = LocalCommands()
    sections = diagnose.diagnose(
        state, report, commands=commands, check=check_ready, ownership=data_root_problems
    )
    lines = diagnose.render(sections)
    for line in lines:
        print(line)
    if args.output:
        try:
            diagnose.write_report(
                args.output,
                lines,
                commands=commands,
                compose_dir=compose_directory(data_root) if state else None,
                log_path=LOG_PATH,
            )
        except OSError as exc:
            return _fail(f"cannot write {args.output}: {exc.strerror or exc}")
        print(f"Report with recent logs: {args.output} (paths and addresses, no secrets)")
    return EXIT_FAILED if diagnose.has_problems(sections) else EXIT_OK


def uninstall_command(args: argparse.Namespace, default_bundle: DefaultBundle) -> int:
    installation, problem = load_installation(args, default_bundle, finished=False)
    if installation is None:
        return _fail(problem or "no installation")
    operation = uninstall_operation(
        installation,
        remove_data=args.remove_data,
        remove_images=args.remove_images,
        backup=not args.no_backup,
    )
    if args.remove_data:
        notes = ["Deleted for good:"] + [
            f"  {path}"
            for path in removable(installation.data_root, installation.settings.media_root)
        ]
        notes.append(
            "Kept: media/, downloads/ and backups/"
            + ("" if args.no_backup else " (with a backup made first)")
        )
    else:
        notes = [f"The data in {installation.data_root} stays."]
    return confirm_or_show(operation, args, notes)


COMMANDS = {
    "backup": backup_command,
    "backups": backups_command,
    "diagnose": diagnose_command,
    "repair": repair_command,
    "restore": restore_command,
    "rollback": rollback_command,
    "tmdb-key": tmdb_key_command,
    "uninstall": uninstall_command,
    "update": update_command,
}
