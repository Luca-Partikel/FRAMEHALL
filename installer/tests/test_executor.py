"""The executor with recorded systems and fake commands.

The commands are recorded instead of run, and every file is written below a
temporary directory. Real runs on a disposable machine are described in
docs/INSTALLATION.md ("Testing the installer"); CI runs one on its runner.
"""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest

from framehall_installer.detect.docker import DockerState
from framehall_installer.detect.report import SystemReport
from framehall_installer.plan.docker_install import KEYRING_PATH, SOURCES_PATH, docker_key
from framehall_installer.plan.executor import DeployRunner, OwnershipCheck
from framehall_installer.plan.ownership import OwnershipProblem
from framehall_installer.plan.plan import CA_ROOT_CERTIFICATE, StepKind, build_plan
from framehall_installer.plan.project import KEPT_ENV_HEADER
from framehall_installer.plan.ready import NotReadyError, ReadyTarget
from framehall_installer.plan.runner import EventKind, RunEvent
from framehall_installer.plan.settings import (
    AccessMode,
    InstallMode,
    InstallSettings,
    TlsIssuer,
    default_settings,
)
from framehall_installer.plan.state import InstallStatus, load_state
from tests.fakes import FakeCommands
from tests.helpers import ROOT_CA, ROOT_CA_FINGERPRINT, ROOT_CA_SHORT_FINGERPRINT
from tests.tui_support import fixture_report


def no_problems(_path: str) -> tuple[OwnershipProblem, ...]:
    return ()


DEPLOY = Path(__file__).resolve().parents[2] / "deploy"
TOKEN = "setup-token-for-tests-0123456789"  # noqa: S105 - a fixed test value
KEY = "0123456789abcdef0123456789abcdef"  # a made-up TMDB API key, 32 hex characters


@dataclass
class Clock:
    now: float = 0.0

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@dataclass
class Setup:
    runner: DeployRunner
    commands: FakeCommands
    settings: InstallSettings
    report: SystemReport
    tmp: Path
    checks: list[ReadyTarget]
    events: list[RunEvent] = field(default_factory=list)

    @property
    def data_root(self) -> Path:
        return Path(self.settings.data_root)

    @property
    def state_path(self) -> str:
        return str(self.tmp / "state" / "state.json")

    @property
    def log_path(self) -> Path:
        return self.tmp / "installer.log"

    def run(self, abort_after: int | None = None, *, tmdb_key: str | None = None) -> None:
        plan = build_plan(self.settings, self.report, tmdb_key=tmdb_key)
        finished = 0

        def emit(event: RunEvent) -> None:
            nonlocal finished
            self.events.append(event)
            if event.kind is EventKind.STEP_FINISHED:
                finished += 1

        self.runner.run(plan, emit, lambda: abort_after is not None and finished >= abort_after)

    def kinds(self) -> list[EventKind]:
        return [event.kind for event in self.events]


