"""Event tests run the app in a real Uvicorn server on this test's event loop.

The server and the tests share one loop, so a test can reach the app's hub
and publisher directly (``live.app.state``) next to its WebSocket clients.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed
from websockets.typing import Origin

from framehall.app import create_app
from framehall.events.bus import Event, EventPublisher
from framehall.events.hub import EventHub
from framehall.events.router import WS_MAX_MESSAGE_BYTES
from tests.accounts import bearer, login
from tests.accounts import clean_state as clean_state
from tests.accounts import create_user as create_user
from tests.conftest import SettingsFactory


@dataclass
class LiveServer:
    app: FastAPI
    http_url: str
    ws_url: str
    client: httpx.AsyncClient

    @property
    def hub(self) -> EventHub:
        hub: EventHub = self.app.state.event_hub
        return hub

    async def publish(self, *events: Event) -> None:
        publisher: EventPublisher = self.app.state.event_publisher
        await publisher.publish(events)

    async def connect(
        self,
        *,
        origin: str | None = None,
        headers: dict[str, str] | None = None,
        source: str = "127.0.0.1",
    ) -> ClientConnection:
        """A new socket; ``source`` is the client address (any of 127.0.0.0/8)."""
        return await connect(
            self.ws_url,
            origin=Origin(origin) if origin else None,
            additional_headers=headers,
            open_timeout=5,
            close_timeout=2,
            local_addr=(source, 0),
        )

    async def socket(self, token: str) -> tuple[ClientConnection, dict[str, Any]]:
        """An authenticated socket and its ``auth.ok`` message."""
        websocket = await self.connect()
        await websocket.send(json.dumps({"type": "auth", "token": token}))
        message = await receive(websocket)
        assert message["type"] == "auth.ok", message
        return websocket, message

    async def sign_in(self, username: str = "anna") -> tuple[str, dict[str, Any]]:
        """Bearer login: the access token and the whole response."""
        body = await login(self.client, username)
        return body["access_token"], body

    def headers(self, token: str) -> dict[str, str]:
        return bearer(token)


LiveFactory = Callable[..., Awaitable[LiveServer]]


@pytest.fixture
async def start_live(make_settings: SettingsFactory) -> AsyncIterator[LiveFactory]:
    servers: list[tuple[uvicorn.Server, asyncio.Task[None], httpx.AsyncClient]] = []

    async def factory(**overrides: object) -> LiveServer:
        app = create_app(make_settings(**overrides))
        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=0,
            log_config=None,
            lifespan="on",
            ws_max_size=WS_MAX_MESSAGE_BYTES,
        )
        server = uvicorn.Server(config)
        task = asyncio.create_task(server.serve())
        async with asyncio.timeout(10):
            while not server.started:
                if task.done():
                    task.result()
                    pytest.fail("server stopped during startup")
                await asyncio.sleep(0.01)
            await app.state.event_hub.subscribed.wait()
        port = server.servers[0].sockets[0].getsockname()[1]
        client = httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}")
        servers.append((server, task, client))
        return LiveServer(
            app=app,
            http_url=f"http://127.0.0.1:{port}",
            ws_url=f"ws://127.0.0.1:{port}/api/v1/events",
            client=client,
        )

    yield factory
    for server, task, client in servers:
        await client.aclose()
        server.should_exit = True
        await task


@pytest.fixture
async def live(start_live: LiveFactory) -> LiveServer:
    return await start_live()


async def receive(websocket: ClientConnection, within: float = 3.0) -> dict[str, Any]:
    raw = await asyncio.wait_for(websocket.recv(), within)
    message: dict[str, Any] = json.loads(raw)
    return message


async def closed(websocket: ClientConnection, within: float = 8.0) -> tuple[int, str]:
    """Wait for the server to close the socket; fails if a message arrives first."""
    try:
        message = await asyncio.wait_for(websocket.recv(), within)
    except ConnectionClosed as exc:
        frame = exc.rcvd
    else:
        pytest.fail(f"expected the socket to close, got {message!r}")
    assert frame is not None, "closed without a close frame"
    return frame.code, frame.reason


async def wait_until(condition: Callable[[], bool], within: float = 2.0) -> None:
    async with asyncio.timeout(within):
        while True:
            if condition():
                return
            await asyncio.sleep(0.01)
