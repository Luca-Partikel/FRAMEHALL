"""Fake DNS and HTTP for provider tests. No network access."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl

import httpx

from framehall.metadata.providers import ProviderHttp, RateLimiter, provider_policy
from framehall.sources.http import SafeHttpClient

type Handler = Callable[[httpx.Request], httpx.Response]

PUBLIC_ADDRESSES = {
    "api.themoviedb.org": ["13.224.10.1"],
    "image.tmdb.org": ["13.224.10.2"],
    "api.tvmaze.com": ["104.21.0.10"],
    "static.tvmaze.com": ["104.21.0.11"],
    "datasets.imdbws.com": ["18.66.0.5"],
    "evil.example.org": ["93.184.215.14"],
    "internal.tmdb.org": ["10.0.0.5"],
}


class FakeResolver:
    def __init__(self, answers: Mapping[str, Sequence[str]] | None = None) -> None:
        self.answers = dict(answers or PUBLIC_ADDRESSES)

    async def __call__(self, host: str, port: int) -> Sequence[str]:
        if host not in self.answers:
            raise OSError(f"no answer for {host}")
        return self.answers[host]


@dataclass
class Seen:
    host: str
    path: str
    query: dict[str, str]
    headers: dict[str, str]


@dataclass
class FakeServer:
    """Routes by Host header and path; records every request."""

    routes: dict[tuple[str, str], Handler] = field(default_factory=dict)
    seen: list[Seen] = field(default_factory=list)

    def route(self, host: str, path: str, handler: Handler) -> None:
        self.routes[(host, path)] = handler

    def json(self, host: str, path: str, body: Any, status: int = 200) -> None:
        self.route(host, path, lambda _request: json_response(body, status))

    def handle(self, request: httpx.Request) -> httpx.Response:
        host = request.headers["host"]
        raw = request.url.raw_path.decode()
        path, _, query = raw.partition("?")
        self.seen.append(
            Seen(
                host,
                path,
                dict(parse_qsl(query)),
                {k.lower(): v for k, v in request.headers.items()},
            )
        )
        handler = self.routes.get((host, path))
        if handler is None:
            return httpx.Response(404, json={"status_code": 34})
        return handler(request)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def paths(self) -> list[str]:
        return [seen.path for seen in self.seen]


def json_response(
    body: Any, status: int = 200, headers: Mapping[str, str] | None = None
) -> httpx.Response:
    return httpx.Response(
        status,
        content=json.dumps(body).encode(),
        headers={"content-type": "application/json", **(headers or {})},
    )


async def no_sleep(_seconds: float) -> None:
    return None


def client(server: FakeServer, resolver: FakeResolver | None = None) -> SafeHttpClient:
    return SafeHttpClient(resolver=resolver or FakeResolver(), transport=server.transport)


def http(
    provider: str, hosts: frozenset[str], server: FakeServer, *, retries: int = 2
) -> ProviderHttp:
    return ProviderHttp(
        provider,
        client(server),
        provider_policy(hosts),
        RateLimiter(1000, 1.0, sleep=no_sleep),
        retries=retries,
        sleep=no_sleep,
    )