def make_setup(
    tmp_path: Path,
    *,
    report_name: str = "debian-12-docker.json",
    ready: Sequence[Exception | None] = (None,),
    change: dict[str, object] | None = None,
    commands: FakeCommands | None = None,
    docker_missing: bool = False,
    bundle: Path = DEPLOY,
    data_root_check: OwnershipCheck | None = None,
    bundle_check: OwnershipCheck | None = None,
) -> Setup:
    report, _ = fixture_report(report_name)
    if docker_missing and report.docker is not None:
        report = replace(report, docker=replace(report.docker, state=DockerState.NOT_INSTALLED))
    values: dict[str, object] = {
        "data_root": str(tmp_path / "srv"),
        "site_addresses": ("framehall.test", "192.0.2.10"),
        **(change or {}),
    }
    settings = replace(default_settings(report, InstallMode.STANDARD), **values)  # type: ignore[arg-type]
    fake = commands or FakeCommands()
    answers = list(ready)
    checks: list[ReadyTarget] = []

    def check(target: ReadyTarget) -> object:
        checks.append(target)
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if answer is not None:
            raise answer
        return {"status": "ready"}

    clock = Clock()
    (tmp_path / "system").mkdir()
    runner = DeployRunner(
        report=report,
        bundle=str(bundle),
        commands=fake,
        state_path=str(tmp_path / "state" / "state.json"),
        log_path=str(tmp_path / "installer.log"),
        ready_timeout=10,
        check=check,
        clock=clock.time,
        sleep=clock.sleep,
        systemd=True,
        system_root=str(tmp_path / "system"),
        # tmp_path is under the world-writable /tmp; test_ownership.py checks
        # ownership, and the tests below that the executor applies the checks.
        data_root_check=data_root_check or no_problems,
        bundle_check=bundle_check or no_problems,
        # Core's user is 10001; only root may hand a file to it.
        secret_owner=os.getuid(),
    )
    setup = Setup(
        runner=runner, commands=fake, settings=settings, report=report, tmp=tmp_path, checks=checks
    )
    # Caddy creates its certificate authority when it starts; the fake run does not.
    ca = setup.data_root / CA_ROOT_CERTIFICATE
    ca.parent.mkdir(parents=True)
    ca.write_bytes(ROOT_CA.read_bytes())
    return setup


# --- a complete installation ---------------------------------------------------------------


def test_installation_runs_every_step_and_reports_the_outcome(tmp_path: Path) -> None:
    setup = make_setup(tmp_path)
    token_file = setup.data_root / "config/core/setup-token"
    token_file.parent.mkdir(parents=True)
    token_file.write_text(TOKEN + "\n")

    setup.run()

    assert setup.kinds()[-1] is EventKind.FINISHED
    outcome = setup.events[-1].outcome
    assert outcome is not None
    assert outcome.setup_token == TOKEN
    assert outcome.setup_token_file == str(token_file)
    assert outcome.access_urls == ("https://framehall.test/", "https://192.0.2.10/")
    assert outcome.certificate_path == f"{setup.data_root}/{CA_ROOT_CERTIFICATE}"
    # Apps download the root and show its fingerprint (a TV the short form); the
    # summary gives the address and both forms.
    assert (
        f"Its SHA-256 fingerprint is {ROOT_CA_FINGERPRINT} (short form "
        f"{ROOT_CA_SHORT_FINGERPRINT}). FRAMEHALL's apps download it from "
        "https://framehall.test/.well-known/framehall/root-ca.crt and show the fingerprint or "
        "its short form: trust it only if they match."
    ) in outcome.notes

    compose_dir = str(setup.data_root / "config/compose")
    argvs = setup.commands.argvs()
    assert argvs[0] == ("sh", str(DEPLOY / "scripts/init-data-root.sh"), str(setup.data_root))
    assert ("docker", "image", "inspect", "--format", "{{.Id}}", "framehall-core:local") in argvs
    run_calls = {argv: cwd for argv, cwd, _ in setup.commands.calls}
    pull = ("docker", "compose", "--progress", "plain", "pull", "--policy", "missing")
    assert run_calls[pull] == compose_dir
    up = next(argv for argv in argvs if argv[4:5] == ("up",))
    assert {"--detach", "--wait", "--remove-orphans"} <= set(up)
    assert run_calls[up] == compose_dir

    # The project: bundle files unchanged, the .env from the settings. Only
    # root reads the Compose files and the .env; Caddy (user 10002) reads
    # the Caddyfile through a bind mount.
    for name in ("compose.yaml", "compose.caddy.yaml", "caddy/Caddyfile"):
        assert (Path(compose_dir) / name).read_bytes() == (DEPLOY / name).read_bytes()
    for name, mode in (
        ("compose.yaml", 0o600),
        ("compose.caddy.yaml", 0o600),
        (".env", 0o600),
        ("caddy/Caddyfile", 0o644),
    ):
        assert (Path(compose_dir) / name).stat().st_mode & 0o777 == mode, name
    assert not (Path(compose_dir) / "compose.direct.yaml").exists()
    env = (Path(compose_dir) / ".env").read_text()
    assert "COMPOSE_FILE='compose.yaml:compose.caddy.yaml'" in env
    assert f"FRAMEHALL_DATA_ROOT='{setup.data_root}'" in env

    # The readiness check speaks to this machine under the first site address.
    target = setup.checks[0]
    assert (target.scheme, target.connect_host, target.port) == ("https", "127.0.0.1", 443)
    assert target.server_name == "framehall.test"
    assert target.ca_file == outcome.certificate_path

    state = load_state(setup.state_path)
    assert state is not None
    assert state.status is InstallStatus.COMPLETE
    assert state.settings == setup.settings
    assert state.completed_steps == tuple(
        step.value
        for step in (
            StepKind.PREPARE_DATA_ROOT,
            StepKind.WRITE_PROJECT,
            StepKind.PULL_IMAGES,
            StepKind.START,
            StepKind.CHECK_READY,
        )
    )
    assert Path(setup.state_path).stat().st_mode & 0o777 == 0o600


