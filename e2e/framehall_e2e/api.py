"""HTTP helpers for the flows: a client per simulated device and signed-in accounts.

Every client gets its own address, sent as ``X-Forwarded-For`` to the
harness-started server (which trusts 127.0.0.1 as its proxy). Rate limits
count per client address, so tests never share a budget. The addresses come
from 198.18.0.0/15 (RFC 2544, never routed) with a random start per run.
"""

from __future__ import annotations

import ipaddress
import itertools
import secrets
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

_FIRST_ADDRESS = ipaddress.IPv4Address("198.18.0.0")
_ADDRESS_SPACE = 2**17
_start = secrets.randbelow(_ADDRESS_SPACE - 4096)
_counter: Iterator[int] = itertools.count(1)

REQUEST_TIMEOUT_SECONDS = 15.0
# Device description sent at sign-in, as an app would.
APP_DEVICE: dict[str, Any] = {"device_name": "E2E harness", "platform": "other"}


def next_client_address() -> str:
    return str(_FIRST_ADDRESS + _start + next(_counter))


def new_password() -> str:
    """A random password that satisfies the administrator policy (15+ characters)."""
    return secrets.token_urlsafe(24)


def new_username(prefix: str = "e2e") -> str:
    return f"{prefix}-{secrets.token_hex(5)}"


class Device:
    """One simulated client device with its own address."""

    def __init__(self, base_url: str, *, forwarded: bool = True) -> None:
        self.address = next_client_address() if forwarded else "127.0.0.1"
        headers = {"X-Forwarded-For": self.address} if forwarded else {}
        self.http = httpx.Client(
            base_url=base_url, timeout=REQUEST_TIMEOUT_SECONDS, headers=headers
        )

    def close(self) -> None:
        self.http.close()

    def request(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        json: Any = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        merged = dict(headers or {})
        if token is not None:
            merged["Authorization"] = f"Bearer {token}"
        return self.http.request(method, path, json=json, headers=merged)

    def login(self, username: str, password: str) -> httpx.Response:
        return self.request(
            "POST",
            "/api/v1/auth/login",
            json={"username": username, "password": password, **APP_DEVICE},
        )


@dataclass
class Account:
    """A signed-in account as an app holds it (bearer tokens)."""

    device: Device
    user_id: str
    username: str
    password: str
    role: str
    session_id: str
    access_token: str
    refresh_token: str

    @classmethod
    def from_login(cls, device: Device, password: str, response: httpx.Response) -> Account:
        body = response.json()
        return cls(
            device=device,
            user_id=body["user"]["id"],
            username=body["user"]["username"],
            password=password,
            role=body["user"]["role"],
            session_id=body["session"]["id"],
            access_token=body["access_token"],
            refresh_token=body["refresh_token"],
        )

    @property
    def credentials(self) -> list[str]:
        return [self.password, self.access_token, self.refresh_token]

    def call(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        return self.device.request(
            method, path, token=self.access_token, json=json, headers=headers
        )


def expect(response: httpx.Response, status: int, code: str | None = None) -> dict[str, Any]:
    """Check the status (and problem ``code``) and return the JSON body, if any.

    Raises AssertionError, so pytest reports it as a test failure.
    """
    where = f"{response.request.method} {response.request.url.path}"
    if response.status_code != status:
        wanted = f"{status} {code}" if code else str(status)
        msg = f"{where}: expected {wanted}, got {response.status_code}: {response.text}"
        raise AssertionError(msg)
    if code is not None:
        content_type = response.headers.get("content-type", "")
        actual = (
            response.json().get("code")
            if content_type.startswith("application/problem+json")
            else None
        )
        if actual != code:
            msg = f"{where}: expected problem code {code!r}, got {content_type} {response.text}"
            raise AssertionError(msg)
    if not response.content:
        return {}
    body: dict[str, Any] = response.json()
    return body
