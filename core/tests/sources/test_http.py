"""The HTTP client connects only to checked addresses and re-checks redirects."""

from __future__ import annotations

import httpx
import pytest

from framehall.sources import UrlPolicy, UrlRejectedError, UrlRejection, validate_url
from framehall.sources.http import FetchError, FetchFailure, SafeHttpClient
from framehall.sources.urls import MAX_REDIRECTS
from tests.sources.conftest import FakeResolver
from tests.sources.fake_http import FakeServer, media_file, redirect

POLICY = UrlPolicy(schemes=frozenset({"https", "http"}), ports=frozenset({80, 443}))


@pytest.fixture
def server() -> FakeServer:
    return FakeServer()


def client(server: FakeServer, resolver: FakeResolver) -> SafeHttpClient:
    return SafeHttpClient(resolver=resolver, transport=server.transport)


async def test_request_is_pinned_to_the_checked_address(
    server: FakeServer, resolver: FakeResolver
) -> None:
    server.route("videos.example.com", "/a.mp4", media_file(b"data"))
    url = validate_url("https://videos.example.com/a.mp4?x=1", POLICY)
    async with (
        client(server, resolver) as http,
        http.stream("GET", url, POLICY) as response,
    ):
        assert response.status_code == 200
        body = b"".join([chunk async for chunk in response.iter_bytes(max_bytes=100)])
    assert body == b"data"
    (seen,) = server.seen
    assert seen.address == "93.184.215.14"  # connected to the IP that was checked
    assert seen.host == "videos.example.com"  # original host for virtual hosting
    assert seen.sni == "videos.example.com"  # and for TLS certificate checks
    assert seen.path == "/a.mp4?x=1"


async def test_ipv6_and_non_default_port_host_header(resolver: FakeResolver) -> None:
    server = FakeServer()
    server.route("[2606:2800:21f:cb07::1]:8080", "/a.mp4", media_file(b"x"))
    policy = UrlPolicy(schemes=frozenset({"http"}), ports=None)
    url = validate_url("http://[2606:2800:21f:cb07::1]:8080/a.mp4", policy)
    async with client(server, resolver) as http, http.stream("GET", url, policy) as response:
        assert response.status_code == 200
    assert server.seen[0].sni is None


async def test_redirects_are_followed_and_rechecked(
    server: FakeServer, resolver: FakeResolver
) -> None:
    server.route("videos.example.com", "/start", redirect("https://media.example.org/file.mp4"))
    server.route("media.example.org", "/file.mp4", media_file(b"ok"))
    url = validate_url("https://videos.example.com/start", POLICY)
    async with client(server, resolver) as http, http.stream("GET", url, POLICY) as response:
        assert response.url.host == "media.example.org"
    assert [seen.address for seen in server.seen] == ["93.184.215.14", "93.184.215.15"]


@pytest.mark.parametrize(
    ("location", "reason"),
    [
        ("http://127.0.0.1/admin", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("https://metadata.example.com/latest", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("https://rebind.example.com/", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://videos.example.com/downgrade", UrlRejection.INSECURE_REDIRECT),
        ("https://host.docker.internal/", UrlRejection.INTERNAL_HOST),
        ("https://media.example.org:2375/", UrlRejection.PORT_NOT_ALLOWED),
        ("file:///etc/passwd", UrlRejection.SCHEME_NOT_ALLOWED),
    ],
)
async def test_unsafe_redirects_never_connect(
    server: FakeServer, resolver: FakeResolver, location: str, reason: UrlRejection
) -> None:
    server.route("videos.example.com", "/start", redirect(location))
    url = validate_url("https://videos.example.com/start", POLICY)
    with pytest.raises(UrlRejectedError) as caught:
        async with client(server, resolver) as http, http.stream("GET", url, POLICY):
            pass
    assert caught.value.reason is reason
    assert [seen.host for seen in server.seen] == ["videos.example.com"]


async def test_redirect_loop_is_cut(server: FakeServer, resolver: FakeResolver) -> None:
    server.route("videos.example.com", "/loop", redirect("/loop"))
    url = validate_url("https://videos.example.com/loop", POLICY)
    with pytest.raises(UrlRejectedError) as caught:
        async with client(server, resolver) as http, http.stream("GET", url, POLICY):
            pass
    assert caught.value.reason is UrlRejection.TOO_MANY_REDIRECTS
    assert len(server.seen) == MAX_REDIRECTS + 1  # the first request plus 5 redirects


async def test_body_limit(server: FakeServer, resolver: FakeResolver) -> None:
    server.route("videos.example.com", "/big.mp4", media_file(b"x" * 1000))
    url = validate_url("https://videos.example.com/big.mp4", POLICY)
    async with client(server, resolver) as http, http.stream("GET", url, POLICY) as response:
        chunks = response.iter_bytes(max_bytes=100)
        with pytest.raises(FetchError) as caught:
            async for _ in chunks:
                pass
    assert caught.value.failure is FetchFailure.TOO_LARGE


async def test_connection_errors_try_the_next_address(resolver: FakeResolver) -> None:
    attempts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(request.url.host)
        if request.url.host == "93.184.215.14":
            raise httpx.ConnectError("refused")
        return httpx.Response(200, headers={"content-type": "video/mp4"}, content=b"v6")

    url = validate_url("https://videos.example.com/a.mp4", POLICY)
    transport = httpx.MockTransport(handler)
    async with (
        SafeHttpClient(resolver=resolver, transport=transport) as http,
        http.stream("GET", url, POLICY) as response,
    ):
        assert response.status_code == 200
    assert attempts == ["93.184.215.14", "2606:2800:21f:cb07:6820:80da:af6b:8b2c"]


async def test_all_addresses_failing_is_a_fetch_error(resolver: FakeResolver) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    url = validate_url("https://videos.example.com/a.mp4", POLICY)
    with pytest.raises(FetchError) as caught:
        async with (
            SafeHttpClient(resolver=resolver, transport=httpx.MockTransport(handler)) as http,
            http.stream("GET", url, POLICY),
        ):
            pass
    assert caught.value.failure is FetchFailure.CONNECTION
    assert "videos.example.com" not in str(caught.value)


async def test_only_get_and_head(server: FakeServer, resolver: FakeResolver) -> None:
    url = validate_url("https://videos.example.com/a.mp4", POLICY)
    with pytest.raises(ValueError, match="GET and HEAD"):
        async with client(server, resolver) as http, http.stream("POST", url, POLICY):
            pass