def test_the_setup_token_never_reaches_the_log(tmp_path: Path) -> None:
    setup = make_setup(tmp_path)
    token_file = setup.data_root / "config/core/setup-token"
    token_file.parent.mkdir(parents=True)
    token_file.write_text(TOKEN)

    setup.run()

    log = setup.log_path.read_text()
    assert "finished: FRAMEHALL is installed and ready." in log
    assert "step_started step 1: Prepare" in log
    assert TOKEN not in log
    assert all(TOKEN not in event.message for event in setup.events)
    assert setup.log_path.stat().st_mode & 0o777 == 0o600
    assert TOKEN not in Path(setup.state_path).read_text()


def test_without_a_setup_token_the_outcome_says_why(tmp_path: Path) -> None:
    setup = make_setup(tmp_path)
    setup.run()
    outcome = setup.events[-1].outcome
    assert outcome is not None
    assert outcome.setup_token is None
    assert any("no setup token" in note for note in outcome.notes)


@pytest.mark.parametrize(
    ("content", "noted"), [(None, True), ("", True), ("\n", True), (KEY, False)]
)
def test_the_outcome_says_how_to_add_a_tmdb_key_when_there_is_none(
    tmp_path: Path, content: str | None, noted: bool
) -> None:
    setup = make_setup(tmp_path)
    if content is not None:
        key_file = setup.data_root / "config/secrets/tmdb_api_key"
        key_file.parent.mkdir(parents=True)
        key_file.write_text(content)
    setup.run()
    outcome = setup.events[-1].outcome
    assert outcome is not None
    notes = [note for note in outcome.notes if "TMDB key" in note]
    assert bool(notes) is noted
    assert all(KEY not in note for note in outcome.notes)


@pytest.mark.parametrize(
    ("own_lines", "noted"),
    [("", True), ("FRAMEHALL_SEARCH_LOOKUPS=false\n", False)],
)
def test_the_outcome_says_what_search_may_send_and_keeps_own_env_lines(
    tmp_path: Path, own_lines: str, noted: bool
) -> None:
    # A resumed or repeated run finds the .env of the first: the installer
    # rewrites its own variables and keeps the administrator's.
    setup = make_setup(tmp_path)
    env = setup.data_root / "config/compose/.env"
    env.parent.mkdir(parents=True, exist_ok=True)
    env.write_text(f"FRAMEHALL_IMAGE='framehall-core:old'\n{own_lines}")
    setup.run()
    written = env.read_text()
    assert "FRAMEHALL_IMAGE='framehall-core:local'" in written
    assert "framehall-core:old" not in written
    if own_lines:
        assert written.endswith(f"{KEPT_ENV_HEADER}\n{own_lines}")
    outcome = setup.events[-1].outcome
    assert outcome is not None
    notes = [note for note in outcome.notes if note.startswith("Search: ")]
    assert bool(notes) is noted
    if noted:
        assert f"{setup.data_root}/config/compose/.env" in notes[0]


