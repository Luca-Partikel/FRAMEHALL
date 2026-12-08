"""Parts of the executor that touch real things: TLS, processes, files, keys."""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import shutil
import ssl
import stat
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from framehall_installer.plan.commands import CommandFailedError, LocalCommands
from framehall_installer.plan.docker_install import (
    DOCKER_KEY_FINGERPRINT,
    DockerInstallError,
    docker_key,
    repository_for,
)
from framehall_installer.plan.project import (
    PRIVATE_FILE,
    PUBLIC_FILE,
    Change,
    check_bundle,
    write_file,
)
from framehall_installer.plan.ready import NotReadyError, ReadyTarget, check_ready, ready_target
from framehall_installer.plan.settings import AccessMode, InstallSettings, TlsIssuer
from framehall_installer.plan.state import (
    InstallState,
    InstallStatus,
    StateError,
    load_state,
    save_state,
)

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"

# --- readiness over real TLS ---------------------------------------------------------------


def _openssl(*args: str, cwd: Path) -> None:
    subprocess.run(["openssl", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture(scope="module")
def certificates(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A CA and a server certificate for framehall.test and 127.0.0.1."""
    if shutil.which("openssl") is None:
        pytest.skip("openssl is not installed")
    directory = tmp_path_factory.mktemp("tls")
    _openssl(
        "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
        "-nodes", "-keyout", "ca.key", "-out", "ca.crt", "-days", "2",
        "-subj", "/CN=Test CA",
        # Python 3.13 verifies strictly (VERIFY_X509_STRICT), like Caddy's real CA.
        "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "keyUsage=critical,keyCertSign,cRLSign",
        cwd=directory,
    )  # fmt: skip
    (directory / "server.ext").write_text(
        "subjectAltName=DNS:framehall.test,IP:127.0.0.1\n"
        "basicConstraints=CA:FALSE\n"
        "keyUsage=critical,digitalSignature\n"
        "extendedKeyUsage=serverAuth\n"
        "subjectKeyIdentifier=hash\n"
        "authorityKeyIdentifier=keyid\n"
    )
    _openssl(
        "req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
        "-keyout", "server.key", "-out", "server.csr", "-subj", "/CN=framehall.test",
        cwd=directory,
    )  # fmt: skip
    _openssl(
        "x509", "-req", "-in", "server.csr", "-CA", "ca.crt", "-CAkey", "ca.key",
        "-CAcreateserial", "-out", "server.crt", "-days", "2", "-extfile", "server.ext",
        cwd=directory,
    )  # fmt: skip
    return directory


class _Handler(http.server.BaseHTTPRequestHandler):
    status = 200
    body: dict[str, object] = {"status": "ready", "checks": {}}  # noqa: RUF012 - test state
    hosts: list[str] = []  # noqa: RUF012 - test state

    def do_GET(self) -> None:
        type(self).hosts.append(self.headers.get("Host", ""))
        payload = json.dumps(type(self).body).encode()
        self.send_response(type(self).status if self.path == "/health/ready" else 404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture
def tls_server(certificates: Path) -> Iterator[int]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(certificates / "server.crt", certificates / "server.key")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _Handler.status, _Handler.body, _Handler.hosts = 200, {"status": "ready"}, []
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def _target(port: int, name: str, ca: Path | None) -> ReadyTarget:
    return ReadyTarget(
        scheme="https",
        connect_host="127.0.0.1",
        port=port,
        server_name=name,
        ca_file=str(ca) if ca else None,
    )


@pytest.mark.parametrize("name", ["framehall.test", "127.0.0.1"])
def test_readiness_over_https_checks_the_certificate_for_the_name(
    tls_server: int, certificates: Path, name: str
) -> None:
    document = check_ready(_target(tls_server, name, certificates / "ca.crt"))
    assert document["status"] == "ready"
    assert _Handler.hosts[-1] == f"{name}:{tls_server}"


def test_a_certificate_for_another_name_is_refused(tls_server: int, certificates: Path) -> None:
    with pytest.raises(NotReadyError, match="certificate"):
        check_ready(_target(tls_server, "other.test", certificates / "ca.crt"))


def test_an_untrusted_certificate_authority_is_refused(tls_server: int) -> None:
    with pytest.raises(NotReadyError, match="certificate verify failed"):
        check_ready(_target(tls_server, "framehall.test", None))


def test_not_ready_answers_are_errors(tls_server: int, certificates: Path) -> None:
    _Handler.status, _Handler.body = 503, {"status": "not_ready"}
    with pytest.raises(NotReadyError, match="HTTP 503, status 'not_ready'"):
        check_ready(_target(tls_server, "framehall.test", certificates / "ca.crt"))


def test_a_closed_port_is_not_ready() -> None:
    target = ReadyTarget(scheme="http", connect_host="127.0.0.1", port=9, server_name="127.0.0.1")
    with pytest.raises(NotReadyError):
        check_ready(target, timeout=2)


def test_ready_targets_follow_the_access_mode() -> None:
    https = InstallSettings(site_addresses=("framehall.local", "192.0.2.10"), https_port=8443)
    target = ready_target(https, "/srv/framehall/ca.crt")
    assert (target.scheme, target.port, target.server_name) == ("https", 8443, "framehall.local")
    assert target.ca_file == "/srv/framehall/ca.crt"
    assert target.url == "https://framehall.local:8443/health/ready"
    acme = InstallSettings(site_addresses=("media.example.org",), tls_issuer=TlsIssuer.ACME)
    assert ready_target(acme, "/ca.crt").ca_file is None
    direct = InstallSettings(access=AccessMode.DIRECT, core_bind="192.0.2.10", core_port=8096)
    target = ready_target(direct, None)
    assert (target.scheme, target.connect_host, target.port) == ("http", "192.0.2.10", 8096)
    wildcard = InstallSettings(access=AccessMode.DIRECT, core_bind="::")
    assert ready_target(wildcard, None).connect_host == "127.0.0.1"


# --- commands ------------------------------------------------------------------------------


def test_commands_pass_their_output_on_line_by_line() -> None:
    lines: list[str] = []
    LocalCommands().run(
        [sys.executable, "-c", "print('one'); print(''); print('two')"], on_line=lines.append
    )
    assert lines == ["one", "two"]


def test_a_failing_command_raises_with_its_exit_status() -> None:
    with pytest.raises(CommandFailedError, match="exit status 3"):
        LocalCommands().run([sys.executable, "-c", "raise SystemExit(3)"], on_line=print)


def test_a_command_that_runs_too_long_is_stopped() -> None:
    with pytest.raises(CommandFailedError, match="stopped after"):
        LocalCommands().run(
            [sys.executable, "-c", "import time; time.sleep(30)"], on_line=print, timeout=0.5
        )


def test_a_missing_program_cannot_start() -> None:
    with pytest.raises(CommandFailedError, match="cannot start"):
        LocalCommands().output(["/nonexistent/program"])


def test_a_command_reads_its_input_from_a_file(tmp_path: Path) -> None:
    source = tmp_path / "input.sql"
    source.write_bytes(b"line one\nline two\n")
    lines: list[str] = []
    LocalCommands().run(
        [sys.executable, "-c", "import sys; print(sys.stdin.read().upper(), end='')"],
        on_line=lines.append,
        stdin_path=str(source),
    )
    assert lines == ["LINE ONE", "LINE TWO"]
    with pytest.raises(CommandFailedError, match="cannot start"):
        LocalCommands().run(["/nonexistent/program"], on_line=print, stdin_path=str(source))
    with pytest.raises(CommandFailedError, match="cannot start"):
        LocalCommands().run(["true"], on_line=print, stdin_path=str(tmp_path / "missing"))


def test_binary_output_goes_to_a_new_root_only_file(tmp_path: Path) -> None:
    target = tmp_path / "dump"
    LocalCommands().to_file(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(bytes(range(256)))"],
        str(target),
    )
    assert target.read_bytes() == bytes(range(256))
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    with pytest.raises(FileExistsError):
        LocalCommands().to_file([sys.executable, "-c", "pass"], str(target))
    (tmp_path / "link").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(FileExistsError):
        LocalCommands().to_file([sys.executable, "-c", "pass"], str(tmp_path / "link"))
    assert not (tmp_path / "elsewhere").exists()


def test_to_file_reports_the_last_error_line_and_timeouts(tmp_path: Path) -> None:
    script = (
        "import sys; print('first', file=sys.stderr); print('last', file=sys.stderr); sys.exit(2)"
    )
    with pytest.raises(CommandFailedError, match="last"):
        LocalCommands().to_file([sys.executable, "-c", script], str(tmp_path / "a"))
    with pytest.raises(CommandFailedError, match="exit 2"):
        LocalCommands().to_file([sys.executable, "-c", "raise SystemExit(2)"], str(tmp_path / "b"))
    with pytest.raises(CommandFailedError, match="stopped after"):
        LocalCommands().to_file(
            [sys.executable, "-c", "import time; time.sleep(30)"], str(tmp_path / "c"), timeout=0.5
        )
    with pytest.raises(CommandFailedError, match="cannot start"):
        LocalCommands().to_file(["/nonexistent/program"], str(tmp_path / "d"))


def test_commands_get_a_clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COMPOSE_FILE", "/srv/elsewhere/compose.yaml")
    monkeypatch.setenv("DOCKER_HOST", "tcp://198.51.100.1:2375")
    output = LocalCommands().output(
        [sys.executable, "-c", "import os, json; print(json.dumps(dict(os.environ)))"],
        env={"DEBIAN_FRONTEND": "noninteractive"},
    )
    environment = json.loads(output)
    assert "COMPOSE_FILE" not in environment
    assert "DOCKER_HOST" not in environment
    assert environment["DEBIAN_FRONTEND"] == "noninteractive"
    assert environment["PATH"]


# --- project files and bundle --------------------------------------------------------------


def test_write_file_is_atomic_and_keeps_the_previous_version(tmp_path: Path) -> None:
    path = tmp_path / "dir" / "file"
    assert write_file(str(path), b"one", PUBLIC_FILE).change is Change.CREATED
    assert path.stat().st_mode & 0o777 == 0o644
    assert write_file(str(path), b"one", PRIVATE_FILE).change is Change.UNCHANGED
    assert path.stat().st_mode & 0o777 == 0o600
    written = write_file(str(path), b"two", PRIVATE_FILE)
    assert written.change is Change.UPDATED
    assert written.previous == f"{path}.previous"
    assert path.read_bytes() == b"two"
    assert Path(f"{path}.previous").read_bytes() == b"one"
    assert path.stat().st_mode & 0o777 == 0o600
    assert sorted(item.name for item in path.parent.iterdir()) == ["file", "file.previous"]


def test_the_repository_deploy_directory_is_a_complete_bundle() -> None:
    assert check_bundle(str(DEPLOY)) == DEPLOY


# --- state ---------------------------------------------------------------------------------


def test_state_round_trips_and_is_private(tmp_path: Path) -> None:
    settings = InstallSettings(
        data_root="/srv/fh",
        media_root="/mnt/media",
        site_addresses=("framehall.local", "192.0.2.10"),
        tls_issuer=TlsIssuer.ACME,
        trusted_proxies=("10.0.0.0/8",),
    )
    state = InstallState(
        status=InstallStatus.FAILED,
        settings=settings,
        completed_steps=("prepare_data_root",),
        installer_version="0.1.0",
        updated_at="2026-12-08T03:00:00+00:00",
        message="Start FRAMEHALL: exit status 1",
    )
    path = tmp_path / "state" / "state.json"
    save_state(state, str(path))
    assert load_state(str(path)) == state
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700


def test_missing_state_is_none_and_broken_state_is_an_error(tmp_path: Path) -> None:
    assert load_state(str(tmp_path / "missing.json")) is None
    broken = tmp_path / "broken.json"
    broken.write_text("{not json")
    with pytest.raises(StateError):
        load_state(str(broken))
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"format": 99}))
    with pytest.raises(StateError, match="unknown state file format"):
        load_state(str(other))


def test_unknown_settings_from_a_newer_installer_are_ignored(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.write_text(
        json.dumps(
            {
                "format": 1,
                "status": "in_progress",
                "settings": {"data_root": "/srv/fh", "gpu": "vaapi"},
                "completed_steps": [],
            }
        )
    )
    state = load_state(str(path))
    assert state is not None
    assert state.settings.data_root == "/srv/fh"


# --- Docker's repository key --------------------------------------------------------------


def _v4_fingerprint(armored: bytes) -> str:
    """Fingerprint of the first public key packet (RFC 4880, section 12.2)."""
    lines = armored.decode().strip().splitlines()
    start = lines.index("") + 1
    body = "".join(line for line in lines[start:] if not line.startswith(("=", "-----")))
    data = base64.b64decode(body)
    tag = data[0]
    assert tag & 0x80, "not an OpenPGP packet"
    if tag & 0x40:  # new format
        length = data[1]
        if length < 192:
            header, size = 2, length
        else:
            header, size = 3, ((length - 192) << 8) + data[2] + 192
        assert tag & 0x3F == 6
    else:  # old format
        length_type = tag & 0x03
        assert (tag >> 2) & 0x0F == 6
        width = {0: 1, 1: 2, 2: 4}[length_type]
        header = 1 + width
        size = int.from_bytes(data[1 : 1 + width], "big")
    packet = data[header : header + size]
    assert packet[0] == 4, "not a version 4 key"
    digest = hashlib.sha1(b"\x99" + len(packet).to_bytes(2, "big") + packet)  # noqa: S324
    return digest.hexdigest().upper()


def test_the_bundled_docker_key_has_dockers_published_fingerprint() -> None:
    assert _v4_fingerprint(docker_key()) == DOCKER_KEY_FINGERPRINT


def test_docker_repository_for_supported_systems() -> None:
    debian = repository_for("debian", "trixie", "arm64")
    assert debian.url == "https://download.docker.com/linux/debian"
    assert "Suites: trixie\n" in debian.sources()
    assert "Architectures: arm64\n" in debian.sources()
    assert repository_for("ubuntu", "noble", "amd64").url.endswith("/linux/ubuntu")
    with pytest.raises(DockerInstallError, match="Debian and Ubuntu"):
        repository_for("fedora", "41", "amd64")
    with pytest.raises(DockerInstallError, match="codename"):
        repository_for("debian", None, "amd64")
