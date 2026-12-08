"""The maintenance commands on the command line, and diagnostics."""

from __future__ import annotations

import os
import stat
from dataclasses import replace
from pathlib import Path

import pytest

from framehall_installer import cli
from framehall_installer.detect.docker import DockerState
from framehall_installer.detect.host import DiskUsage
from framehall_installer.detect.versions import Version
from framehall_installer.manage import backup, diagnose
from framehall_installer.manage import cli as manage_cli
from framehall_installer.manage.backup import RESERVE_BYTES, list_backups
from framehall_installer.manage.installation import Installation
from framehall_installer.manage.operation import run_operation
from framehall_installer.manage.restore import backup_operation
from framehall_installer.plan.executor import compose_argv
from framehall_installer.plan.ownership import OwnershipProblem
from framehall_installer.plan.plan import CA_ROOT_CERTIFICATE
from framehall_installer.plan.project import check_bundle, project_content
from framehall_installer.plan.ready import NotReadyError, ReadyTarget
from framehall_installer.plan.state import InstallState, InstallStatus
from framehall_installer.unattended import EXIT_BLOCKED, EXIT_FAILED, EXIT_OK
from tests.fakes import FakeCommands
from tests.helpers import ROOT_CA_FINGERPRINT, ROOT_CA_SHORT_FINGERPRINT
from tests.manage_support import DEPLOY, make_commands, make_installation, make_settings
from tests.tui_support import fixture_report

PS = tuple(compose_argv("ps", "--all", "--format", "{{.Service}}\t{{.State}}\t{{.Status}}"))
HEALTHY = (
    "caddy\trunning\tUp 2 minutes (healthy)\n"
    "core\trunning\tUp 2 minutes (healthy)\n"
    "migrate\texited\tExited (0) 2 minutes ago\n"
    "postgres\trunning\tUp 2 minutes (healthy)\n"
)


@pytest.fixture(autouse=True)
def _own_files_are_known(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backup, "KNOWN_OWNERS", backup.KNOWN_OWNERS | {os.getuid(), os.getgid()})
    monkeypatch.setattr(backup, "free_space", lambda _path: 100 * 1024**3)
    # The import root the test data root has belongs to the user running the tests.
    monkeypatch.setattr(diagnose, "CORE_UID", os.getuid())


@pytest.fixture
def installation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Installation:
    made = make_installation(tmp_path)
    monkeypatch.setattr(manage_cli, "load_installation", lambda *_args, **_kw: (made, None))
    monkeypatch.setattr(manage_cli, "run_printed", _no_run)
    return made


ran: list[str] = []


def _no_run(operation: object, **_kw: object) -> int:
    ran.append(operation.title)  # type: ignore[attr-defined]
    return EXIT_OK


def main(*argv: str) -> int:
    ran.clear()
    return cli.main(list(argv))


def make_backups(installation: Installation, *reasons: str) -> list[str]:
    for reason in reasons:
        run_operation(
            backup_operation(installation, reason=reason), lambda event: None, log_path=None
        )
    return [entry.path for entry in list_backups(installation.data_root)]


# --- commands ----------------------------------------------------------------------------


def test_every_maintenance_command_is_in_the_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main("--help")
    out = capsys.readouterr().out
    for name in ("backup", "backups", "restore", "update", "rollback", "repair", "diagnose",
                 "uninstall"):  # fmt: skip
        assert name in out


@pytest.mark.parametrize(
    ("argv", "shown"),
    [
        (("restore", "framehall-x"), "Restore framehall-x:"),
        (("update", "--image", "framehall-core:new"), "Update FRAMEHALL to framehall-core:new:"),
        (("repair",), "Repair FRAMEHALL with its saved settings:"),
        (("uninstall",), "Uninstall FRAMEHALL:"),
        (("uninstall", "--remove-data"), "Uninstall FRAMEHALL and delete its data:"),
    ],
)
def test_commands_that_change_things_show_the_plan_without_yes(
    installation: Installation,
    capsys: pytest.CaptureFixture[str],
    argv: tuple[str, ...],
    shown: str,
) -> None:
    assert main(*argv) == EXIT_BLOCKED
    out = capsys.readouterr().out
    assert shown in out
    assert out.rstrip().endswith("Run again with --yes to go ahead.")
    assert ran == []
    assert main(*argv, "--yes") == EXIT_OK
    assert ran == [shown.rstrip(":")]