def test_a_tmdb_key_from_the_plan_is_stored_but_never_logged(tmp_path: Path) -> None:
    setup = make_setup(tmp_path)
    # The fake run does not start init-data-root.sh, which creates the empty file.
    secrets = setup.data_root / "config/secrets"
    secrets.mkdir(parents=True)
    (secrets / "tmdb_api_key").write_text("")

    setup.run(tmdb_key=KEY)

    key_file = secrets / "tmdb_api_key"
    assert key_file.read_text() == f"{KEY}\n"
    assert stat.S_IMODE(key_file.stat().st_mode) == stat.S_IRUSR
    assert key_file.stat().st_uid == os.getuid()
    log = setup.log_path.read_text()
    assert f"stored   {key_file} (the TMDB key)" in log
    assert KEY not in log
    assert all(KEY not in event.message for event in setup.events)
    assert KEY not in Path(setup.state_path).read_text()
    outcome = setup.events[-1].outcome
    assert outcome is not None
    assert not [note for note in outcome.notes if "TMDB key" in note]


def test_direct_mode_writes_the_direct_file_and_checks_plain_http(tmp_path: Path) -> None:
    setup = make_setup(
        tmp_path,
        change={"access": AccessMode.DIRECT, "core_port": 8096, "allow_plain_http": True},
    )
    setup.run()
    compose_dir = setup.data_root / "config/compose"
    assert (compose_dir / "compose.direct.yaml").is_file()
    assert not (compose_dir / "caddy").exists()
    assert "FRAMEHALL_COOKIE_SECURE='auto'" in (compose_dir / ".env").read_text()
    target = setup.checks[0]
    assert (target.scheme, target.connect_host, target.port) == ("http", "127.0.0.1", 8096)
    outcome = setup.events[-1].outcome
    assert outcome is not None
    assert any("Plain HTTP" in note for note in outcome.notes)


def test_a_media_directory_elsewhere_gets_its_import_root_from_the_script(tmp_path: Path) -> None:
    media = tmp_path / "nas"
    media.mkdir()
    setup = make_setup(tmp_path, change={"media_root": str(media)})
    setup.run()
    script = str(DEPLOY / "scripts/init-data-root.sh")
    assert setup.commands.argvs()[0] == ("sh", script, str(setup.data_root), str(media))


def test_a_missing_media_directory_stops_before_the_script_runs(tmp_path: Path) -> None:
    setup = make_setup(tmp_path, change={"media_root": str(tmp_path / "unmounted")})
    setup.run()
    assert setup.commands.argvs() == []
    assert any("does not exist" in str(event) for event in setup.events)


# --- idempotence and resuming --------------------------------------------------------------


def test_a_second_run_changes_nothing_and_keeps_edited_files(tmp_path: Path) -> None:
    setup = make_setup(tmp_path)
    setup.run()
    compose_dir = setup.data_root / "config/compose"
    caddyfile = compose_dir / "caddy/Caddyfile"
    caddyfile.write_text("# edited by hand\n")
    setup.events.clear()

    setup.run()

    logs = [event.message for event in setup.events if event.kind is EventKind.LOG]
    assert f"unchanged {compose_dir}/compose.yaml" in logs
    assert any(line.startswith(f"updated   {caddyfile}") for line in logs)
    assert caddyfile.read_bytes() == (DEPLOY / "caddy/Caddyfile").read_bytes()
    assert Path(f"{caddyfile}.previous").read_text() == "# edited by hand\n"
    assert setup.kinds()[-1] is EventKind.FINISHED


