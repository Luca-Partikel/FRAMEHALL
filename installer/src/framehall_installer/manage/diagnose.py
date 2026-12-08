"""Diagnostics: what state the installation is in, read-only.

Works for any recorded installation, finished or not, so it helps exactly
when something went wrong. Every finding is either fine or a problem with a
hint; ``--output`` writes the report with recent container and installer
logs to a root-only file to attach to a bug report. Neither contains a
secret: the installer never logs one, and Core's logs leave them out.
"""

from __future__ import annotations

import fnmatch
import os
import stat
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from framehall_installer import __version__
from framehall_installer.detect.docker import DockerState
from framehall_installer.detect.installation import PROFILES_MOVE
from framehall_installer.detect.report import SystemReport
from framehall_installer.manage.backup import RESERVE_BYTES, list_backups, size_text
from framehall_installer.manage.maintenance import LEFTOVER_PATTERNS
from framehall_installer.plan.certificate import file_fingerprint, short_fingerprint
from framehall_installer.plan.checks import engine_hint
from framehall_installer.plan.commands import CommandFailedError, Commands
from framehall_installer.plan.executor import compose_argv
from framehall_installer.plan.ownership import OwnershipProblem
from framehall_installer.plan.plan import CA_ROOT_CERTIFICATE
from framehall_installer.plan.project import compose_directory
from framehall_installer.plan.ready import NotReadyError, ReadyTarget, ready_target
from framehall_installer.plan.state import InstallState, InstallStatus

ReadyCheck = Callable[[ReadyTarget], object]
Ownership = Callable[[str], Sequence[OwnershipProblem]]
LOG_LINES = 300


@dataclass(frozen=True, slots=True)
class Finding:
    text: str
    problem: bool = False
    hint: str = ""


@dataclass(frozen=True, slots=True)
class Section:
    title: str
    findings: tuple[Finding, ...]


def _installation(state: InstallState | None) -> Section:
    if state is None:
        return Section(
            "Installation",
            (Finding("no installation recorded", True, "Install with: framehall-installer"),),
        )
    settings = state.settings
    status = Finding(
        f"status {state.status.value} (installer {state.installer_version}, {state.updated_at})",
        state.status is not InstallStatus.COMPLETE,
        "Continue with: framehall-installer install --resume"
        if state.status is not InstallStatus.COMPLETE
        else "",
    )
    findings = [status]
    if state.message:
        findings.append(Finding(f"last message: {state.message}"))
    findings += [
        Finding(f"data root {settings.data_root}"),
        Finding(f"media {settings.media_root or settings.data_root.rstrip('/') + '/media'}"),
        Finding(f"Core image {settings.core_image}"),
        Finding(
            f"access {settings.access.value}"
            + (f": {', '.join(settings.site_addresses)}" if settings.site_addresses else "")
        ),
    ]
    return Section("Installation", tuple(findings))


def _system(report: SystemReport, ownership: Sequence[OwnershipProblem]) -> Section:
    findings = [Finding(f"installer {__version__}")]
    system = report.operating_system
    if system is not None:
        findings.append(Finding(f"{system.pretty_name or system.id} ({system.architecture})"))
    docker = report.docker
    if docker is None or docker.state is not DockerState.RUNNING:
        state = docker.state.value if docker else "unknown"
        findings.append(
            Finding(
                f"Docker: {state}",
                True,
                "Start it: systemctl start docker (or run 'repair' to install it again)",
            )
        )
    else:
        compose = docker.compose.version
        findings.append(Finding(f"Docker {docker.server_version}, Compose {compose}"))
        # update and repair refuse such an Engine (Security II-1).
        findings.extend(
            Finding(problem, True, engine_hint(docker.source))
            for problem in docker.problems
            if problem.startswith("Docker Engine ")
        )
    space = report.data_root_space
    if space is not None:
        free = space.usage.free_bytes
        findings.append(
            Finding(
                f"free on the data root's disk: {size_text(free)} of "
                f"{size_text(space.usage.total_bytes)}",
                free < RESERVE_BYTES,
                "PostgreSQL stops when the disk is full: delete old backups or free space"
                if free < RESERVE_BYTES
                else "",
            )
        )
    for problem in ownership:
        findings.append(Finding(problem.message, True, problem.hint))
    return Section("System", tuple(findings))


# Directories deploy/scripts/init-data-root.sh creates (media/ unless elsewhere).
# In the media directory it creates the import root for finished downloads,
# owned by the Core user (the downloader runs as it).
IMPORT_ROOT = "Downloads"
CORE_UID = 10001
DATA_DIRECTORIES = (
    "config", "database", "metadata", "profiles", "cache", "transcode", "downloads", "sources",
    "logs",
)  # fmt: skip


