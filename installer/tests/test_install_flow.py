"""Installing for real: the unattended mode, the command line and the interactive flow.

The runners here are fakes that emit what the executor emits, so nothing on
the test machine changes. test_executor.py tests the executor itself.
"""

from __future__ import annotations

import io
import os
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import ClassVar

import pytest
from textual.pilot import Pilot
from textual.widgets import RichLog

import framehall_installer.cli as cli
from framehall_installer.detect.host import ReplayHost
from framehall_installer.detect.installation import ContainerSummary, ExistingInstallation
from framehall_installer.detect.ports import Listener, PortConflict, PortsInfo
from framehall_installer.detect.storage import space_for_path
from framehall_installer.plan.checks import Severity, check_settings, check_system
from framehall_installer.plan.ownership import OwnershipProblem
from framehall_installer.plan.plan import Plan
from framehall_installer.plan.runner import EventKind, Outcome, PreviewRunner, RunEvent
from framehall_installer.plan.settings import (
    InstallMode,
    InstallSettings,
    MetadataLocale,
    default_settings,
)
from framehall_installer.plan.state import InstallState, InstallStatus
from framehall_installer.tui.screens import ConfirmScreen, ProgressScreen, ReviewScreen
from framehall_installer.unattended import EXIT_BLOCKED, EXIT_FAILED, EXIT_OK, run_unattended
from tests.helpers import system_recording
from tests.tui_support import assert_snapshot, fixture_report, make_app, run_app, stable_text

TOKEN = "0123456789abcdef-setup"  # noqa: S105 - a fixed test value
# Made up, in the form of a TMDB API read access token.
TMDB_TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJhdWQiOiJmcmFtZWhhbGwtdGVzdCJ9.c2lnbmF0dXJlLWZvci10ZXN0cw"  # noqa: S105 - made up


class OutcomeRunner:
    """Pretends to install: every step finishes, then the outcome."""

    preview = False
    plans: ClassVar[list[Plan]] = []

    def __init__(self, **_: object) -> None:
        pass

    def run(
        self, plan: Plan, emit: Callable[[RunEvent], None], should_abort: Callable[[], bool]
    ) -> None:
        OutcomeRunner.plans.append(plan)
        for index, step in enumerate(plan.steps):
            emit(RunEvent(kind=EventKind.STEP_STARTED, step=index, message=step.title))
            emit(RunEvent(kind=EventKind.LOG, step=index, message="done"))
            emit(RunEvent(kind=EventKind.STEP_FINISHED, step=index, message=step.title))
        emit(
            RunEvent(
                kind=EventKind.FINISHED,
                message="FRAMEHALL is installed and ready.",
                outcome=Outcome(
                    access_urls=plan.access_urls,
                    certificate_path=plan.certificate_path,
                    setup_token=TOKEN,
                    setup_token_file=f"{plan.settings.data_root}/config/core/setup-token",
                    notes=(
                        "Devices trust FRAMEHALL's HTTPS once they trust the root certificate.",
                    ),
                ),
            )
        )


class FailRunner:
    preview = False

    def run(
        self, plan: Plan, emit: Callable[[RunEvent], None], should_abort: Callable[[], bool]
    ) -> None:
        emit(RunEvent(kind=EventKind.STEP_STARTED, step=0, message=plan.steps[0].title))
        emit(RunEvent(kind=EventKind.FAILED, step=0, message="Prepare: exit status 1"))


def _saved_state(**changes: object) -> InstallState:
    report, _ = fixture_report()
    settings = replace(default_settings(report, InstallMode.STANDARD), data_root="/srv/framehall")
    values: dict[str, object] = {
        "status": InstallStatus.FAILED,
        "settings": settings,
        "completed_steps": ("prepare_data_root", "write_project"),
        "installer_version": "0.1.0.dev0",
        "updated_at": "2026-12-08T03:00:00+00:00",
        "message": "Start FRAMEHALL: exit status 1",
        **changes,
    }
    return InstallState(**values)  # type: ignore[arg-type]


def _no_problems(_path: str) -> tuple[OwnershipProblem, ...]:
    return ()


@pytest.fixture(autouse=True)
def _ownership_of_this_machine_is_not_tested_here(monkeypatch: pytest.MonkeyPatch) -> None:
    """Who owns this checkout and /srv depends on the test machine; the checks
    themselves are tested in test_ownership.py, their use below with stubs."""
    monkeypatch.setattr(cli, "bundle_problems", _no_problems)
    monkeypatch.setattr(cli, "data_root_problems", _no_problems)