def test_uninstall_lists_what_it_deletes(
    installation: Installation, capsys: pytest.CaptureFixture[str]
) -> None:
    main("uninstall", "--remove-data")
    out = capsys.readouterr().out
    root = installation.data_root
    assert f"  {root}/database\n" in out
    assert f"{root}/media" not in out
    assert "Kept: media/, downloads/ and backups/ (with a backup made first)" in out


def test_update_says_when_there_is_nothing_to_update(
    installation: Installation, capsys: pytest.CaptureFixture[str]
) -> None:
    for name, content in project_content(installation.plan, check_bundle(str(DEPLOY))).items():
        path = Path(installation.compose_dir, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    assert main("update") == EXIT_OK
    assert "nothing to update" in capsys.readouterr().out
    assert main("update", "--image", "framehall-core:new") == EXIT_BLOCKED
    out = capsys.readouterr().out
    assert "Core image: framehall-core:old -> framehall-core:new" in out
    assert "Changed in the Compose project: .env" in out


def test_update_names_the_settings_it_keeps_from_the_env_file(
    installation: Installation, capsys: pytest.CaptureFixture[str]
) -> None:
    # A kept image variable wins over the bundle's digest on every update
    # (Security II-3): the update says which variables it keeps, not values.
    env = Path(installation.compose_dir, ".env")
    env.parent.mkdir(parents=True, exist_ok=True)
    env.write_text(
        "FRAMEHALL_IMAGE=old\nFRAMEHALL_POSTGRES_IMAGE=postgres:16\n"
        "FRAMEHALL_SEARCH_LOOKUPS=false\nFRAMEHALL_POSTGRES_IMAGE=postgres:15\n",
        encoding="utf-8",
    )
    assert main("update", "--image", "framehall-core:new") == EXIT_BLOCKED
    out = capsys.readouterr().out
    assert (
        "Kept as set in .env, over the bundle's defaults: FRAMEHALL_POSTGRES_IMAGE, "
        "FRAMEHALL_SEARCH_LOOKUPS\n"
    ) in out
    assert "postgres:1" not in out
    env.write_text("FRAMEHALL_IMAGE=old\n", encoding="utf-8")
    main("update", "--image", "framehall-core:new")
    assert "Kept as set" not in capsys.readouterr().out


def test_update_refuses_an_image_the_env_file_cannot_carry(
    installation: Installation, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main("update", "--image", "bad'image") == 1
    assert "--image" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("argv", "title"),
    [
        (("update", "--image", "framehall-core:new", "--yes"), "Update FRAMEHALL to"),
        (("repair", "--yes"), "Repair FRAMEHALL"),
    ],
)
def test_update_and_repair_refuse_a_docker_engine_older_than_28(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: tuple[str, ...],
    title: str,
) -> None:
    # Docker 26 ignores the isolated gateway mode of the internal networks:
    # an update there would give the host an address on them again (II-1).
    report, _ = fixture_report()
    assert report.docker is not None
    old_docker = replace(
        report.docker,
        server_version=Version(26, 1, 5),
        source="distribution",
        problems=("Docker Engine 26.1.5 is older than 28.0.0",),
    )
    current = replace(make_installation(tmp_path), report=report)
    old = replace(current, report=replace(report, docker=old_docker))
    monkeypatch.setattr(manage_cli, "run_printed", _no_run)

    monkeypatch.setattr(manage_cli, "load_installation", lambda *_a, **_k: (old, None))
    assert main(*argv) == 1
    err = capsys.readouterr().err
    assert "Docker Engine 26.1.5 is older than 28.0.0." in err
    assert "apt remove docker.io" in err
    assert ran == []

    monkeypatch.setattr(manage_cli, "load_installation", lambda *_a, **_k: (current, None))
    assert main(*argv) == EXIT_OK
    assert len(ran) == 1
    assert ran[0].startswith(title)


def test_rollback_takes_the_latest_before_update_backup(
    installation: Installation, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main("rollback") == 1
    assert "no before-update backup" in capsys.readouterr().err
    paths = make_backups(installation, "before-update", "before-update", "manual")
    assert main("rollback") == EXIT_BLOCKED
    out = capsys.readouterr().out
    assert f"Go back to the version of {os.path.basename(paths[1])}:" in out
    assert main("rollback", os.path.basename(paths[0])) == EXIT_BLOCKED
    assert os.path.basename(paths[0]) in capsys.readouterr().out


def test_backups_are_listed_in_columns(
    installation: Installation, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main("backups") == EXIT_OK
    assert "No backups" in capsys.readouterr().out
    make_backups(installation, "manual", "before-restore")
    (Path(installation.data_root) / "backups" / "framehall-broken").mkdir()
    assert main("backups") == EXIT_OK
    lines = capsys.readouterr().out.splitlines()[1:]
    assert len(lines) == 3
    columns = {
        lines[0].rindex("manual"),
        lines[1].rindex("before-restore"),
        lines[2].index("unreadable"),
    }
    assert len(columns) == 1


def test_resolve_backup_takes_names_and_paths(installation: Installation, tmp_path: Path) -> None:
    root = installation.data_root
    assert manage_cli.resolve_backup(installation, "framehall-x") == f"{root}/backups/framehall-x"
    assert manage_cli.resolve_backup(installation, str(tmp_path / "b")) == str(tmp_path / "b")


def test_maintenance_needs_root_and_a_finished_installation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    assert main("backup") == 1
    assert "needs root" in capsys.readouterr().err
    assert main("diagnose") == 1
    assert "needs root" in capsys.readouterr().err
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    report, _ = fixture_report()
    settings = make_settings(tmp_path / "srv")
    for status, finished, message in (
        (InstallStatus.IN_PROGRESS, True, "not finished"),
        (InstallStatus.COMPLETE, True, None),
        (InstallStatus.FAILED, False, None),
    ):
        state = InstallState(
            status=status, settings=settings, completed_steps=(), installer_version="1",
            updated_at="", message="",
        )  # fmt: skip
        monkeypatch.setattr(manage_cli, "load_state", lambda state=state: state)
        monkeypatch.setattr(manage_cli, "check_bundle", lambda bundle: Path(bundle))
        monkeypatch.setattr(manage_cli, "bundle_problems", lambda bundle: ())
        monkeypatch.setattr(manage_cli, "data_root_problems", lambda root: ())
        monkeypatch.setattr(manage_cli, "collect_system_report", lambda *a, **k: report)
        args = cli.build_parser().parse_args(["backup", "--deploy-dir", str(DEPLOY)])
        found, problem = manage_cli.load_installation(args, lambda: None, finished=finished)
        if message:
            assert found is None
            assert problem is not None
            assert message in problem
        else:
            assert found is not None
            assert found.settings == settings
    monkeypatch.setattr(manage_cli, "load_state", lambda: None)
    assert manage_cli.load_installation(args, lambda: None)[1] == "there is no installation here"


def test_an_unsafe_data_root_stops_maintenance(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    state = InstallState(
        status=InstallStatus.COMPLETE, settings=make_settings(tmp_path), completed_steps=(),
        installer_version="1", updated_at="", message="",
    )  # fmt: skip
    monkeypatch.setattr(manage_cli, "load_state", lambda: state)
    monkeypatch.setattr(manage_cli, "bundle_problems", lambda bundle: ())
    monkeypatch.setattr(
        manage_cli,
        "data_root_problems",
        lambda root: (OwnershipProblem(path=root, reason="is writable by others"),),
    )
    args = cli.build_parser().parse_args(["backup", "--deploy-dir", str(DEPLOY)])
    found, problem = manage_cli.load_installation(args, lambda: None)
    assert found is None
    assert problem is not None
    assert "another user could change what this runs as root" in problem
    assert f"chown root:root {tmp_path} && chmod go-w {tmp_path}" in problem  # a directory

    # Files of the bundle: only a copy helps; chmod keeps write handles opened before.
    monkeypatch.setattr(
        manage_cli,
        "bundle_problems",
        lambda bundle: (OwnershipProblem(path=f"{bundle}/compose.yaml", reason="is writable"),),
    )
    found, problem = manage_cli.load_installation(args, lambda: None)
    assert problem is not None
    assert "If you trust its content, copy it to a directory of your own" in problem
    assert f"cp -r {DEPLOY} ~/framehall-deploy) and pass --deploy-dir with the copy" in problem
    assert "chmod" not in problem
    assert "chown" not in problem


def test_reuse_data_needs_yes(capsys: pytest.CaptureFixture[str]) -> None:
    assert main("install", "--reuse-data", "--preview") == 1
    assert "--reuse-data is for --yes" in capsys.readouterr().err


# --- diagnostics ----------------------------------------------------------------------------


def _state(root: Path, status: InstallStatus = InstallStatus.COMPLETE) -> InstallState:
    return InstallState(
        status=status, settings=make_settings(root), completed_steps=(), installer_version="1",
        updated_at="2026-12-08T03:00:00+00:00", message="",
    )  # fmt: skip


def _ready(_target: ReadyTarget) -> object:
    return {"status": "ready"}


def _diagnose(
    tmp_path: Path,
    *,
    commands: FakeCommands | None = None,
    check: object = _ready,
    state: InstallState | None = None,
    report_change: dict[str, object] | None = None,
    ownership: object = lambda root: (),
    root_ca: bool = True,
) -> list[diagnose.Section]:
    installation = make_installation(tmp_path)
    if not root_ca:
        Path(installation.data_root, CA_ROOT_CERTIFICATE).unlink()
    report, _ = fixture_report()
    if report_change:
        report = replace(report, **report_change)  # type: ignore[arg-type]
    fake = commands or make_commands(outputs={PS: HEALTHY})
    return diagnose.diagnose(
        state or _state(Path(installation.data_root)),
        report,
        commands=fake,
        check=check,  # type: ignore[arg-type]
        ownership=ownership,  # type: ignore[arg-type]
    )


def _problems(sections: list[diagnose.Section]) -> list[str]:
    return [finding.text for section in sections for finding in section.findings if finding.problem]


def test_the_import_root_must_exist_and_belong_to_the_core_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installation = make_installation(tmp_path)
    import_root = Path(installation.data_root, "media/Downloads")
    state = _state(Path(installation.data_root))
    lines = diagnose.render([diagnose._data_root(state)])
    assert f"  [     ok] import root {import_root} (written by the downloader)" in lines

    monkeypatch.setattr(diagnose, "CORE_UID", os.getuid() + 1)
    finding = diagnose._import_root(str(import_root))
    assert finding.problem
    assert "downloads cannot be imported" in finding.text
    assert (
        finding.hint
        == f"chown {os.getuid() + 1}:{os.getuid() + 1} {import_root} && chmod 0750 {import_root}"
    )

    import_root.rmdir()
    finding = diagnose._import_root(str(import_root))
    assert (finding.text, finding.problem, finding.hint) == (
        f"the import root {import_root} is missing", True, "Run: framehall-installer repair"
    )  # fmt: skip

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    import_root.symlink_to(elsewhere)
    finding = diagnose._import_root(str(import_root))
    assert finding.problem
    assert finding.text.startswith(f"the import root {import_root} is a symbolic link")
    assert finding.hint.startswith(f"Stop FRAMEHALL, remove the link {import_root}")

    import_root.unlink()
    import_root.mkdir()
    monkeypatch.setattr(diagnose, "CORE_UID", os.getuid())
    for mode, problem in ((0o777, True), (0o770, True), (0o1777, False), (0o750, False)):
        import_root.chmod(mode)
        finding = diagnose._import_root(str(import_root))
        assert finding.problem is problem, oct(mode)
        if problem:
            assert finding.text == (
                f"the import root {import_root} has mode {mode:o}: group or others may write "
                "to it, so the downloader refuses it"
            )
            assert finding.hint == f"chmod 0750 {import_root}"

    import_root.rmdir()
    import_root.write_text("")
    finding = diagnose._import_root(str(import_root))
    assert (finding.text, finding.problem) == (
        f"the import root {import_root} is not a directory",
        True,
    )


def test_a_downloads_folder_that_others_may_write_is_a_problem(tmp_path: Path) -> None:
    installation = make_installation(tmp_path)
    downloads = Path(installation.data_root, "downloads")
    downloads.chmod(0o770)
    state = _state(Path(installation.data_root))
    lines = diagnose.render([diagnose._data_root(state)])
    assert any(
        f"the downloads folder {downloads} has mode 770: group or others may write" in line
        for line in lines
    ), lines
    downloads.chmod(0o750)
    assert not _problems([diagnose._data_root(state)])


def test_a_healthy_installation_has_no_problems(tmp_path: Path) -> None:
    sections = _diagnose(tmp_path)
    assert [section.title for section in sections] == [
        "Installation", "System", "Data root", "Services", "Readiness", "Backups",
    ]  # fmt: skip
    assert _problems(sections) == []
    lines = diagnose.render(sections)
    assert lines[-1] == "No problems found."
    assert "  [     ok] core: Up 2 minutes (healthy)" in lines
    assert any(
        line.endswith(
            f"/root.crt, SHA-256 fingerprint {ROOT_CA_FINGERPRINT} "
            f"(short form {ROOT_CA_SHORT_FINGERPRINT})"
        )
        for line in lines
    )


def test_a_missing_root_certificate_is_a_problem(tmp_path: Path) -> None:
    problems = _problems(_diagnose(tmp_path, root_ca=False))
    assert len(problems) == 1
    assert problems[0].startswith("root certificate ")
    assert problems[0].endswith("/root.crt cannot be read")


def test_diagnostics_name_each_problem_with_a_hint(tmp_path: Path) -> None:
    root = tmp_path / "srv"
    unhealthy = HEALTHY.replace(
        "core\trunning\tUp 2 minutes (healthy)", "core\trunning\tUp 1 minute (unhealthy)"
    )
    commands = make_commands(outputs={PS: unhealthy})

    def not_ready(_target: ReadyTarget) -> object:
        raise NotReadyError("HTTP 503, status 'starting'")

    report, _ = fixture_report()
    assert report.docker is not None
    assert report.data_root_space is not None
    low = replace(
        report.data_root_space,
        usage=DiskUsage(total_bytes=10 * 1024**3, used_bytes=0, free_bytes=RESERVE_BYTES - 1),
    )
    make_installation(tmp_path)
    os.rmdir(root / "cache")
    sections = _diagnose(
        tmp_path,
        commands=commands,
        check=not_ready,
        report_change={
            "docker": replace(report.docker, state=DockerState.DAEMON_UNREACHABLE),
            "data_root_space": low,
        },
        ownership=lambda path: (OwnershipProblem(path=path, reason="is writable by others"),),
    )
    problems = _problems(sections)
    assert "Docker: daemon_unreachable" in problems
    assert any(text.startswith("free on the data root's disk") for text in problems)
    assert any("writable by others" in text for text in problems)
    assert f"missing in {root}: cache" in problems
    assert "core: Up 1 minute (unhealthy)" in problems
    assert any("HTTP 503" in text for text in problems)
    lines = diagnose.render(sections)
    assert lines[-1] == f"{len(problems)} problem(s) found."
    assert "            Run: framehall-installer repair" in lines
    assert diagnose.has_problems(sections)


def test_diagnostics_without_an_installation_or_a_project(tmp_path: Path) -> None:
    report, _ = fixture_report()
    sections = diagnose.diagnose(
        None, report, commands=make_commands(), check=_ready, ownership=lambda root: ()
    )
    assert [section.title for section in sections] == ["Installation", "System"]
    assert _problems(sections) == ["no installation recorded"]
    installation = make_installation(tmp_path)
    Path(installation.compose_dir, "compose.yaml").unlink()
    Path(installation.compose_dir, ".env").unlink()
    os.rmdir(Path(installation.compose_dir, "caddy"))
    os.rmdir(installation.compose_dir)
    sections = _diagnose(tmp_path, state=_state(Path(installation.data_root), InstallStatus.FAILED))
    problems = _problems(sections)
    assert problems[0].startswith("status failed")
    assert problems[1].startswith("no Compose project")


def test_diagnostics_point_to_leftovers_and_unreadable_backups(tmp_path: Path) -> None:
    installation = make_installation(tmp_path)
    make_backups(installation, "manual")
    root = Path(installation.data_root)
    (root / "backups" / "framehall-broken").mkdir()
    (root / "metadata.before-restore-20261208T000000Z").mkdir()
    sections = _diagnose(tmp_path)
    backups = next(section for section in sections if section.title == "Backups")
    texts = [finding.text for finding in backups.findings]
    assert texts[0].startswith("2 in ")
    assert texts[1].startswith("latest: framehall-")
    assert any(text.startswith("framehall-broken:") for text in texts)
    assert any("metadata.before-restore-20261208T000000Z" in text for text in texts)


def test_diagnostics_name_a_docker_engine_older_than_28(tmp_path: Path) -> None:
    report, _ = fixture_report()
    assert report.docker is not None
    old = replace(
        report.docker,
        server_version=Version(26, 1, 5),
        source="distribution",
        problems=("Docker Engine 26.1.5 is older than 28.0.0",),
    )
    sections = _diagnose(tmp_path, report_change={"docker": old})
    system = next(section for section in sections if section.title == "System")
    found = [f for f in system.findings if f.text == "Docker Engine 26.1.5 is older than 28.0.0"]
    assert len(found) == 1
    assert found[0].problem
    assert "apt remove docker.io" in found[0].hint
    current = _diagnose(tmp_path)
    system = next(section for section in current if section.title == "System")
    assert not any(finding.problem for finding in system.findings)


def test_diagnostics_point_to_an_interrupted_move_of_profile_pictures(tmp_path: Path) -> None:
    installation = make_installation(tmp_path)
    moving = Path(installation.data_root, ".profiles-moving")
    moving.mkdir()
    sections = _diagnose(tmp_path)
    data = next(section for section in sections if section.title == "Data root")
    found = [finding for finding in data.findings if str(moving) in finding.text]
    assert len(found) == 1
    assert found[0].problem
    assert found[0].hint.startswith("Run: framehall-installer repair, which finishes the move.")
    moving.rmdir()
    sections = _diagnose(tmp_path)
    data = next(section for section in sections if section.title == "Data root")
    assert not any(".profiles-moving" in finding.text for finding in data.findings)


def test_the_report_file_is_new_root_only_and_has_the_logs(tmp_path: Path) -> None:
    installation = make_installation(tmp_path)
    commands = make_commands(outputs={tuple(compose_argv("logs")): "core-1 | started\n"})
    log = tmp_path / "installer.log"
    log.write_text("".join(f"line {index}\n" for index in range(500)))
    report = tmp_path / "report.txt"
    diagnose.write_report(
        str(report), ["Report"], commands=commands, compose_dir=installation.compose_dir,
        log_path=str(log),
    )  # fmt: skip
    text = report.read_text()
    assert stat.S_IMODE(report.stat().st_mode) == 0o600
    assert text.startswith("Report\n")
    assert "core-1 | started" in text
    assert "line 499" in text
    assert "line 199\n" not in text
    with pytest.raises(FileExistsError):
        diagnose.write_report(
            str(report), [], commands=commands, compose_dir=None, log_path=str(log)
        )


def test_diagnose_command_prints_and_exits_by_findings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    installation = make_installation(tmp_path)
    report, _ = fixture_report()
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(manage_cli, "load_state", lambda: _state(Path(installation.data_root)))
    monkeypatch.setattr(manage_cli, "collect_system_report", lambda *a, **k: report)
    monkeypatch.setattr(manage_cli, "LocalCommands", lambda: make_commands(outputs={PS: HEALTHY}))
    monkeypatch.setattr(manage_cli, "data_root_problems", lambda root: ())
    monkeypatch.setattr(manage_cli, "check_ready", _ready)
    assert main("diagnose", "--output", str(tmp_path / "out.txt")) == EXIT_OK
    out = capsys.readouterr().out
    assert "No problems found." in out
    assert (tmp_path / "out.txt").exists()

    def down(_target: ReadyTarget) -> object:
        raise NotReadyError("refused")

    monkeypatch.setattr(manage_cli, "check_ready", down)
    assert main("diagnose") == EXIT_FAILED
    assert main("diagnose", "--output", str(tmp_path / "out.txt")) == 1
    assert "cannot write" in capsys.readouterr().err


def test_the_readiness_check_uses_the_installations_certificate(tmp_path: Path) -> None:
    seen: list[ReadyTarget] = []

    def check(target: ReadyTarget) -> object:
        seen.append(target)
        return {}

    _diagnose(tmp_path, check=check)
    assert seen[0].ca_file == f"{tmp_path / 'srv'}/{CA_ROOT_CERTIFICATE}"
