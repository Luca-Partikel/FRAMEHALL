"""Helpers for the maintenance tests: a data root, fake steps and an installation."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from framehall_installer.manage.backup import psql_argv
from framehall_installer.manage.installation import Installation, Log
from framehall_installer.plan.plan import CA_ROOT_CERTIFICATE, Plan, StepKind, build_plan
from framehall_installer.plan.settings import InstallMode, InstallSettings, default_settings
from tests.fakes import FakeCommands
from tests.helpers import ROOT_CA
from tests.tui_support import fixture_report

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"
SCHEMA = "ae1695b47301"


def database_outputs(*, size: int = 1000) -> dict[tuple[str, ...], str]:
    """What psql answers in the fake PostgreSQL container."""
    return {
        tuple(psql_argv("SHOW server_version")): "17.12\n",
        tuple(psql_argv("SELECT to_regclass('public.alembic_version') IS NOT NULL")): "t\n",
        tuple(psql_argv("SELECT version_num FROM alembic_version ORDER BY 1")): f"{SCHEMA}\n",
        tuple(psql_argv("SELECT pg_database_size('framehall')")): f"{size}\n",
    }


def make_commands(**changes: object) -> FakeCommands:
    commands = FakeCommands(outputs=database_outputs())
    for name, value in changes.items():
        setattr(commands, name, value)
    return commands


# A profile picture as Core names it (profiles/avatars/<2 hex>/<32 hex>.jpg).
PICTURE = "ab0123456789abcdef0123456789abcd.jpg"


def make_data_root(root: Path) -> None:
    """The parts of a data root the maintenance operations read and write."""
    for directory in (
        "config/compose/caddy",
        "config/secrets",
        "config/core",
        "metadata/artwork",
        "profiles/avatars/ab",
        "media/movies",
        "media/Downloads",
        "downloads",
        "database",
        "cache",
        "transcode",
        "sources",
        "logs",
    ):
        (root / directory).mkdir(parents=True, exist_ok=True)
    (root / "config/compose/compose.yaml").write_text("services: {}\n")
    (root / "config/compose/.env").write_text("FRAMEHALL_IMAGE='framehall-core:old'\n")
    (root / "config/secrets/postgres_password").write_text("secret-1\n")
    os.chmod(root / "config/secrets/postgres_password", 0o600)
    (root / "config/core/config.toml").write_text("name = 'old'\n")
    (root / "metadata/artwork/poster.jpg").write_bytes(b"poster-1")
    (root / "profiles/avatars/ab" / PICTURE).write_bytes(b"picture-1")
    (root / "media/movies/film.mkv").write_bytes(b"film")
    (root / "downloads/part.bin").write_bytes(b"part")
    # Caddy's root certificate, created when Caddy first starts.
    (root / CA_ROOT_CERTIFICATE).parent.mkdir(parents=True)
    (root / CA_ROOT_CERTIFICATE).write_bytes(ROOT_CA.read_bytes())


@dataclass
class FakeSteps:
    """The installation steps, recorded; ``fail`` makes a step raise."""

    calls: list[tuple[StepKind, str, str | None]] = field(default_factory=list)
    fail: dict[StepKind, Exception] = field(default_factory=dict)
    # Fail only the first n calls of a step (then succeed).
    fail_times: dict[StepKind, int] = field(default_factory=dict)

    def run_step(
        self, kind: StepKind, plan: Plan, log: Log, *, directory: str | None = None
    ) -> None:
        self.calls.append((kind, plan.settings.core_image, directory))
        log(f"step {kind.value}")
        remaining = self.fail_times.get(kind)
        if remaining:
            self.fail_times[kind] = remaining - 1
            raise self.fail.get(kind, RuntimeError(f"{kind.value} failed"))
        if kind in self.fail and remaining is None:
            raise self.fail[kind]
        if kind is StepKind.WRITE_PROJECT:
            target = Path(directory or f"{plan.settings.data_root}/config/compose")
            target.mkdir(parents=True, exist_ok=True)
            (target / "compose.yaml").write_text("services: {new: {}}\n")
            (target / ".env").write_text(f"FRAMEHALL_IMAGE='{plan.settings.core_image}'\n")

    def kinds(self) -> list[StepKind]:
        return [kind for kind, _, _ in self.calls]


class Clock:
    """A clock that moves one second per reading, so every name is new."""

    def __init__(self) -> None:
        self.current = datetime(2026, 12, 8, 3, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.current += timedelta(seconds=1)
        return self.current


def make_settings(root: Path, **change: object) -> InstallSettings:
    report, _ = fixture_report()
    values: dict[str, object] = {
        "data_root": str(root),
        "site_addresses": ("framehall.test",),
        "core_image": "framehall-core:old",
        **change,
    }
    return replace(default_settings(report, InstallMode.STANDARD), **values)  # type: ignore[arg-type]


def make_installation(
    tmp_path: Path,
    *,
    commands: FakeCommands | None = None,
    steps: FakeSteps | None = None,
    settings: InstallSettings | None = None,
    path_check: Callable[[str], list[object]] | None = None,
) -> Installation:
    report, _ = fixture_report()
    root = tmp_path / "srv"
    if not root.exists():
        make_data_root(root)
    chosen = settings or make_settings(root)
    return Installation(
        plan=build_plan(chosen, report),
        deploy=steps or FakeSteps(),
        commands=commands or make_commands(),
        planner=lambda new: build_plan(new, report),
        bundle=str(DEPLOY),
        now=Clock(),
        path_check=path_check or (lambda _path: []),  # type: ignore[arg-type]
        state_path=str(tmp_path / "state" / "state.json"),
    )