# --- unattended ----------------------------------------------------------------------------


def _unattended(
    runner: object,
    settings: InstallSettings | None = None,
    *,
    ownership: Callable[[str], tuple[OwnershipProblem, ...]] | None = None,
    show_setup_token: bool = False,
) -> tuple[int, str]:
    report, host = fixture_report()
    out = io.StringIO()
    code = run_unattended(
        report=report,
        settings=settings or default_settings(report, InstallMode.STANDARD),
        measure=lambda path: space_for_path(host, path, report.mounts),
        runner=runner,  # type: ignore[arg-type]
        ownership=ownership,
        show_setup_token=show_setup_token,
        out=out,
    )
    return code, out.getvalue()


def test_unattended_preview_prints_findings_plan_and_progress() -> None:
    code, text = _unattended(PreviewRunner())
    assert code == EXIT_OK
    assert "Findings:" in text
    assert "Plan:\n  1. Prepare /srv/framehall" in text
    assert "==> 1. Prepare /srv/framehall" in text
    assert "    would: Nothing that already exists is changed" in text
    assert text.rstrip().endswith("Nothing was changed.")


def test_unattended_install_names_the_setup_token_file_but_not_the_token() -> None:
    # Unattended output often lands in logs (security review I6-4).
    code, text = _unattended(OutcomeRunner())
    assert code == EXIT_OK
    assert "Open FRAMEHALL at:\n  https://" in text
    assert "Setup token: in /srv/framehall/config/core/setup-token (root only)" in text
    assert "sudo cat /srv/framehall/config/core/setup-token" in text
    assert TOKEN not in text
    assert "Note: Devices trust" in text


def test_unattended_install_prints_the_token_when_asked() -> None:
    code, text = _unattended(OutcomeRunner(), show_setup_token=True)
    assert code == EXIT_OK
    assert f"Setup token: {TOKEN}" in text


def test_a_data_root_another_user_controls_blocks_the_installation() -> None:
    def ownership(path: str) -> tuple[OwnershipProblem, ...]:
        return (OwnershipProblem(path, "belongs to uid 65534"),)

    OutcomeRunner.plans.clear()
    code, text = _unattended(OutcomeRunner(), ownership=ownership)
    assert code == EXIT_BLOCKED
    assert (
        "✗ Not safe for the installer, which runs as root: /srv/framehall belongs to uid 65534."
        in text
    )
    assert "chown root:root /srv/framehall && chmod go-w /srv/framehall" in text
    assert OutcomeRunner.plans == []


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"server_name": "home\nFRAMEHALL_IMAGE=evil"}, "contains a control character"),
        ({"data_root": "/srv/it's"}, "contains a single quote"),
        ({"media_root": "/mnt/a:b"}, "contains a colon"),
    ],
)
def test_values_the_compose_settings_cannot_carry_block_the_installation(
    change: dict[str, str], message: str
) -> None:
    report, _ = fixture_report()
    settings = replace(default_settings(report, InstallMode.STANDARD), **change)  # type: ignore[arg-type]
    code, text = _unattended(OutcomeRunner(), settings)
    assert code == EXIT_BLOCKED
    assert message in text


def test_unattended_install_stops_on_error_findings() -> None:
    report, _ = fixture_report()
    settings = replace(default_settings(report, InstallMode.STANDARD), data_root="relative/path")
    code, text = _unattended(OutcomeRunner(), settings)
    assert code == EXIT_BLOCKED
    assert "✗ The data directory must be an absolute path" in text
    assert "Not installing" in text
    assert "==>" not in text


def test_unattended_install_reports_failure() -> None:
    code, text = _unattended(FailRunner())
    assert code == EXIT_FAILED
    assert text.rstrip().endswith("Prepare: exit status 1")


# --- resuming: checks ------------------------------------------------------------------------


def _with_traces(running: bool, process: str | None) -> tuple[object, InstallSettings]:
    report, _ = fixture_report()
    existing = ExistingInstallation(
        data_root="/srv/framehall",
        data_root_exists=True,
        directories=("config", "database"),
        containers=(
            ContainerSummary(
                name="framehall-caddy-1",
                image="caddy",
                state="running" if running else "exited",
            ),
        ),
        volumes=(),
    )
    listener = Listener(address="0.0.0.0", port=443, process=process, pid=None)  # noqa: S104
    ports = PortsInfo(
        listeners=(listener,),
        conflicts=(PortConflict(port=443, listeners=(listener,)),),
        source="ss",
    )
    report = replace(report, existing_installation=existing, ports=ports)
    return report, default_settings(report, InstallMode.STANDARD)


