"""What an operator and a container runtime rely on.

These checks need the server process and run in managed mode only: the
install sequence (migrate, then serve), structured logs, no credentials in
any output, and a clean stop on SIGTERM.
"""

from __future__ import annotations

import json
import signal
from typing import Any

import httpx

from framehall_e2e.api import Account, expect
from framehall_e2e.events import EventSocket
from framehall_e2e.flows import create_account
from framehall_e2e.stack import Stack


def _json_lines(output: str) -> list[dict[str, Any]]:
    """Parse every non-empty line; fail with the offending line if one is not JSON."""
    records: list[dict[str, Any]] = []
    for number, line in enumerate(output.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            raise AssertionError(f"line {number} is not JSON: {line!r}") from None
        assert isinstance(record, dict), f"line {number} is not a JSON object: {line!r}"
        records.append(record)
    return records


def test_migrate_on_an_empty_database_succeeds(managed: Stack) -> None:
    assert managed.migrate is not None
    assert managed.migrate.returncode == 0
    assert "Traceback" not in managed.migrate.output


def test_logs_are_structured_json(managed: Stack, api: httpx.Client) -> None:
    assert managed.server is not None
    assert managed.migrate is not None
    api.get("/health/ready")
    for output in (managed.migrate.output, managed.server.output()):
        records = _json_lines(output)
        for record in records:
            assert {"event", "level", "timestamp"} <= record.keys(), record
    events = [record["event"] for record in _json_lines(managed.server.output())]
    assert "framehall_started" in events


def test_no_credentials_in_any_output(managed: Stack, owner: Account) -> None:
    assert managed.server is not None
    assert managed.migrate is not None
    # Do the work that handles credentials in this test, so the check does not
    # depend on other tests: setup (through the owner fixture), sign-in with a
    # temporary and a permanent password, a wrong password, refresh, events.
    user = create_account(managed, owner)
    expect(user.device.login(user.username, user.password + "x"), 401, "invalid_credentials")
    rotated = expect(
        user.device.request(
            "POST", "/api/v1/auth/refresh", json={"refresh_token": user.refresh_token}
        ),
        200,
    )
    managed.secrets.extend([rotated["access_token"], rotated["refresh_token"]])
    with EventSocket(managed.base_url) as socket:
        socket.authenticate(token=rotated["access_token"])
    user.device.request("GET", "/api/v1/e2e-missing")

    outputs = {"migrate": managed.migrate.output, "serve": managed.server.output()}
    # Database password, setup token, passwords and tokens of every flow so far.
    assert len(managed.secrets) >= 10
    for name, output in outputs.items():
        leaked = [index for index, secret in enumerate(managed.secrets) if secret in output]
        assert leaked == [], f"credentials #{leaked} of the run appear in the {name} output"


def test_sigterm_stops_the_server_cleanly(managed: Stack) -> None:
    assert managed.start_server is not None
    server = managed.start_server("sigterm")
    assert httpx.get(f"{server.base_url}/health/ready", timeout=5).status_code == 200

    # stop() sends SIGTERM like `docker stop` and raises if the process is
    # still running after the timeout, so reaching the asserts means it stopped
    # in time without SIGKILL.
    returncode = server.stop()

    output = server.output()
    # Uvicorn shuts down gracefully and then re-raises the captured signal, so
    # the status is "terminated by SIGTERM" (143 in Docker), which Docker and
    # systemd treat as a normal stop. Any other status is a failure.
    assert returncode in (0, -signal.SIGTERM), output
    assert "Traceback" not in output
    events = [record["event"] for record in _json_lines(output)]
    # The lifespan shutdown ran: connections were closed before the exit.
    assert events.count("framehall_stopped") == 1, events
