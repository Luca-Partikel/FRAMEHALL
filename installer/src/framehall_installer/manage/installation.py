"""What the maintenance operations know about the installation they act on."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol

from framehall_installer import __version__
from framehall_installer.detect.report import SystemReport
from framehall_installer.plan.commands import Commands
from framehall_installer.plan.ownership import OwnershipProblem, path_problems
from framehall_installer.plan.plan import Plan, StepKind
from framehall_installer.plan.project import compose_directory
from framehall_installer.plan.settings import InstallSettings
from framehall_installer.plan.state import STATE_PATH, InstallState, InstallStatus, save_state

Log = Callable[[str], None]
PathCheck = Callable[[str], list[OwnershipProblem]]


class StepRunner(Protocol):
    """Runs one installation step (plan/executor.py's DeployRunner)."""

    def run_step(
        self, kind: StepKind, plan: Plan, log: Log, *, directory: str | None = None
    ) -> None: ...


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _root_only(path: str) -> list[OwnershipProblem]:
    return path_problems(path, owners=frozenset({0}))


@dataclass(frozen=True, slots=True, kw_only=True)
class Installation:
    """An installation with its saved settings, and the executor's steps for it."""

    plan: Plan
    deploy: StepRunner
    commands: Commands
    # The plan for other settings on this system (a rollback's or an update's).
    planner: Callable[[InstallSettings], Plan]
    # The deployment bundle the installer runs with (the version to update to).
    bundle: str
    now: Callable[[], datetime] = field(default=_utc_now)
    # Problems that would let another user change ``path`` (a backup to restore).
    path_check: PathCheck = field(default=_root_only)
    # What the installer found on this system (Docker's version among it).
    report: SystemReport | None = None
    state_path: str = STATE_PATH

    @property
    def settings(self) -> InstallSettings:
        return self.plan.settings

    @property
    def data_root(self) -> str:
        return self.settings.data_root.rstrip("/")

    @property
    def compose_dir(self) -> str:
        return compose_directory(self.data_root)

    def stamp(self) -> str:
        """The current time for names: 20261208T031500Z."""
        return self.now().astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")

    def step(
        self, kind: StepKind, log: Log, plan: Plan | None = None, *, directory: str | None = None
    ) -> None:
        """One installation step (write the project, pull, start, check readiness)."""
        self.deploy.run_step(kind, plan or self.plan, log, directory=directory)

    def save(self, plan: Plan, message: str) -> None:
        """Record ``plan``'s settings as the finished installation's."""
        save_state(
            InstallState(
                status=InstallStatus.COMPLETE,
                settings=plan.settings,
                completed_steps=tuple(step.kind.value for step in plan.steps),
                installer_version=__version__,
                updated_at=self.now().astimezone(UTC).isoformat(timespec="seconds"),
                message=message,
            ),
            self.state_path,
        )
