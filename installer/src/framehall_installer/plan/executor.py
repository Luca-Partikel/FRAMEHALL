"""The executor: carries out an installation plan on this system (WP-I6).

Every step is idempotent, so running the same plan again after an
interruption continues where it stopped (``--resume`` reads the settings
from the state file):

- install Docker: only planned when Docker is missing,
- prepare the data root: ``scripts/init-data-root.sh`` from the bundle
  creates what is missing and never changes what exists,
- write the project: files with the same content stay untouched, a changed
  file keeps its previous content as ``<file>.previous``,
- download images: only the missing ones (pinned by digest),
- start: ``docker compose up --wait`` converges on the running stack,
- check readiness: read-only.

Progress goes to the caller as events and to a root-only log file. Secrets
(database passwords, the setup token) never appear in either: the passwords
stay in their files, and the setup token reaches the caller only in the
final outcome.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from framehall_installer import __version__
from framehall_installer.detect.report import SystemReport
from framehall_installer.plan.certificate import (
    file_fingerprint,
    root_ca_url,
    short_fingerprint,
)
from framehall_installer.plan.commands import CommandFailedError, Commands, LocalCommands
from framehall_installer.plan.docker_install import (
    DockerInstallError,
    install_docker,
    repository_for,
)
from framehall_installer.plan.ownership import (
    OwnershipProblem,
    bundle_problems,
    data_root_problems,
)
from framehall_installer.plan.plan import CA_ROOT_CERTIFICATE, Plan, StepKind, env_problems
from framehall_installer.plan.project import (
    INIT_DATA_ROOT,
    BundleError,
    Change,
    check_bundle,
    compose_directory,
    search_lookups_note,
    write_project,
)
from framehall_installer.plan.ready import NotReadyError, ReadyTarget, check_ready, ready_target
from framehall_installer.plan.runlog import LOG_PATH, logging_emit, open_log
from framehall_installer.plan.runner import Emit, EventKind, Outcome, RunEvent, ShouldAbort
from framehall_installer.plan.settings import AccessMode, TlsIssuer
from framehall_installer.plan.state import (
    STATE_PATH,
    InstallState,
    InstallStatus,
    StateError,
    save_state,
)
from framehall_installer.plan.tmdb import CORE_UID, has_tmdb_key, write_tmdb_key

# Written by Core while no administrator exists (a path, not a secret).
SETUP_TOKEN_FILE = "config/core/setup-token"  # noqa: S105
START_WAIT_SECONDS = 300
READY_RETRY_SECONDS = 2.0

Log = Callable[[str], None]
# A path -> what would let someone other than root change it (plan/ownership.py).
OwnershipCheck = Callable[[str], tuple[OwnershipProblem, ...]]


def compose_argv(*arguments: str) -> list[str]:
    """``docker compose`` in the project directory (the working directory)."""
    return ["docker", "compose", "--progress", "plain", *arguments]


class StepError(Exception):
    """A step cannot finish; the message says why and what to do."""


class DeployRunner:
    """Runs a plan for real. Needs root."""

    preview = False

    def __init__(
        self,
        *,
        report: SystemReport,
        bundle: str,
        commands: Commands | None = None,
        state_path: str = STATE_PATH,
        log_path: str | None = LOG_PATH,
        ready_timeout: float = 120.0,
        check: Callable[[ReadyTarget], object] = check_ready,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        systemd: bool | None = None,
        system_root: str = "/",
        data_root_check: OwnershipCheck = data_root_problems,
        bundle_check: OwnershipCheck = bundle_problems,
        secret_owner: int = CORE_UID,
    ) -> None:
        self._report = report
        self._bundle_path = bundle
        self._commands = commands or LocalCommands()
        self._state_path = state_path
        self._log_path = log_path
        self._ready_timeout = ready_timeout
        self._check = check
        self._clock = clock
        self._sleep = sleep
        self._systemd = os.path.isdir("/run/systemd/system") if systemd is None else systemd
        # Where the APT key and source for Docker are written (tests use a
        # temporary directory; the commands always act on this system).
        self._system_root = system_root
        self._data_root_check = data_root_check
        self._bundle_check = bundle_check
        # Owner of the TMDB key file (tests run without root).
        self._secret_owner = secret_owner

    # -- running -----------------------------------------------------------

    def run(self, plan: Plan, emit: Emit, should_abort: ShouldAbort) -> None:
        try:
            log_file = open_log(self._log_path)
        except OSError as exc:
            message = f"Cannot open the log file {self._log_path}: {exc}"
            emit(RunEvent(kind=EventKind.FAILED, message=message))
            return
        try:
            self._run(plan, logging_emit(emit, log_file), should_abort)
        finally:
            if log_file is not None:
                log_file.close()

    def _run(self, plan: Plan, emit: Emit, should_abort: ShouldAbort) -> None:
        # Checked again here, also on --resume: the findings may be old.
        unsafe = self._unsafe(plan)
        if unsafe is not None:
            emit(RunEvent(kind=EventKind.FAILED, message=unsafe))
            return
        completed: list[str] = []
        try:
            self._save(plan, InstallStatus.IN_PROGRESS, completed)
        except (OSError, StateError) as exc:
            emit(RunEvent(kind=EventKind.FAILED, message=f"Cannot record progress: {exc}"))
            return
        for index, step in enumerate(plan.steps):
            if should_abort():
                message = (
                    f"Stopped before step {index + 1}. "
                    "Run 'framehall-installer install --resume' to continue."
                )
                self._save(plan, InstallStatus.FAILED, completed, message)
                emit(RunEvent(kind=EventKind.ABORTED, message=message))
                return
            emit(RunEvent(kind=EventKind.STEP_STARTED, step=index, message=step.title))

            def log(line: str, index: int = index) -> None:
                emit(RunEvent(kind=EventKind.LOG, step=index, message=line))

            try:
                self.run_step(step.kind, plan, log)
            except (StepError, CommandFailedError, BundleError, DockerInstallError, OSError) as exc:
                message = f"{step.title}: {exc}"
                self._save(plan, InstallStatus.FAILED, completed, message)
                emit(RunEvent(kind=EventKind.FAILED, step=index, message=message))
                return
            completed.append(step.kind.value)
            self._save(plan, InstallStatus.IN_PROGRESS, completed)
            emit(RunEvent(kind=EventKind.STEP_FINISHED, step=index, message=step.title))
        outcome = self._outcome(plan)
        self._save(plan, InstallStatus.COMPLETE, completed)
        emit(
            RunEvent(
                kind=EventKind.FINISHED,
                message="FRAMEHALL is installed and ready.",
                outcome=outcome,
            )
        )

    def _unsafe(self, plan: Plan) -> str | None:
        """Why this run must not start: values Compose cannot carry, or another
        user could change what it does as root."""
        values = env_problems(plan.settings)
        if values:
            return f"Not installing: {' '.join(problem.message for problem in values)}"
        problems = (
            *self._data_root_check(plan.settings.data_root),
            *self._bundle_check(self._bundle_path),
        )
        if not problems:
            return None
        details = " ".join(problem.message for problem in problems)
        return (
            "Not installing: another user could change what the installer runs as root. "
            f"{details} {problems[0].hint}"
        )

    def run_step(
        self, kind: StepKind, plan: Plan, log: Log, *, directory: str | None = None
    ) -> None:
        """One step on its own; the maintenance operations reuse them.

        ``directory``: write the Compose project to, or pull its images from,
        this directory instead of the data root's (an update prepares the new
        version next to the running one).
        """
        if kind is StepKind.INSTALL_DOCKER:
            self._install_docker(log)
        elif kind is StepKind.PREPARE_DATA_ROOT:
            self._prepare_data_root(plan, log)
        elif kind is StepKind.WRITE_PROJECT:
            self._write_project(plan, log, directory)
        elif kind is StepKind.PULL_IMAGES:
            self._pull_images(plan, log, directory)
        elif kind is StepKind.START:
            self._start(plan, log)
        elif kind is StepKind.CHECK_READY:
            self._check_ready(plan, log)
        else:  # pragma: no cover - every StepKind is handled above
            raise StepError(f"unknown step {kind}")

    # -- steps -------------------------------------------------------------

    def _install_docker(self, log: Log) -> None:
        system = self._report.operating_system
        repository = repository_for(
            system.id if system else None,
            system.version_codename if system else None,
            system.architecture if system else None,
        )
        install_docker(
            repository, self._commands, log, systemd=self._systemd, root=self._system_root
        )

    def _bundle(self) -> Path:
        return check_bundle(self._bundle_path)

    def _prepare_data_root(self, plan: Plan, log: Log) -> None:
        script = self._bundle() / INIT_DATA_ROOT
        media = plan.settings.media_root
        if media is not None and not os.path.isdir(media):
            raise StepError(f"the media directory {media} does not exist")
        # With the media directory, the script also creates its import root.
        argv = ["sh", str(script), plan.settings.data_root, *([media] if media else [])]
        self._commands.run(argv, on_line=log, timeout=120)
        if plan.tmdb_key:
            path = write_tmdb_key(plan.settings.data_root, plan.tmdb_key, owner=self._secret_owner)
            log(f"stored   {path} (the TMDB key)")

    def _write_project(self, plan: Plan, log: Log, directory: str | None = None) -> None:
        for written in write_project(plan, self._bundle(), directory):
            line = f"{written.change.value:<9} {written.path}"
            if written.change is Change.UPDATED:
                line += f" (previous version kept as {written.previous})"
            log(line)

    def _pull_images(self, plan: Plan, log: Log, directory: str | None = None) -> None:
        image = plan.settings.core_image
        if not self._image_present(image) and "/" not in image and "@" not in image:
            raise StepError(
                f"the image {image} is not on this system and has no registry to download "
                f"it from. Build it first, in the source checkout: docker build --tag {image} "
                "--file core/Dockerfile ."
            )
        self._commands.run(
            compose_argv("pull", "--policy", "missing"),
            cwd=directory or compose_directory(plan.settings.data_root),
            on_line=log,
            timeout=1800,
        )

    def _image_present(self, image: str) -> bool:
        try:
            self._commands.output(["docker", "image", "inspect", "--format", "{{.Id}}", image])
        except CommandFailedError:
            return False
        return True

    def _start(self, plan: Plan, log: Log) -> None:
        directory = compose_directory(plan.settings.data_root)
        try:
            self._commands.run(
                compose_argv(
                    "up",
                    "--detach",
                    "--wait",
                    "--wait-timeout",
                    str(START_WAIT_SECONDS),
                    "--remove-orphans",
                ),
                cwd=directory,
                on_line=log,
                timeout=START_WAIT_SECONDS + 300,
            )
        except CommandFailedError:
            self._diagnose(directory, log)
            raise

    def _diagnose(self, directory: str, log: Log) -> None:
        """Log the service states and recent logs after a failed start."""
        commands = (
            ["docker", "compose", "ps", "--all", "--format", "{{.Service}}: {{.Status}}"],
            ["docker", "compose", "logs", "--no-color", "--tail", "30"],
        )
        for argv in commands:
            try:
                output = self._commands.output(argv, cwd=directory)
            except CommandFailedError as exc:
                log(f"(could not collect diagnostics: {exc})")
                return
            for line in output.splitlines():
                if line.strip():
                    log(line)

    def _check_ready(self, plan: Plan, log: Log) -> None:
        settings = plan.settings
        root = settings.data_root.rstrip("/")
        ca_file = f"{root}/{CA_ROOT_CERTIFICATE}"
        target = ready_target(settings, ca_file)
        log(f"GET {target.url}")
        deadline = self._clock() + self._ready_timeout
        last_error = "no answer"
        while True:
            if target.ca_file is not None and not os.path.isfile(target.ca_file):
                last_error = f"Caddy has not created its certificate authority yet ({ca_file})"
            else:
                try:
                    self._check(target)
                except NotReadyError as exc:
                    last_error = str(exc)
                else:
                    log("ready: every check reports ok")
                    return
            if self._clock() >= deadline:
                break
            self._sleep(READY_RETRY_SECONDS)
        acme = settings.access is AccessMode.HTTPS and settings.tls_issuer is TlsIssuer.ACME
        if acme:
            # Core and Caddy are healthy (compose --wait); the public certificate
            # depends on DNS and port forwarding, which are outside this machine.
            log(f"warning: no valid public certificate yet: {last_error}")
            log("Core is running. Check DNS and port forwarding, then: docker compose logs caddy")
            return
        raise StepError(f"FRAMEHALL is not ready after {self._ready_timeout:.0f} s: {last_error}")

    # -- result, state and log ---------------------------------------------

    def _outcome(self, plan: Plan) -> Outcome:
        root = plan.settings.data_root.rstrip("/")
        token_file = f"{root}/{SETUP_TOKEN_FILE}"
        notes: list[str] = []
        try:
            token: str | None = Path(token_file).read_text(encoding="utf-8").strip() or None
        except FileNotFoundError:
            token = None
            notes.append(
                "Core created no setup token: an administrator already exists, or this "
                "Core version has no first-run setup yet."
            )
        except OSError as exc:
            token = None
            notes.append(f"Cannot read the setup token file: {exc.strerror or exc}")
        if plan.certificate_path is not None:
            notes.append(
                "Devices trust FRAMEHALL's HTTPS once they trust the root certificate "
                f"{plan.certificate_path}."
            )
            fingerprint = file_fingerprint(plan.certificate_path)
            if fingerprint is not None and plan.access_urls:
                notes.append(
                    f"Its SHA-256 fingerprint is {fingerprint} (short form "
                    f"{short_fingerprint(fingerprint)}). FRAMEHALL's apps download it from "
                    f"{root_ca_url(plan.access_urls[0])} and show the fingerprint or its short "
                    "form: trust it only if they match."
                )
        if plan.settings.access is AccessMode.DIRECT and plan.settings.allow_plain_http:
            notes.append("Plain HTTP is allowed: passwords cross the network unencrypted.")
        if not has_tmdb_key(root):
            notes.append(
                "Movies get details and covers only with a TMDB key (free at "
                "themoviedb.org); shows get them from TVmaze without one. To add a key "
                "later: sudo framehall-installer tmdb-key --yes"
            )
        try:
            env = Path(compose_directory(plan.settings.data_root), ".env").read_text(
                encoding="utf-8"
            )
        except OSError:
            env = plan.env_file
        search = search_lookups_note(env, plan.settings.data_root)
        if search is not None:
            notes.append(search)
        return Outcome(
            access_urls=plan.access_urls,
            certificate_path=plan.certificate_path,
            setup_token=token,
            setup_token_file=token_file,
            notes=tuple(notes),
        )

    def _save(
        self, plan: Plan, status: InstallStatus, completed: list[str], message: str = ""
    ) -> None:
        save_state(
            InstallState(
                status=status,
                settings=plan.settings,
                completed_steps=tuple(completed),
                installer_version=__version__,
                updated_at=datetime.now(UTC).isoformat(timespec="seconds"),
                message=message,
            ),
            self._state_path,
        )
