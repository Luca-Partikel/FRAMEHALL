from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from framehall.config import Settings
from framehall.logging import REDACTED, configure_logging, is_sensitive_key, redact_sensitive
from tests.conftest import SettingsFactory

SECRET = "query-secret-5f1c2e"


class _Ok(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = b"{}"
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture
def local_server() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Ok)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_sensitive_keys() -> None:
    for key in ("password", "new_password", "access_token", "Authorization", "cookie", "pin"):
        assert is_sensitive_key(key), key
    for key in ("event", "user_id", "pinned", "spin", "path"):
        assert not is_sensitive_key(key), key


def test_keys_passphrases_and_netrc_are_sensitive() -> None:
    for key in (
        "passphrase",
        "ssh_passphrase",
        "netrc",
        "netrc_file",
        "key",
        "private_key",
        "signing-key",
        "License.Key",
        "API_KEY",
    ):
        assert is_sensitive_key(key), key
    for key in ("keyword", "monkey", "keys_total", "key_count", "hotkey"):
        assert not is_sensitive_key(key), key


def test_redaction_is_recursive() -> None:
    event = {
        "event": "login",
        "password": "hunter2",
        "request": {"headers": {"authorization": "Bearer abc", "accept": "json"}},
        "attempts": [{"pin": "1234"}],
        "user": "luca",
    }
    result = redact_sensitive(None, "info", event)
    assert result["password"] == REDACTED
    assert result["request"]["headers"]["authorization"] == REDACTED
    assert result["request"]["headers"]["accept"] == "json"
    assert result["attempts"][0]["pin"] == REDACTED
    assert result["user"] == "luca"
    assert result["event"] == "login"


@pytest.mark.parametrize("level", ["INFO", "DEBUG"])
@pytest.mark.parametrize("log_format", ["json", "console"])
def test_request_urls_with_secrets_stay_out_of_the_logs(
    make_settings: SettingsFactory,
    local_server: str,
    capsys: pytest.CaptureFixture[str],
    level: str,
    log_format: str,
) -> None:
    settings: Settings = make_settings(log_level=level, log_format=log_format)
    configure_logging(settings)

    with httpx.Client() as client:
        response = client.get(f"{local_server}/3/search/movie", params={"api_key": SECRET})
    assert response.status_code == 200
    logging.getLogger("framehall.test").warning("request done")

    output = capsys.readouterr().err
    assert "request done" in output  # the handler did write
    assert SECRET not in output
    assert "HTTP Request" not in output