def _data_root(state: InstallState) -> Section:
    root = state.settings.data_root.rstrip("/")
    names = list(DATA_DIRECTORIES)
    if state.settings.media_root is None:
        names.append("media")
    missing = [name for name in names if not os.path.isdir(os.path.join(root, name))]
    if missing:
        return Section(
            "Data root",
            (
                Finding(
                    f"missing in {root}: {', '.join(missing)}",
                    True,
                    "Run: framehall-installer repair",
                ),
            ),
        )
    media = state.settings.media_root
    if media is not None and not os.path.isdir(media):
        return Section(
            "Data root",
            (Finding(f"the media directory {media} is missing", True, "Mount or create it"),),
        )
    downloads = os.path.join(root, "downloads")
    return Section(
        "Data root",
        (
            Finding(f"{root} has every directory FRAMEHALL uses"),
            *_profiles_move(root),
            *_shared_writes(downloads, "the downloads folder"),
            _import_root(os.path.join(state.settings.effective_media_root, IMPORT_ROOT)),
        ),
    )


def _profiles_move(root: str) -> tuple[Finding, ...]:
    """Profile pictures that an interrupted move left in the root-only folder."""
    path = os.path.join(root, PROFILES_MOVE)
    if not os.path.lexists(path):
        return ()
    return (
        Finding(
            f"{path} holds profile pictures from an interrupted move to profiles/",
            True,
            "Run: framehall-installer repair, which finishes the move. If it says "
            f"{root}/profiles/avatars exists, move the folders in {path} into it by hand",
        ),
    )


def _shared_writes(path: str, what: str) -> tuple[Finding, ...]:
    """The downloader refuses a folder that group or others may write to
    without the sticky bit (Security DJ-7): they could change a download
    before it is imported."""
    try:
        mode = stat.S_IMODE(os.lstat(path).st_mode)
    except OSError:
        return ()
    if mode & (stat.S_IWGRP | stat.S_IWOTH) and not mode & stat.S_ISVTX:
        return (
            Finding(
                f"{what} {path} has mode {mode:o}: group or others may write to it, so the "
                "downloader refuses it",
                True,
                f"chmod 0750 {path}",
            ),
        )
    return ()


def _import_root(path: str) -> Finding:
    """The one media folder the downloader writes: a directory of the Core user.

    Docker follows a link in a bind source at every start, so a linked import
    root would give the downloader whatever it points to (Security IR-9).
    """
    try:
        status = os.lstat(path)
    except FileNotFoundError:
        return Finding(
            f"the import root {path} is missing", True, "Run: framehall-installer repair"
        )
    except OSError as exc:
        return Finding(f"cannot check the import root {path}: {exc.strerror or exc}", True)
    if stat.S_ISLNK(status.st_mode):
        return Finding(
            f"the import root {path} is a symbolic link; the downloader would get the folder "
            "it points to",
            True,
            f"Stop FRAMEHALL, remove the link {path}, then run: framehall-installer repair",
        )
    if not stat.S_ISDIR(status.st_mode):
        return Finding(f"the import root {path} is not a directory", True, f"Rename {path}")
    owner = status.st_uid
    if owner != CORE_UID:
        return Finding(
            f"the import root {path} belongs to uid {owner}, so downloads cannot be imported",
            True,
            f"chown {CORE_UID}:{CORE_UID} {path} && chmod 0750 {path}",
        )
    shared = _shared_writes(path, "the import root")
    if shared:
        return shared[0]
    return Finding(f"import root {path} (written by the downloader)")


def _services(commands: Commands, compose_dir: str) -> Section:
    if not os.path.isdir(compose_dir):
        return Section(
            "Services",
            (
                Finding(
                    f"no Compose project in {compose_dir}", True, "Run: framehall-installer repair"
                ),
            ),
        )
    try:
        output = commands.output(
            compose_argv("ps", "--all", "--format", "{{.Service}}\t{{.State}}\t{{.Status}}"),
            cwd=compose_dir,
        )
    except CommandFailedError as exc:
        return Section("Services", (Finding(f"cannot ask Docker Compose: {exc}", True),))
    findings = []
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        service, state, status = parts
        one_shot = service == "migrate" and "Exited (0)" in status
        healthy = state == "running" and "unhealthy" not in status
        findings.append(
            Finding(
                f"{service}: {status}",
                not (healthy or one_shot),
                f"See: cd {compose_dir} && docker compose logs {service}"
                if not (healthy or one_shot)
                else "",
            )
        )
    if not findings:
        findings.append(
            Finding("no containers", True, "Start FRAMEHALL: framehall-installer repair")
        )
    return Section("Services", tuple(findings))