def test_abort_stops_between_steps_and_can_resume(tmp_path: Path) -> None:
    setup = make_setup(tmp_path)
    setup.run(abort_after=2)

    assert setup.kinds()[-1] is EventKind.ABORTED
    assert "--resume" in setup.events[-1].message
    state = load_state(setup.state_path)
    assert state is not None
    assert state.status is InstallStatus.FAILED
    assert state.completed_steps == ("prepare_data_root", "write_project")
    assert not any(argv[4:5] == ("up",) for argv in setup.commands.argvs())


def test_a_failed_start_logs_diagnostics_and_records_the_failure(tmp_path: Path) -> None:
    commands = FakeCommands(
        fail={("docker", "compose", "--progress", "plain", "up"): "exit status 1"},
        outputs={("docker", "compose", "ps"): "core: Up 3 minutes (unhealthy)\n"},
    )
    setup = make_setup(tmp_path, commands=commands)
    setup.run()

    assert setup.kinds()[-1] is EventKind.FAILED
    assert "Start FRAMEHALL" in setup.events[-1].message
    logs = [event.message for event in setup.events if event.kind is EventKind.LOG]
    assert "core: Up 3 minutes (unhealthy)" in logs
    state = load_state(setup.state_path)
    assert state is not None
    assert state.status is InstallStatus.FAILED
    assert "exit status 1" in state.message
    assert not setup.checks


# --- images ----------------------------------------------------------------------------------


def test_a_local_image_that_is_missing_stops_with_a_build_hint(tmp_path: Path) -> None:
    setup = make_setup(tmp_path, commands=FakeCommands(missing_images={"framehall-core:local"}))
    setup.run()
    assert setup.kinds()[-1] is EventKind.FAILED
    assert (
        "docker build --tag framehall-core:local --file core/Dockerfile ."
        in setup.events[-1].message
    )


def test_a_registry_image_is_pulled_even_when_missing_locally(tmp_path: Path) -> None:
    image = "ghcr.io/luca-partikel/framehall-core@sha256:" + "0" * 64
    setup = make_setup(
        tmp_path,
        change={"core_image": image},
        commands=FakeCommands(missing_images={image}),
    )
    setup.run()
    assert setup.kinds()[-1] is EventKind.FINISHED


# --- readiness ---------------------------------------------------------------------------


def test_readiness_is_retried_until_it_answers(tmp_path: Path) -> None:
    setup = make_setup(tmp_path, ready=(NotReadyError("HTTP 503"), NotReadyError("HTTP 503"), None))
    setup.run()
    assert setup.kinds()[-1] is EventKind.FINISHED
    assert len(setup.checks) == 3


def test_readiness_that_never_answers_fails_the_step(tmp_path: Path) -> None:
    setup = make_setup(tmp_path, ready=(NotReadyError("HTTP 503, status 'not_ready'"),))
    setup.run()
    assert setup.kinds()[-1] is EventKind.FAILED
    assert "not ready after 10 s: HTTP 503" in setup.events[-1].message


def test_without_a_public_certificate_acme_installations_finish_with_a_warning(
    tmp_path: Path,
) -> None:
    setup = make_setup(
        tmp_path,
        change={"tls_issuer": TlsIssuer.ACME, "site_addresses": ("media.example.org",)},
        ready=(NotReadyError("certificate verify failed"),),
    )
    setup.run()
    assert setup.kinds()[-1] is EventKind.FINISHED
    logs = [event.message for event in setup.events if event.kind is EventKind.LOG]
    assert any(line.startswith("warning: no valid public certificate yet") for line in logs)
    assert setup.checks[0].ca_file is None


# --- Docker --------------------------------------------------------------------------------


