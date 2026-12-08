"""Start the real server process with ``framehall serve`` and query it."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from framehall.config import Settings


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


@pytest.fixture
def server_url(settings: Settings) -> Iterator[str]:
    port = _free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith("FRAMEHALL_")}
    env.update(
        {
            "FRAMEHALL_DATABASE_URL": settings.database_url.get_secret_value(),
            "FRAMEHALL_REDIS_URL": settings.redis_url.get_secret_value(),
            "FRAMEHALL_SERVER_NAME": "Test Server",
            "FRAMEHALL_LOG_LEVEL": "WARNING",
        }
    )
    process = subprocess.Popen(  # noqa: S603 - fixed interpreter and module
        [sys.executable, "-m", "framehall", "serve", "--host", "127.0.0.1", "--port", str(port)],
        env=env,
        cwd=Path(__file__).resolve().parent.parent,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if process.poll() is not None:
                output = process.stdout.read() if process.stdout else ""
                pytest.fail(f"server exited early:\n{output}")
            try:
                httpx.get(f"{url}/health/live", timeout=0.5)
                break
            except httpx.TransportError:
                time.sleep(0.1)
        else:
            pytest.fail("server did not start within 20 seconds")
        yield url
    finally:
        process.terminate()
        process.wait(timeout=10)
        if process.stdout:
            process.stdout.close()


def test_serve_answers_health_and_system_info(server_url: str) -> None:
    ready = httpx.get(f"{server_url}/health/ready", timeout=5)
    assert ready.status_code == 200, ready.text
    info = httpx.get(f"{server_url}/api/v1/system/info", timeout=5)
    assert info.json()["server_name"] == "Test Server"
    assert "server" not in info.headers  # no server banner
    assert info.headers["x-request-id"]
