"""A client for the events WebSocket (``/api/v1/events``), as apps and Studio use it."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from typing import Any, Self
from urllib.parse import urlsplit, urlunsplit

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import ClientConnection, connect

EVENT_TIMEOUT_SECONDS = 10.0


def events_url(base_url: str) -> str:
    parts = urlsplit(base_url)
    scheme = "wss" if parts.scheme == "https" else "ws"
    return urlunsplit((scheme, parts.netloc, "/api/v1/events", "", ""))


class EventSocket:
    """One events socket. Received events are kept, so a test can look for one later."""

    def __init__(self, base_url: str, *, headers: Mapping[str, str] | None = None) -> None:
        self._connection: ClientConnection = connect(
            events_url(base_url),
            additional_headers=dict(headers or {}),
            open_timeout=EVENT_TIMEOUT_SECONDS,
            close_timeout=EVENT_TIMEOUT_SECONDS,
            proxy=None,
            # A plain connection that this class closes itself (see __exit__).
            legacy=True,
        )
        # Every event received, in order, and those no wait_for() call returned yet.
        self.events: list[dict[str, Any]] = []
        self._pending: list[dict[str, Any]] = []

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self._connection.close()

    def send_json(self, message: Mapping[str, Any]) -> None:
        self._connection.send(json.dumps(message))

    def authenticate(
        self, *, token: str | None = None, ticket: str | None = None
    ) -> dict[str, Any]:
        """Send the first message and return the ``auth.ok`` event."""
        message: dict[str, str] = {"type": "auth"}
        if token is not None:
            message["token"] = token
        if ticket is not None:
            message["ticket"] = ticket
        self.send_json(message)
        return self.wait_for("auth.ok")

    def wait_for(self, event_type: str, timeout: float = EVENT_TIMEOUT_SECONDS) -> dict[str, Any]:
        """Return the next event of this type that no earlier call returned.

        Events of other types that arrive meanwhile are kept for later calls.
        """
        for index, pending in enumerate(self._pending):
            if pending["type"] == event_type:
                return self._pending.pop(index)
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                msg = f"no {event_type!r} event within {timeout} s; received {self._seen()}"
                raise TimeoutError(msg)
            try:
                raw = self._connection.recv(timeout=remaining)
            except ConnectionClosed as exc:
                msg = (
                    f"socket closed ({exc.rcvd}) before a {event_type!r} event; "
                    f"received {self._seen()}"
                )
                raise AssertionError(msg) from None
            received: dict[str, Any] = json.loads(raw)
            self.events.append(received)
            if received["type"] == event_type:
                return received
            self._pending.append(received)

    def _seen(self) -> list[str]:
        return [str(event["type"]) for event in self.events]

    def wait_closed(self, timeout: float = EVENT_TIMEOUT_SECONDS) -> tuple[int, str]:
        """Read until the server closes the socket; return its close code and reason."""
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                msg = f"socket still open after {timeout} s"
                raise TimeoutError(msg)
            try:
                raw = self._connection.recv(timeout=remaining)
            except ConnectionClosed as exc:
                if exc.rcvd is None:
                    msg = "connection dropped without a close frame from the server"
                    raise AssertionError(msg) from None
                return exc.rcvd.code, exc.rcvd.reason
            received: dict[str, Any] = json.loads(raw)
            self.events.append(received)
            self._pending.append(received)
