"""Egress proxy: every connection a tool opens is checked first (Security finding 2, R8).

The proxy runs for real on the loopback interface. Upstream "internet"
servers are local test servers that the proxy reaches only through an
injected connector, which records every address the proxy connects to.
"""

from __future__ import annotations

import asyncio
import base64
import ipaddress
from collections.abc import AsyncIterator, Awaitable, Callable

import httpx
import pytest
from structlog.testing import capture_logs

from framehall.sources import NetworkRules, NetworkScope, UrlPolicy
from framehall.sources.egress import MAX_HEAD_BYTES, MAX_HEADERS, EgressProxy
from tests.sources.conftest import FakeResolver

POLICY = UrlPolicy(schemes=frozenset({"https", "http"}), ports=frozenset({80, 443}))

type Handler = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]


async def echo(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await reader.read(1024):
        writer.write(data)
        await writer.drain()
    writer.close()


async def http_upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Answers one request with the request head and body it received."""
    head = await reader.readuntil(b"\r\n\r\n")
    length = 0
    for line in head.decode("ascii").split("\r\n"):
        if line.lower().startswith("content-length:"):
            length = int(line.split(":", 1)[1])
    body = await reader.readexactly(length) if length else b""
    payload = head + body
    writer.write(
        b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nConnection: close\r\n"
        + f"Content-Length: {len(payload)}\r\n\r\n".encode("ascii")
        + payload
    )
    await writer.drain()
    writer.close()


class Internet:
    """Upstream servers by (address, port); records every connection attempt."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []
        self.routes: dict[tuple[str, int], tuple[str, int]] = {}
        self.delay = 0.0
        self._servers: list[asyncio.Server] = []

    async def serve(self, address: str, port: int, handler: Handler) -> None:
        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        self._servers.append(server)
        self.routes[(address, port)] = ("127.0.0.1", server.sockets[0].getsockname()[1])

    async def connect(
        self, host: str, port: int
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        self.calls.append((host, port))
        if self.delay:
            await asyncio.sleep(self.delay)
        target = self.routes.get((host, port))
        if target is None:
            raise ConnectionRefusedError
        return await asyncio.open_connection(*target)

    async def close(self) -> None:
        for server in self._servers:
            server.close()
            await server.wait_closed()


@pytest.fixture
async def internet() -> AsyncIterator[Internet]:
    net = Internet()
    await net.serve("93.184.215.14", 443, echo)
    await net.serve("93.184.215.14", 80, http_upstream)
    yield net
    await net.close()


@pytest.fixture
async def proxy(resolver: FakeResolver, internet: Internet) -> AsyncIterator[EgressProxy]:
    async with EgressProxy(POLICY, resolver=resolver, connector=internet.connect) as running:
        yield running


def auth(proxy: EgressProxy) -> str:
    credentials = proxy.url.split("//", 1)[1].split("@", 1)[0]
    return "Basic " + base64.b64encode(credentials.encode()).decode()


async def send(
    proxy: EgressProxy, head: str, *, authorize: bool = True, body: bytes = b""
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter, str]:
    """Send a request head; return the streams and the proxy's status head."""
    assert proxy.port is not None
    reader, writer = await asyncio.open_connection("127.0.0.1", proxy.port)
    lines = head.split("\n")
    if authorize:
        lines.insert(1, f"Proxy-Authorization: {auth(proxy)}")
    writer.write(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body)
    await writer.drain()
    response = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
    return reader, writer, response.decode("latin-1")


async def status_of(proxy: EgressProxy, head: str, *, authorize: bool = True) -> str:
    _, writer, response = await send(proxy, head, authorize=authorize)
    writer.close()
    return response


# Tunnels (CONNECT)


async def test_connect_tunnels_to_the_checked_address(
    proxy: EgressProxy, internet: Internet
) -> None:
    reader, writer, response = await send(proxy, "CONNECT videos.example.com:443 HTTP/1.1")
    assert response.startswith("HTTP/1.1 200 ")
    writer.write(b"ping")
    await writer.drain()
    assert await asyncio.wait_for(reader.readexactly(4), 5) == b"ping"
    writer.close()
    assert internet.calls == [("93.184.215.14", 443)]
    assert proxy.stats.tunnels == 1


async def test_the_next_checked_address_is_tried(
    resolver: FakeResolver, internet: Internet
) -> None:
    internet.routes.pop(("93.184.215.14", 443))
    ipv6 = ipaddress.ip_address("2606:2800:21f:cb07:6820:80da:af6b:8b2c").compressed
    await internet.serve(ipv6, 443, echo)
    async with EgressProxy(POLICY, resolver=resolver, connector=internet.connect) as proxy:
        response = await status_of(proxy, "CONNECT videos.example.com:443 HTTP/1.1")
    assert response.startswith("HTTP/1.1 200 ")
    assert internet.calls == [("93.184.215.14", 443), (ipv6, 443)]


@pytest.mark.parametrize(
    ("target", "reason"),
    [
        ("rebind.example.com:443", "address_not_allowed"),  # one public, one loopback record
        ("metadata.example.com:443", "address_not_allowed"),  # cloud metadata
        ("lan.example.com:443", "address_not_allowed"),  # private network, public scope
        ("mapped.example.com:443", "address_not_allowed"),  # IPv4-mapped private address
        ("zone.example.com:443", "address_not_allowed"),  # link-local with zone
        ("garbage.example.com:443", "address_not_allowed"),
        ("empty.example.com:443", "resolution_failed"),
        ("unknown.example.com:443", "resolution_failed"),
        ("127.0.0.1:443", "address_not_allowed"),
        ("[::1]:443", "address_not_allowed"),
        ("[::ffff:7f00:1]:443", "address_not_allowed"),
        ("169.254.169.254:80", "address_not_allowed"),
        ("2130706433:443", "ambiguous_host"),  # 127.0.0.1 as one number
        ("localhost:443", "internal_host"),
        ("host.docker.internal:443", "internal_host"),
        ("postgres:443", "internal_host"),  # Compose service name
        ("nas.local:443", "internal_host"),
        ("videos.example.com:22", "port_not_allowed"),
        ("videos.example.com:5432", "port_not_allowed"),
    ],
)
async def test_refused_destinations_are_never_connected(
    proxy: EgressProxy, internet: Internet, resolver: FakeResolver, target: str, reason: str
) -> None:
    response = await status_of(proxy, f"CONNECT {target} HTTP/1.1")
    assert response.startswith("HTTP/1.1 403 ")
    assert f"X-Framehall-Refusal: {reason}" in response
    assert internet.calls == []


async def test_the_registry_network_rules_apply(resolver: FakeResolver, internet: Internet) -> None:
    """R8: the proxy uses the rules in the provider's policy, not empty defaults."""
    rules = NetworkRules(own_addresses=frozenset({ipaddress.ip_address("93.184.215.14")}))
    policy = UrlPolicy(schemes=POLICY.schemes, ports=POLICY.ports, network=rules)
    async with EgressProxy(policy, resolver=resolver, connector=internet.connect) as proxy:
        response = await status_of(proxy, "CONNECT videos.example.com:443 HTTP/1.1")
    assert response.startswith("HTTP/1.1 403 ")
    assert internet.calls == []


async def test_local_scope_reaches_only_listed_networks(
    resolver: FakeResolver, internet: Internet
) -> None:
    await internet.serve("192.168.1.20", 443, echo)
    resolver.answers["service.example.com"] = ["172.18.0.5"]
    rules = NetworkRules(
        local_networks=frozenset(
            {ipaddress.ip_network("192.168.1.0/24"), ipaddress.ip_network("172.16.0.0/12")}
        ),
        connected_networks=frozenset({ipaddress.ip_network("172.18.0.0/16")}),
    )
    policy = UrlPolicy(
        schemes=POLICY.schemes,
        ports=POLICY.ports,
        network_scope=NetworkScope.LOCAL,
        network=rules,
    )
    async with EgressProxy(policy, resolver=resolver, connector=internet.connect) as proxy:
        lan = await status_of(proxy, "CONNECT lan.example.com:443 HTTP/1.1")
        service_network = await status_of(proxy, "CONNECT service.example.com:443 HTTP/1.1")
    assert lan.startswith("HTTP/1.1 200 ")
    assert service_network.startswith("HTTP/1.1 403 ")
    assert internet.calls == [("192.168.1.20", 443)]


# Plain HTTP forwarding


async def test_http_requests_are_forwarded_in_origin_form(
    proxy: EgressProxy, internet: Internet
) -> None:
    reader, writer, response = await send(
        proxy,
        "GET http://videos.example.com/a.mp4?x=1 HTTP/1.1\n"
        "Host: evil.internal\n"
        "Proxy-Connection: keep-alive\n"
        "Connection: keep-alive, X-Hop\n"
        "X-Hop: 1\n"
        "Accept: */*",
    )
    assert response.startswith("HTTP/1.1 200 OK")
    body = (await asyncio.wait_for(reader.read(), 5)).decode("ascii")
    writer.close()
    lines = body.split("\r\n")
    assert lines[0] == "GET /a.mp4?x=1 HTTP/1.1"
    assert "Host: videos.example.com" in lines
    assert "Accept: */*" in lines
    assert "Connection: close" in lines
    assert not any(
        line.lower().startswith(("proxy-", "x-hop", "host: evil", "connection: keep"))
        for line in lines
    )
    assert internet.calls == [("93.184.215.14", 80)]
    assert proxy.stats.forwarded == 1


async def test_request_bodies_are_forwarded(proxy: EgressProxy) -> None:
    reader, writer, response = await send(
        proxy,
        "POST http://videos.example.com/api HTTP/1.1\nContent-Length: 5",
        body=b"hello",
    )
    assert response.startswith("HTTP/1.1 200 OK")
    assert (await asyncio.wait_for(reader.read(), 5)).endswith(b"\r\n\r\nhello")
    writer.close()


async def test_a_standard_client_works_through_the_proxy(proxy: EgressProxy) -> None:
    async with httpx.AsyncClient(proxy=proxy.url, trust_env=False) as client:
        response = await client.get("http://videos.example.com/page")
    assert response.status_code == 200
    assert response.text.startswith("GET /page HTTP/1.1\r\n")
    assert "proxy-authorization" not in response.text.lower()


async def test_a_standard_client_sees_refusals(proxy: EgressProxy, internet: Internet) -> None:
    async with httpx.AsyncClient(proxy=proxy.url, trust_env=False) as client:
        response = await client.get("http://metadata.example.com/latest/meta-data/")
    assert response.status_code == 403
    assert internet.calls == []


@pytest.mark.parametrize(
    "head",
    [
        "GET /relative HTTP/1.1",  # not a proxy request
        "GET https://videos.example.com/ HTTP/1.1",  # HTTPS goes through CONNECT
        "GET ftp://videos.example.com/ HTTP/1.1",
        "CONNECT videos.example.com HTTP/1.1",  # port missing
        "CONNECT videos.example.com:+443 HTTP/1.1",
        "CONNECT user@videos.example.com:443 HTTP/1.1",
        "CONNECT videos.example.com:443/path HTTP/1.1",
        "CONNECT ::1:443 HTTP/1.1",
        "CONNECT videos.example.com:443 HTTP/2.0",
        "CONNECT  videos.example.com:443 HTTP/1.1",
        "CONNECT videos.example.com:443 HTTP/1.1\n folded: header",
        "CONNECT videos.example.com:443 HTTP/1.1\nBad Header: x",
        "CONNECT videos.example.com:443 HTTP/1.1\nX: a\x01b",
        "CONNECT vidéos.example.com:443 HTTP/1.1",
    ],
)
async def test_malformed_requests_are_refused(
    proxy: EgressProxy, internet: Internet, head: str
) -> None:
    response = await status_of(proxy, head)
    assert response.startswith("HTTP/1.1 400 ")
    assert internet.calls == []


@pytest.mark.parametrize("method", ["DELETE", "PUT", "TRACE", "OPTIONS", "PATCH"])
async def test_only_some_methods_are_forwarded(
    proxy: EgressProxy, internet: Internet, method: str
) -> None:
    response = await status_of(proxy, f"{method} http://videos.example.com/ HTTP/1.1")
    assert response.startswith("HTTP/1.1 405 ")
    assert internet.calls == []


# Access and limits


async def test_the_password_is_required(proxy: EgressProxy, internet: Internet) -> None:
    missing = await status_of(proxy, "CONNECT videos.example.com:443 HTTP/1.1", authorize=False)
    wrong = await status_of(
        proxy,
        "CONNECT videos.example.com:443 HTTP/1.1\nProxy-Authorization: Basic ZnJhbWVoYWxsOng=",
        authorize=False,
    )
    for response in (missing, wrong):
        assert response.startswith("HTTP/1.1 407 ")
        assert 'Proxy-Authenticate: Basic realm="framehall"' in response
    assert internet.calls == []


async def test_proxy_listens_on_loopback_with_a_random_password(
    resolver: FakeResolver,
) -> None:
    first = EgressProxy(POLICY, resolver=resolver)
    with pytest.raises(RuntimeError):
        _ = first.url
    async with first, EgressProxy(POLICY, resolver=resolver) as second:
        assert first.url.startswith("http://framehall:")
        assert first.url.endswith(f"@127.0.0.1:{first.port}")
        assert first.url.split("@")[0] != second.url.split("@")[0]
        assert first._server is not None
        assert {sock.getsockname()[0] for sock in first._server.sockets} == {"127.0.0.1"}
    assert first.port is None


async def test_oversized_request_heads_are_refused(proxy: EgressProxy) -> None:
    padding = "X-Pad: " + "a" * (MAX_HEAD_BYTES + 100)
    many = "\n".join(f"X-{index}: 1" for index in range(MAX_HEADERS + 1))
    for head in (f"CONNECT videos.example.com:443 HTTP/1.1\n{padding}", f"GET x HTTP/1.1\n{many}"):
        response = await status_of(proxy, head)
        assert response.startswith("HTTP/1.1 431 ")


async def test_slow_request_heads_time_out(resolver: FakeResolver, internet: Internet) -> None:
    async with EgressProxy(
        POLICY, resolver=resolver, connector=internet.connect, head_timeout=0.2
    ) as proxy:
        assert proxy.port is not None
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy.port)
        writer.write(b"CONNECT videos.example.com:443 HTTP/1.1\r\n")
        await writer.drain()
        response = await asyncio.wait_for(reader.read(), 5)
        writer.close()
    assert response.startswith(b"HTTP/1.1 408 ")


async def test_unreachable_and_slow_upstreams(resolver: FakeResolver, internet: Internet) -> None:
    resolver.answers["down.example.com"] = ["93.184.215.99"]
    async with EgressProxy(
        POLICY, resolver=resolver, connector=internet.connect, connect_timeout=0.2
    ) as proxy:
        unreachable = await status_of(proxy, "CONNECT down.example.com:443 HTTP/1.1")
        internet.delay = 1.0
        slow = await status_of(proxy, "CONNECT videos.example.com:443 HTTP/1.1")
    assert unreachable.startswith("HTTP/1.1 502 ")
    assert slow.startswith("HTTP/1.1 504 ")


async def test_connections_are_limited(resolver: FakeResolver, internet: Internet) -> None:
    async with EgressProxy(
        POLICY, resolver=resolver, connector=internet.connect, max_connections=1
    ) as proxy:
        _, first, opened = await send(proxy, "CONNECT videos.example.com:443 HTTP/1.1")
        busy = await status_of(proxy, "CONNECT videos.example.com:443 HTTP/1.1")
        first.close()
    assert opened.startswith("HTTP/1.1 200 ")
    assert busy.startswith("HTTP/1.1 503 ")


async def test_idle_tunnels_are_closed(resolver: FakeResolver, internet: Internet) -> None:
    async with EgressProxy(
        POLICY, resolver=resolver, connector=internet.connect, idle_timeout=0.3
    ) as proxy:
        reader, writer, response = await send(proxy, "CONNECT videos.example.com:443 HTTP/1.1")
        assert response.startswith("HTTP/1.1 200 ")
        assert await asyncio.wait_for(reader.read(), 5) == b""
        writer.close()


async def test_close_ends_open_tunnels(resolver: FakeResolver, internet: Internet) -> None:
    proxy = EgressProxy(POLICY, resolver=resolver, connector=internet.connect)
    await proxy.start()
    reader, writer, _ = await send(proxy, "CONNECT videos.example.com:443 HTTP/1.1")
    await asyncio.wait_for(proxy.close(), 5)
    assert await asyncio.wait_for(reader.read(), 5) == b""
    writer.close()


async def test_refusals_are_logged_without_host_or_secret(proxy: EgressProxy) -> None:
    with capture_logs() as logs:
        await status_of(proxy, "CONNECT metadata.example.com:443 HTTP/1.1")
    events = [entry for entry in logs if entry["event"] == "source_egress_refused"]
    assert events == [
        {
            "event": "source_egress_refused",
            "reason": "destination_not_allowed",
            "detail": "address_not_allowed",
            "log_level": "info",
        }
    ]
    assert "metadata" not in repr(logs)
    assert proxy.url.split("@")[0].split(":")[-1] not in repr(logs)