def test_docker_is_installed_from_dockers_repository_when_missing(tmp_path: Path) -> None:
    setup = make_setup(tmp_path, report_name="debian-12-minimal.json", docker_missing=True)
    report, _ = fixture_report("debian-12-minimal.json")
    assert report.operating_system is not None
    codename = report.operating_system.version_codename
    architecture = report.operating_system.architecture

    setup.run()

    assert setup.kinds()[-1] is EventKind.FINISHED
    argvs = setup.commands.argvs()
    assert argvs[:5] == [
        ("apt-get", "update"),
        ("apt-get", "install", "--yes", "--no-install-recommends", "ca-certificates"),
        ("apt-get", "update"),
        (
            "apt-get",
            "install",
            "--yes",
            "docker-ce",
            "docker-ce-cli",
            "containerd.io",
            "docker-buildx-plugin",
            "docker-compose-plugin",
        ),
        ("systemctl", "enable", "--now", "docker.service"),
    ]
    assert all(
        env == {"DEBIAN_FRONTEND": "noninteractive"}
        for argv, _, env in setup.commands.calls
        if argv[0] == "apt-get"
    )
    system = tmp_path / "system"
    assert (system / KEYRING_PATH.lstrip("/")).read_bytes() == docker_key()
    for path in (KEYRING_PATH, SOURCES_PATH):  # apt reads them as _apt
        assert (system / path.lstrip("/")).stat().st_mode & 0o777 == 0o644
    sources = (system / SOURCES_PATH.lstrip("/")).read_text()
    assert "URIs: https://download.docker.com/linux/debian\n" in sources
    assert f"Suites: {codename}\n" in sources
    assert f"Architectures: {architecture}\n" in sources
    assert f"Signed-By: {KEYRING_PATH}\n" in sources


def test_docker_is_not_installed_when_it_is_present(tmp_path: Path) -> None:
    setup = make_setup(tmp_path)
    setup.run()
    assert not any(argv[0] == "apt-get" for argv in setup.commands.argvs())


def test_state_file_is_valid_json_without_secrets(tmp_path: Path) -> None:
    setup = make_setup(tmp_path)
    setup.run()
    data = json.loads(Path(setup.state_path).read_text())
    assert data["status"] == "complete"
    assert data["settings"]["data_root"] == str(setup.data_root)
    assert "password" not in json.dumps(data).lower()


@pytest.mark.parametrize("missing", ["compose.yaml", "scripts/init-data-root.sh"])
def test_an_incomplete_bundle_fails_the_first_step_that_needs_it(
    tmp_path: Path, missing: str
) -> None:
    bundle = tmp_path / "bundle"
    for name in (
        "compose.yaml",
        "compose.caddy.yaml",
        "compose.direct.yaml",
        "caddy/Caddyfile",
        "scripts/init-data-root.sh",
    ):
        (bundle / name).parent.mkdir(parents=True, exist_ok=True)
        (bundle / name).write_bytes((DEPLOY / name).read_bytes())
    (bundle / missing).unlink()
    setup = make_setup(tmp_path, bundle=bundle)
    setup.run()
    assert setup.kinds()[-1] is EventKind.FAILED
    assert "not a FRAMEHALL deployment bundle" in setup.events[-1].message
    assert missing in setup.events[-1].message


# --- guards before the first step (security review I6-1, I6-3, I6-5) ---------------------


def test_an_unsafe_data_root_stops_the_run_before_anything_changes(tmp_path: Path) -> None:
    def data_root_check(path: str) -> tuple[OwnershipProblem, ...]:
        return (OwnershipProblem(path, "belongs to uid 1000"),)

    setup = make_setup(tmp_path, data_root_check=data_root_check)
    setup.run()

    assert setup.kinds() == [EventKind.FAILED]
    message = setup.events[0].message
    assert "another user could change what the installer runs as root" in message
    assert f"{setup.data_root} belongs to uid 1000." in message
    assert f"chown root:root {setup.data_root}" in message
    assert setup.commands.calls == []
    assert not (setup.data_root / "config/compose").exists()
    assert load_state(str(tmp_path / "state" / "state.json")) is None