def test_an_existing_installation_blocks_a_new_one_but_not_resuming() -> None:
    report, _ = _with_traces(running=True, process="docker-proxy")
    normal = check_system(report)  # type: ignore[arg-type]
    resumed = check_system(report, resuming=True)  # type: ignore[arg-type]
    assert any(f.severity is Severity.ERROR and "already installed" in f.message for f in normal)
    assert not any(f.severity is Severity.ERROR for f in resumed if "install" in f.message)
    assert any("Continuing the interrupted installation" in f.message for f in resumed)


@pytest.mark.parametrize(
    ("running", "process", "blocked"),
    [
        (True, "docker-proxy", False),
        (True, None, False),
        (True, "nginx", True),
        (False, "docker-proxy", True),
    ],
)
def test_resuming_accepts_ports_held_by_its_own_running_containers(
    running: bool, process: str | None, blocked: bool
) -> None:
    report, settings = _with_traces(running=running, process=process)
    findings = check_settings(settings, report, lambda path: None, resuming=True)  # type: ignore[arg-type]
    port_errors = [f for f in findings if f.severity is Severity.ERROR and "Port 443" in f.message]
    assert bool(port_errors) is blocked
    normal = check_settings(settings, report, lambda path: None)  # type: ignore[arg-type]
    assert any(f.severity is Severity.ERROR and "Port 443" in f.message for f in normal)


# --- command line ----------------------------------------------------------------------------