def _readiness(state: InstallState, check: ReadyCheck) -> Section:
    settings = state.settings
    target = ready_target(settings, f"{settings.data_root.rstrip('/')}/{CA_ROOT_CERTIFICATE}")
    try:
        check(target)
    except NotReadyError as exc:
        ready = Finding(f"{target.url}: {exc}", True, "Check the services above and their logs")
    else:
        ready = Finding(f"{target.url}: ready")
    return Section("Readiness", (ready, *_root_certificate(target.ca_file)))


def _root_certificate(path: str | None) -> tuple[Finding, ...]:
    """The internal CA's root and its fingerprint, which apps show for comparison."""
    if path is None:
        return ()
    fingerprint = file_fingerprint(path)
    if fingerprint is None:
        return (
            Finding(
                f"root certificate {path} cannot be read",
                True,
                "Caddy creates it when it starts: check the caddy service and its log",
            ),
        )
    short = short_fingerprint(fingerprint)
    return (
        Finding(f"root certificate {path}, SHA-256 fingerprint {fingerprint} (short form {short})"),
    )


def _backups(data_root: str) -> Section:
    entries = list_backups(data_root)
    if not entries:
        return Section(
            "Backups",
            (Finding("no backups yet", False, "Make one: framehall-installer backup"),),
        )
    findings = []
    readable = [entry for entry in entries if entry.manifest is not None]
    total = sum(entry.manifest.size for entry in readable if entry.manifest is not None)
    findings.append(Finding(f"{len(entries)} in {data_root}/backups, {size_text(total)}"))
    latest = readable[-1] if readable else None
    if latest is not None and latest.manifest is not None:
        findings.append(
            Finding(f"latest: {os.path.basename(latest.path)} ({latest.manifest.image})")
        )
    for entry in entries:
        if entry.manifest is None:
            findings.append(Finding(f"{os.path.basename(entry.path)}: {entry.problem}", True))
    leftovers = []
    try:
        names = sorted(os.listdir(data_root))
    except OSError:
        names = []
    for name in names:
        if any(fnmatch.fnmatchcase(name, pattern) for pattern in LEFTOVER_PATTERNS):
            leftovers.append(name)
    if leftovers:
        findings.append(
            Finding(
                f"left from earlier restores or updates: {', '.join(leftovers)}",
                False,
                f"Delete them in {data_root} once FRAMEHALL works as expected",
            )
        )
    return Section("Backups", tuple(findings))


def diagnose(
    state: InstallState | None,
    report: SystemReport,
    *,
    commands: Commands,
    check: ReadyCheck,
    ownership: Ownership,
) -> list[Section]:
    sections = [_installation(state)]
    data_root = state.settings.data_root.rstrip("/") if state else None
    sections.append(_system(report, ownership(data_root) if data_root else ()))
    if state is not None and data_root is not None:
        sections.append(_data_root(state))
        sections.append(_services(commands, compose_directory(data_root)))
        sections.append(_readiness(state, check))
        sections.append(_backups(data_root))
    return sections


def has_problems(sections: Sequence[Section]) -> bool:
    return any(finding.problem for section in sections for finding in section.findings)


def render(sections: Sequence[Section]) -> list[str]:
    lines = []
    for section in sections:
        lines.append(f"{section.title}:")
        for finding in section.findings:
            mark = "PROBLEM" if finding.problem else "ok"
            lines.append(f"  [{mark:>7}] {finding.text}")
            if finding.hint:
                lines.append(f"            {finding.hint}")
        lines.append("")
    problems = sum(finding.problem for section in sections for finding in section.findings)
    lines.append(f"{problems} problem(s) found." if problems else "No problems found.")
    return lines


def write_report(
    path: str,
    lines: Sequence[str],
    *,
    commands: Commands,
    compose_dir: str | None,
    log_path: str,
) -> None:
    """The report with recent container and installer logs, in a new root-only file."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
        if compose_dir is not None and os.path.isdir(compose_dir):
            handle.write(f"\n--- docker compose logs (last {LOG_LINES} lines each) ---\n")
            try:
                handle.write(
                    commands.output(
                        compose_argv("logs", "--no-color", "--tail", str(LOG_LINES)),
                        cwd=compose_dir,
                        timeout=120,
                    )
                )
            except CommandFailedError as exc:
                handle.write(f"(not available: {exc})\n")
        handle.write(f"\n--- {log_path} (last {LOG_LINES} lines) ---\n")
        try:
            with open(log_path, encoding="utf-8", errors="replace") as log:
                handle.write("".join(log.readlines()[-LOG_LINES:]))
        except OSError as exc:
            handle.write(f"(not available: {exc.strerror or exc})\n")


__all__ = ["Finding", "Section", "diagnose", "has_problems", "render", "write_report"]