def test_an_unsafe_bundle_stops_the_run(tmp_path: Path) -> None:
    def bundle_check(path: str) -> tuple[OwnershipProblem, ...]:
        return (OwnershipProblem(f"{path}/scripts", "is writable by every user"),)

    setup = make_setup(tmp_path, bundle_check=bundle_check)
    setup.run()

    assert setup.kinds() == [EventKind.FAILED]
    assert f"{DEPLOY}/scripts is writable by every user." in setup.events[0].message
    assert setup.commands.calls == []


def test_the_checks_see_the_data_root_and_the_bundle(tmp_path: Path) -> None:
    seen: list[str] = []

    def record(path: str) -> tuple[OwnershipProblem, ...]:
        seen.append(path)
        return ()

    setup = make_setup(tmp_path, data_root_check=record, bundle_check=record)
    setup.run()

    assert setup.kinds()[-1] is EventKind.FINISHED
    assert seen == [str(setup.data_root), str(DEPLOY)]


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("server_name", "home\nFRAMEHALL_IMAGE=evil", "contains a control character"),
        ("data_root", "frame'hall", "contains a single quote"),
        ("data_root", "a:b", "contains a colon"),
    ],
)
def test_values_compose_cannot_carry_stop_the_run(
    tmp_path: Path, field: str, value: str, expected: str
) -> None:
    # Data directories stay inside tmp_path: the setup writes into them.
    if field == "data_root":
        value = str(tmp_path / value)
    setup = make_setup(tmp_path, change={field: value})
    setup.run()

    assert setup.kinds() == [EventKind.FAILED]
    assert expected in setup.events[0].message
    assert setup.commands.calls == []


def test_dollar_and_hash_are_written_literally(tmp_path: Path) -> None:
    setup = make_setup(tmp_path, change={"server_name": "Kino $HOME #1"})
    setup.run()

    assert setup.kinds()[-1] is EventKind.FINISHED
    env = (setup.data_root / "config/compose/.env").read_text(encoding="utf-8")
    assert "FRAMEHALL_SERVER_NAME='Kino $HOME #1'\n" in env


def test_the_log_is_not_opened_through_a_symbolic_link(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.write_text("")
    setup = make_setup(tmp_path)
    (tmp_path / "installer.log").symlink_to(target)

    setup.run()

    assert setup.kinds() == [EventKind.FAILED]
    assert "Cannot open the log file" in setup.events[0].message
    assert target.read_text() == ""
    assert setup.commands.calls == []


def test_an_existing_log_becomes_root_only(tmp_path: Path) -> None:
    log = tmp_path / "installer.log"
    log.write_text("earlier run\n")
    log.chmod(0o644)
    setup = make_setup(tmp_path)

    setup.run()

    assert setup.kinds()[-1] is EventKind.FINISHED
    assert log.stat().st_mode & 0o777 == 0o600
    assert log.read_text().startswith("earlier run\n")


# --- single steps for the maintenance operations ----------------------------------------------


def test_single_steps_can_write_and_pull_another_project_directory(tmp_path: Path) -> None:
    setup = make_setup(tmp_path)
    plan = build_plan(setup.settings, setup.report)
    staged = tmp_path / "staged"
    staged.mkdir()
    lines: list[str] = []
    setup.runner.run_step(StepKind.WRITE_PROJECT, plan, lines.append, directory=str(staged))
    assert sorted(path.name for path in staged.iterdir()) == [
        ".env",
        "caddy",
        "compose.caddy.yaml",
        "compose.yaml",
    ]
    assert not (setup.data_root / "config/compose/compose.yaml").exists()
    setup.runner.run_step(StepKind.PULL_IMAGES, plan, lines.append, directory=str(staged))
    pulls = [cwd for argv, cwd, _ in setup.commands.calls if "pull" in argv]
    assert pulls == [str(staged)]