def _replay_host() -> ReplayHost:
    return ReplayHost(system_recording("debian-13-docker.json"))


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["install", "--data-root", "/srv/x"], "setting options need --yes"),
        (["install", "--resume", "--data-root", "/srv/x"], "--resume uses the saved settings"),
        (["install", "--resume", "--preview"], "cannot be a preview"),
    ],
)
def test_install_option_errors(
    argv: list[str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(argv) == 1
    assert message in capsys.readouterr().err


def test_installing_needs_root(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    assert cli.main(["install", "--yes"]) == 1
    assert "installing needs root" in capsys.readouterr().err


def test_resume_without_an_interrupted_installation(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(cli, "load_state", lambda: _saved_state(status=InstallStatus.COMPLETE))
    assert cli.main(["install", "--resume"]) == 1
    assert "no interrupted installation" in capsys.readouterr().err


def test_a_wrong_bundle_is_refused_before_anything_runs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(cli, "load_state", lambda: None)
    assert cli.main(["install", "--yes", "--deploy-dir", str(tmp_path)]) == 1
    assert "not a FRAMEHALL deployment bundle" in capsys.readouterr().err


def test_a_bundle_another_user_can_change_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def bundle_problems(bundle: str) -> tuple[OwnershipProblem, ...]:
        return (OwnershipProblem(f"{bundle}/scripts", "is writable by every user"),)

    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(cli, "load_state", lambda: None)
    monkeypatch.setattr(cli, "bundle_problems", bundle_problems)
    monkeypatch.setattr(cli, "LocalHost", _replay_host)
    monkeypatch.setattr(cli, "DeployRunner", OutcomeRunner)
    OutcomeRunner.plans.clear()
    assert cli.main(["install", "--yes"]) == 1
    err = capsys.readouterr().err
    assert "could be changed by another user" in err
    assert "/scripts is writable by every user." in err
    assert "pass --deploy-dir with the copy" in err
    assert "chmod" not in err  # a write handle opened before keeps working
    assert OutcomeRunner.plans == []


def test_show_setup_token_is_only_for_unattended_runs(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["install", "--show-setup-token"]) == 1
    assert "--show-setup-token is for --yes and --resume" in capsys.readouterr().err


def test_unattended_install_from_the_command_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("LC_ALL", "LC_MESSAGES"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LANG", "de_DE.UTF-8")
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(cli, "load_state", lambda: None)
    monkeypatch.setattr(cli, "LocalHost", _replay_host)
    monkeypatch.setattr(cli, "DeployRunner", OutcomeRunner)
    OutcomeRunner.plans.clear()
    code = cli.main(
        [
            "install",
            "--yes",
            "--data-root",
            "/srv/fh",
            "--site-address",
            "framehall.test",
            "--https-port",
            "8443",
            "--image",
            "example/core:1",
        ]
    )
    out = capsys.readouterr().out
    assert code == 0, out
    (plan,) = OutcomeRunner.plans
    assert plan.settings.data_root == "/srv/fh"
    assert plan.settings.site_addresses == ("framehall.test",)
    assert plan.settings.https_port == 8443
    assert plan.settings.core_image == "example/core:1"
    # From the locale.
    assert (plan.settings.metadata_language, plan.settings.metadata_country) == ("de-DE", "DE")
    assert any(line.strip() == "https://framehall.test:8443/" for line in out.splitlines()), out
    assert "Setup token: in /srv/fh/config/core/setup-token (root only)" in out
    assert TOKEN not in out


def test_metadata_options_override_the_locale(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LC_ALL", "de_DE.UTF-8")
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(cli, "load_state", lambda: None)
    monkeypatch.setattr(cli, "LocalHost", _replay_host)
    monkeypatch.setattr(cli, "DeployRunner", OutcomeRunner)
    OutcomeRunner.plans.clear()
    argv = ["install", "--yes", "--metadata-language", "de", "--metadata-country", "at"]
    assert cli.main(argv) == 0, capsys.readouterr().out
    (plan,) = OutcomeRunner.plans
    assert (plan.settings.metadata_language, plan.settings.metadata_country) == ("de", "AT")


@pytest.mark.parametrize(
    ("option", "value", "message"),
    [
        ("--metadata-language", "german", "not a language like de or de-DE"),
        ("--metadata-country", "DEU", "not a two-letter country code"),
    ],
)
def test_metadata_options_refuse_what_core_would_refuse(
    option: str, value: str, message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as raised:
        cli.main(["install", "--yes", option, value])
    assert raised.value.code == 2
    assert message in capsys.readouterr().err


def test_a_tmdb_key_file_puts_the_key_into_the_plan_and_nowhere_else(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    key_file = tmp_path / "tmdb"
    key_file.write_text(f"{TMDB_TOKEN}\n")
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(cli, "load_state", lambda: None)
    monkeypatch.setattr(cli, "LocalHost", _replay_host)
    monkeypatch.setattr(cli, "DeployRunner", OutcomeRunner)
    OutcomeRunner.plans.clear()
    code = cli.main(["install", "--yes", "--tmdb-key-file", str(key_file)])
    captured = capsys.readouterr()
    assert code == 0, captured.out
    (plan,) = OutcomeRunner.plans
    assert plan.tmdb_key == TMDB_TOKEN
    assert TMDB_TOKEN not in plan.env_file
    assert "Store the TMDB key in config/secrets/tmdb_api_key" in captured.out
    assert TMDB_TOKEN not in captured.out + captured.err
    assert TMDB_TOKEN[:12] not in captured.out + captured.err


def test_a_tmdb_key_file_is_only_for_unattended_runs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    key_file = tmp_path / "tmdb"
    key_file.write_text(TMDB_TOKEN)
    assert cli.main(["install", "--tmdb-key-file", str(key_file)]) == 1
    assert "--tmdb-key-file is for --yes and --resume" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (None, "No such file or directory"),
        ("my-tmdb-password\n", "neither a TMDB API read access token"),
        ("\n", "it is empty"),
    ],
)
def test_a_wrong_tmdb_key_file_stops_before_anything_happens(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    content: str | None,
    message: str,
) -> None:
    key_file = tmp_path / "tmdb"
    if content is not None:
        key_file.write_text(content)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(cli, "load_state", lambda: None)
    monkeypatch.setattr(cli, "DeployRunner", OutcomeRunner)
    OutcomeRunner.plans.clear()
    assert cli.main(["install", "--yes", "--tmdb-key-file", str(key_file)]) == 1
    err = capsys.readouterr().err
    assert f"--tmdb-key-file {key_file}: " in err
    assert message in err
    assert "my-tmdb-password" not in err
    assert not OutcomeRunner.plans


@pytest.mark.parametrize(
    ("option", "field", "variable"),
    [
        ("--frontend-subnet", "frontend_subnet", "FRAMEHALL_FRONTEND_SUBNET"),
        ("--gateway-subnet", "gateway_subnet", "FRAMEHALL_GATEWAY_SUBNET"),
    ],
)
def test_the_subnet_options(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    option: str,
    field: str,
    variable: str,
) -> None:
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(cli, "load_state", lambda: None)
    monkeypatch.setattr(cli, "LocalHost", _replay_host)
    monkeypatch.setattr(cli, "DeployRunner", OutcomeRunner)
    OutcomeRunner.plans.clear()
    assert cli.main(["install", "--yes", option, "10.217.39.0/255.255.255.240"]) == 0
    (plan,) = OutcomeRunner.plans
    assert getattr(plan.settings, field) == "10.217.39.0/28"
    assert f"{variable}='10.217.39.0/28'" in plan.env_file
    capsys.readouterr()
    with pytest.raises(SystemExit) as raised:
        cli.main(["install", "--yes", option, "10.217.39.0/30"])
    assert raised.value.code == 2
    assert "is not from /16 to /29" in capsys.readouterr().err


def test_overlapping_subnets_stop_before_anything_happens(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(cli, "load_state", lambda: None)
    monkeypatch.setattr(cli, "LocalHost", _replay_host)
    monkeypatch.setattr(cli, "DeployRunner", OutcomeRunner)
    OutcomeRunner.plans.clear()
    code = cli.main(["install", "--yes", "--frontend-subnet", "10.217.38.0/28"])
    assert code != 0
    assert not OutcomeRunner.plans
    out = capsys.readouterr()
    assert "overlaps the downloader's network 10.217.38.0/28" in out.out + out.err


def test_resume_from_the_command_line_uses_the_saved_settings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = _saved_state()
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(cli, "load_state", lambda: state)
    monkeypatch.setattr(cli, "LocalHost", _replay_host)
    monkeypatch.setattr(cli, "DeployRunner", OutcomeRunner)
    OutcomeRunner.plans.clear()
    assert cli.main(["install", "--resume"]) == 0
    (plan,) = OutcomeRunner.plans
    assert plan.settings == state.settings
    assert "installed and ready" in capsys.readouterr().out


def test_the_interactive_installer_gets_the_real_runner_and_the_saved_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import framehall_installer.tui.app as tui_app

    created: list[dict[str, object]] = []

    class FakeApp:
        return_code = 0

        def __init__(self, **kwargs: object) -> None:
            created.append(kwargs)

        def run(self) -> None:
            return None

    state = _saved_state()
    monkeypatch.setattr(tui_app, "InstallerApp", FakeApp)
    monkeypatch.setenv("LC_ALL", "fr_FR.UTF-8")
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(cli, "load_state", lambda: state)
    monkeypatch.setattr(cli, "LocalHost", _replay_host)
    assert cli.main(["install"]) == 0
    (kwargs,) = created
    assert kwargs["resume"] == state
    assert getattr(kwargs["runner"], "preview", True) is False
    # The data directory is checked on this machine (stubbed above).
    assert kwargs["ownership"] is _no_problems
    assert kwargs["locale"] == MetadataLocale(language="fr-FR", country="FR")


# --- interactive -------------------------------------------------------------------------------


def test_a_real_installation_asks_first_and_shows_the_setup_token() -> None:
    async def check(app: object, pilot: Pilot[None]) -> None:
        screen = pilot.app.screen
        assert isinstance(screen, ProgressScreen)
        assert screen.outcome is EventKind.FINISHED
        result = str(screen.query_one("#result").render())
        assert TOKEN in result
        assert "Open FRAMEHALL at:" in result
        # The live log shows messages only; the token stays in the result panel.
        log = screen.query_one("#log", RichLog)
        assert all(TOKEN not in line.text for line in log.lines)

    async def confirm(pilot: Pilot[None]) -> None:
        assert isinstance(pilot.app.screen, ConfirmScreen)
        assert_snapshot("confirm-install", await stable_text(pilot))
        await pilot.click("#confirm")

    app = make_app(runner=OutcomeRunner())
    assert app.sub_title == ""
    text = run_app(app, ["#standard", "#continue", "#continue", "#install", confirm], check)
    assert_snapshot("install-finished", text)


def test_cancelling_the_confirmation_installs_nothing() -> None:
    OutcomeRunner.plans.clear()

    async def check(app: object, pilot: Pilot[None]) -> None:
        assert isinstance(pilot.app.screen, ReviewScreen)

    run_app(
        make_app(runner=OutcomeRunner()),
        ["#standard", "#continue", "#continue", "#install", "#cancel"],
        check,
    )
    assert OutcomeRunner.plans == []


def test_an_interrupted_installation_can_continue_from_the_welcome_screen() -> None:
    state = _saved_state()
    app = make_app(runner=OutcomeRunner())
    app.resume_state = state
    welcome = run_app(app, [])
    assert_snapshot("welcome-resume", welcome)

    async def check(app: object, pilot: Pilot[None]) -> None:
        installer = pilot.app
        assert isinstance(installer.screen, ReviewScreen)
        assert installer.settings == state.settings  # type: ignore[attr-defined]
        assert installer.resuming  # type: ignore[attr-defined]

    app = make_app(runner=OutcomeRunner())
    app.resume_state = state
    run_app(app, ["#resume"], check)
