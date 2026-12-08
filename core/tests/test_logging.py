from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import PurePosixPath

import httpx
import pytest
import structlog
import uvicorn
from fastapi import FastAPI

from framehall.config import Settings
from framehall.logging import (
    REDACTED,
    configure_logging,
    is_sensitive_key,
    redact_sensitive,
    redact_stream_tokens,
)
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


STREAM_TOKEN = "fhp_" + "Zx9-_" * 8 + "abc"  # 47 characters, like a real one
SESSION = "01a25462-9f8d-71e0-994b-6f6a948fe392"


def test_redaction_of_paths_and_tokens() -> None:
    cases = {
        f"/api/v1/stream/{SESSION}/{STREAM_TOKEN}/master.m3u8": (
            f"/api/v1/stream/{SESSION}/***/master.m3u8"
        ),
        f"/api/v1/stream/{SESSION}/{STREAM_TOKEN}": f"/api/v1/stream/{SESSION}/***",
        f"/api/v1/stream/{SESSION}/guess/segment_00001.m4s?x=1": (
            f"/api/v1/stream/{SESSION}/***/segment_00001.m4s?x=1"
        ),
        f"copied {STREAM_TOKEN} somewhere": "copied fhp_*** somewhere",
        "/api/v1/items/abc": "/api/v1/items/abc",
        # What someone typed into search.
        "/api/v1/search?q=nolan&limit=5": "/api/v1/search?q=***&limit=5",
        "/api/v1/search?limit=5&q=der%20pate&suggest=true": (
            "/api/v1/search?limit=5&q=***&suggest=true"
        ),
        '"GET /api/v1/items?kind=movie&q=geheim HTTP/1.1" 200': (
            '"GET /api/v1/items?kind=movie&q=*** HTTP/1.1" 200'
        ),
        "/api/v1/items?sequel=1": "/api/v1/items?sequel=1",
        "faq=1": "faq=1",
        # Starlette decodes parameter names: %71 is q.
        "GET /api/v1/search?%71=secret&limit=3": "GET /api/v1/search?%71=***&limit=3",
        "/api/v1/items?kind=show&%51=secret": "/api/v1/items?kind=show&%51=***",
    }
    for text, expected in cases.items():
        assert redact_stream_tokens(text) == expected
    assert STREAM_TOKEN not in redact_stream_tokens(
        f'"GET /x/stream/a/{STREAM_TOKEN}/b HTTP/1.1" {STREAM_TOKEN}'
    )


@pytest.mark.parametrize("log_format", ["json", "console"])
async def test_access_log_and_app_logs_hide_stream_tokens(
    make_settings: SettingsFactory,
    capsys: pytest.CaptureFixture[str],
    log_format: str,
) -> None:
    settings: Settings = make_settings(log_level="INFO", log_format=log_format)
    configure_logging(settings)
    app = FastAPI()

    @app.get("/api/v1/stream/{session_id}/{token}/{name}")
    async def stream(session_id: str, token: str, name: str) -> dict[str, str]:
        structlog.get_logger("framehall.test").info(
            "stream_request", path=f"/api/v1/stream/{session_id}/{token}/{name}", token=token
        )
        try:
            raise ValueError(f"no such session {token}")
        except ValueError:
            structlog.get_logger("framehall.test").exception("stream_failed")
        logging.getLogger("framehall.stdlib").warning("plain %s", token)
        # Values that are not text are rendered after the processors (Security PB-1).
        path = f"/api/v1/stream/{session_id}/{token}/{name}"
        structlog.get_logger("framehall.test").warning(
            "stream_objects",
            url=httpx.URL(f"http://localhost{path}"),
            file=PurePosixPath(path),
            raw=path.encode(),
            error=ValueError(f"no such session {token}"),
            nested=[(token,)],
        )
        return {"ok": "yes"}

    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None, access_log=True)
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    try:
        for _ in range(200):
            if server.started:
                break
            await asyncio.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        async with httpx.AsyncClient() as client:
            for name in ("master.m3u8", "segment_00042.m4s"):
                url = f"http://127.0.0.1:{port}/api/v1/stream/{SESSION}/{STREAM_TOKEN}/{name}"
                assert (await client.get(url)).status_code == 200
            # Search text in the query string (Security MS-2).
            url = f"http://127.0.0.1:{port}/api/v1/stream/{SESSION}/x/y"
            response = await client.get(url, params={"q": "Geheimer Suchbegriff", "limit": 3})
            assert response.status_code == 200
    finally:
        server.should_exit = True
        await task

    output = capsys.readouterr().err
    assert "uvicorn.access" in output  # Uvicorn's access lines were written
    assert f"/api/v1/stream/{SESSION}/***/segment_00042.m4s" in output
    assert "stream_failed" in output
    assert "plain" in output
    assert "stream_objects" in output
    assert STREAM_TOKEN not in output
    assert STREAM_TOKEN[4:20] not in output
    assert "q=***&limit=3" in output
    assert "Geheimer" not in output
