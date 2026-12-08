from __future__ import annotations

import gzip

import httpx
import pytest

from framehall.metadata.providers import (
    ProviderAuthError,
    ProviderHttp,
    ProviderNotFoundError,
    ProviderRateLimitedError,
    ProviderResponseError,
    ProviderUnavailableError,
    RateLimiter,
    image_type,
    provider_policy,
)
from tests.metadata.fakes import FakeResolver, FakeServer, client, http, json_response, no_sleep

HOSTS = frozenset({"api.themoviedb.org", "image.tmdb.org"})
URL = "https://api.themoviedb.org/3/movie/1"


def tmdb(server: FakeServer, retries: int = 2) -> ProviderHttp:
    return http("tmdb", HOSTS, server, retries=retries)


async def test_json_success_and_headers() -> None:
    server = FakeServer()
    server.json("api.themoviedb.org", "/3/movie/1", {"id": 1})
    assert await tmdb(server).get_json(URL, headers={"Authorization": "Bearer x"}) == {"id": 1}
    seen = server.seen[0]
    assert seen.headers["accept"] == "application/json"
    assert seen.headers["authorization"] == "Bearer x"
    assert seen.headers["user-agent"].startswith("FRAMEHALL/")


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (404, ProviderNotFoundError),
        (401, ProviderAuthError),
        (403, ProviderAuthError),
        (422, ProviderResponseError),
    ],
)
async def test_status_errors_are_not_retried(status: int, error: type[Exception]) -> None:
    server = FakeServer()
    server.json("api.themoviedb.org", "/3/movie/1", {"status_code": 7}, status=status)
    with pytest.raises(error):
        await tmdb(server).get_json(URL)
    assert len(server.seen) == 1


async def test_rate_limit_is_retried_after_the_requested_delay() -> None:
    server = FakeServer()
    answers = iter([json_response({}, 429, {"retry-after": "2"}), json_response({"ok": True})])
    server.route("api.themoviedb.org", "/3/movie/1", lambda _r: next(answers))
    delays: list[float] = []

    async def sleep(seconds: float) -> None:
        delays.append(seconds)

    provider = ProviderHttp(
        "tmdb",
        client(server),
        provider_policy(HOSTS),
        RateLimiter(100, 1.0, sleep=no_sleep),
        sleep=sleep,
    )
    assert await provider.get_json(URL) == {"ok": True}
    assert delays == [2.0]


async def test_rate_limit_gives_up_with_retry_after() -> None:
    server = FakeServer()
    server.route(
        "api.themoviedb.org",
        "/3/movie/1",
        lambda _r: json_response({}, 429, {"retry-after": "999"}),
    )
    with pytest.raises(ProviderRateLimitedError) as caught:
        await tmdb(server).get_json(URL)
    assert caught.value.retry_after == 30.0
    assert len(server.seen) == 3


async def test_server_errors_are_retried_then_raised() -> None:
    server = FakeServer()
    server.route("api.themoviedb.org", "/3/movie/1", lambda _r: httpx.Response(503))
    with pytest.raises(ProviderUnavailableError):
        await tmdb(server, retries=1).get_json(URL)
    assert len(server.seen) == 2


async def test_connection_errors_are_retried() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ReadTimeout("slow", request=request)
        return json_response([1])

    server = FakeServer()
    server.route("api.themoviedb.org", "/3/movie/1", handler)
    assert await tmdb(server).get_json(URL) == [1]


@pytest.mark.parametrize(
    "body",
    [b"<html>not json</html>", b"\xff\xfe", ("[" * 40 + "]" * 40).encode()],
)
async def test_bad_bodies(body: bytes) -> None:
    server = FakeServer()
    server.route("api.themoviedb.org", "/3/movie/1", lambda _r: httpx.Response(200, content=body))
    with pytest.raises(ProviderResponseError):
        await tmdb(server).get_json(URL)


async def test_oversized_bodies_are_cut(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("framehall.metadata.providers.http.MAX_JSON_BYTES", 100)
    server = FakeServer()
    server.route(
        "api.themoviedb.org",
        "/3/movie/1",
        lambda _r: httpx.Response(200, content=b"[" + b"1," * 200 + b"1]"),
    )
    with pytest.raises(ProviderResponseError, match="too large"):
        await tmdb(server).get_json(URL)


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example.org/3/movie/1",
        "http://api.themoviedb.org/3/movie/1",
        "https://api.themoviedb.org:8443/3/movie/1",
        "https://user@api.themoviedb.org/3/movie/1",
    ],
)
async def test_only_allowlisted_https_hosts(url: str) -> None:
    server = FakeServer()
    with pytest.raises(ProviderResponseError, match="refused URL"):
        await tmdb(server).get_json(url)
    assert server.seen == []


async def test_redirects_leaving_the_allowlist_are_refused() -> None:
    server = FakeServer()
    server.route(
        "api.themoviedb.org",
        "/3/movie/1",
        lambda _r: httpx.Response(302, headers={"location": "https://evil.example.org/x"}),
    )
    with pytest.raises(ProviderUnavailableError, match="destination refused"):
        await tmdb(server).get_json(URL)


async def test_private_addresses_are_refused() -> None:
    server = FakeServer()
    resolver = FakeResolver({"api.themoviedb.org": ["10.0.0.5"]})
    provider = ProviderHttp(
        "tmdb",
        client(server, resolver),
        provider_policy(HOSTS),
        RateLimiter(10, 1.0, sleep=no_sleep),
        sleep=no_sleep,
    )
    with pytest.raises(ProviderUnavailableError, match="destination refused"):
        await provider.get_json(URL)
    assert server.seen == []


async def test_images_are_checked_by_content() -> None:
    server = FakeServer()
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 20
    server.route(
        "image.tmdb.org",
        "/t/p/original/a.png",
        lambda _r: httpx.Response(200, content=png, headers={"content-type": "text/html"}),
    )
    server.route(
        "image.tmdb.org",
        "/t/p/original/b.jpg",
        lambda _r: httpx.Response(200, content=b"<svg/>", headers={"content-type": "image/jpeg"}),
    )
    image = await tmdb(server).get_image("https://image.tmdb.org/t/p/original/a.png")
    assert image.content_type == "image/png"
    with pytest.raises(ProviderResponseError, match="not a supported image"):
        await tmdb(server).get_image("https://image.tmdb.org/t/p/original/b.jpg")


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"\xff\xd8\xff\xe0", "image/jpeg"),
        (b"RIFF\0\0\0\0WEBPVP8 ", "image/webp"),
        (b"RIFF\0\0\0\0WAVEfmt ", None),
        (b"GIF89a", None),
        (gzip.compress(b"x"), None),
    ],
)
def test_image_type(data: bytes, expected: str | None) -> None:
    assert image_type(data) == expected


async def test_rate_limiter_waits_for_the_window() -> None:
    now = [0.0]
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)
        now[0] += seconds

    limiter = RateLimiter(2, 10.0, clock=lambda: now[0], sleep=sleep)
    await limiter.acquire()
    now[0] = 1.0
    await limiter.acquire()
    await limiter.acquire()
    assert slept == [9.0]
    await limiter.acquire()
    assert slept == [9.0, 1.0]


def test_rate_limiter_arguments() -> None:
    with pytest.raises(ValueError, match="rate"):
        RateLimiter(0, 1.0)
