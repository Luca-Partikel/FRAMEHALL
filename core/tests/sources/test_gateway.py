"""Egress gateway: the downloader's only way to the internet (security review DL-2).

The gateway and the downloader's loopback proxy run for real on the loopback
interface. Upstream "internet" servers are local test servers that the
gateway reaches only through an injected connector, which records every
address it connects to. The downloader side gets a resolver that knows no
names, to show that only the gateway resolves.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from framehall.sources import (
    NetworkRules,
    ProviderContext,
    ProviderRegistry,
    UrlPolicy,
    UrlRejectedError,
    UrlRejection,
    validate_url,
)
from framehall.sources.downloads.retry import classify
from framehall.sources.egress import (
    MAX_HEALTH_CHECKS,
    EgressProxy,
    EgressStats,
    GatewayAddress,
)
from framehall.sources.gateway import (
    check,
    create_gateway,
    gateway_policy,
    gateway_rules,
    main,
    parse_clients,
)
from framehall.sources.http import FetchError, FetchFailure, SafeHttpClient
from framehall.sources.providers import BUILTIN_PROVIDERS, DirectUrlProvider
from framehall.sources.providers.youtube import YouTubeConfig, YouTubeProvider
from framehall.sources.providers.youtube.runner import DownloadResult, RunnerSettings
from framehall.sources.settings import SourcesSettings
from tests.sources.conftest import FakeResolver
from tests.sources.fake_internet import Internet, echo, http_files, http_upstream
from tests.sources.test_egress import auth, send, status_of
from tests.sources.youtube_data import VIDEO_ID, video

LOOPBACK_CLIENTS = (ipaddress.ip_network("127.0.0.0/8"), ipaddress.ip_network("::1/128"))
BODY = bytes(range(256)) * 8
POLICY = UrlPolicy(schemes=frozenset({"https", "http"}), ports=frozenset({80, 443, 8080}))


@pytest.fixture
async def internet() -> AsyncIterator[Internet]:
    net = Internet()
    await net.serve("93.184.215.14", 443, echo)
    await net.serve("93.184.215.14", 80, http_upstream)
    yield net
    await net.close()


@pytest.fixture
async def gateway(resolver: FakeResolver, internet: Internet) -> AsyncIterator[EgressProxy]:
    resolver.answers["mapped-public.example.com"] = ["::ffff:93.184.215.14"]
    resolver.answers["cgnat.example.com"] = ["100.64.0.7"]
    resolver.answers["ula.example.com"] = ["fd12:3456:789a::1"]
    resolver.answers["multicast.example.com"] = ["224.0.0.251"]
    resolver.answers["docs.example.com"] = ["192.0.2.10"]
    async with create_gateway(
        listen=GatewayAddress("127.0.0.1", 0),
        clients=LOOPBACK_CLIENTS,
        rules=NetworkRules(),
        resolver=resolver,
        connector=internet.connect,
    ) as running:
        yield running


def address_of(gateway: EgressProxy) -> GatewayAddress:
    assert gateway.port is not None
    return GatewayAddress("127.0.0.1", gateway.port)


async def plain(gateway: EgressProxy, head: str) -> str:
    """A request without a password; returns the gateway's status head."""
    assert gateway.port is not None
    reader, writer = await asyncio.open_connection("127.0.0.1", gateway.port)
    writer.write(("\r\n".join(head.split("\n")) + "\r\n\r\n").encode("latin-1"))
    await writer.drain()
    response = await asyncio.wait_for(reader.read(), 5)
    writer.close()
    return response.decode("latin-1")


# The gateway on its own


async def test_the_gateway_tunnels_to_public_addresses_without_a_password(
    gateway: EgressProxy, internet: Internet
) -> None:
    assert gateway.port is not None
    reader, writer = await asyncio.open_connection("127.0.0.1", gateway.port)
    writer.write(b"CONNECT videos.example.com:443 HTTP/1.1\r\nHost: x\r\n\r\n")
    await writer.drain()
    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
    assert head.startswith(b"HTTP/1.1 200 ")
    writer.write(b"ping")
    await writer.drain()
    assert await asyncio.wait_for(reader.readexactly(4), 5) == b"ping"
    writer.close()
    assert internet.calls == [("93.184.215.14", 443)]
    assert gateway.url == f"http://127.0.0.1:{gateway.port}"


async def test_the_gateway_forwards_plain_http(gateway: EgressProxy, internet: Internet) -> None:
    response = await plain(gateway, "GET http://videos.example.com/page HTTP/1.1\nHost: x")
    assert response.startswith("HTTP/1.1 200 ")
    assert "GET /page HTTP/1.1\r\n" in response
    assert internet.calls == [("93.184.215.14", 80)]


@pytest.mark.parametrize(
    ("target", "reason"),
    [
        ("rebind.example.com:443", "address_not_allowed"),
        ("metadata.example.com:443", "address_not_allowed"),
        ("lan.example.com:443", "address_not_allowed"),
        ("mapped.example.com:443", "address_not_allowed"),
        ("mapped-public.example.com:443", "address_not_allowed"),  # any IPv4-mapped address
        ("zone.example.com:443", "address_not_allowed"),
        ("cgnat.example.com:443", "address_not_allowed"),
        ("ula.example.com:443", "address_not_allowed"),
        ("multicast.example.com:443", "address_not_allowed"),
        ("docs.example.com:443", "address_not_allowed"),
        ("127.0.0.1:443", "address_not_allowed"),
        ("[::1]:443", "address_not_allowed"),
        ("[::ffff:5db8:d70e]:443", "address_not_allowed"),  # 93.184.215.14, mapped
        ("10.0.0.1:80", "address_not_allowed"),
        ("172.18.0.1:443", "address_not_allowed"),  # the Docker gateway, the host
        ("unknown.example.com:443", "resolution_failed"),
        ("postgres:443", "internal_host"),
        ("host.docker.internal:443", "internal_host"),
        ("videos.example.com:22", "port_not_allowed"),
        ("videos.example.com:8080", "port_not_allowed"),
    ],
)
async def test_the_gateway_refuses_everything_but_public_web_addresses(
    gateway: EgressProxy, internet: Internet, target: str, reason: str
) -> None:
    response = await plain(gateway, f"CONNECT {target} HTTP/1.1\nHost: x")
    assert response.startswith("HTTP/1.1 403 ")
    assert f"X-Framehall-Refusal: {reason}" in response
    assert internet.calls == []


async def test_the_gateways_own_networks_and_routers_are_refused(
    resolver: FakeResolver, internet: Internet, tmp_path: Path
) -> None:
    """Own addresses, attached networks and routers, even when they are public."""
    (tmp_path / "route").write_text(
        "Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n"
        "eth0\t00000000\t01D7B85D\t0003\t0\t0\t0\t00000000\t0\t0\t0\n"  # via 93.184.215.1
        "eth0\t00D7B85D\t00000000\t0001\t0\t0\t0\t00FFFFFF\t0\t0\t0\n"  # 93.184.215.0/24
    )
    rules = gateway_rules(proc_net=tmp_path)
    assert ipaddress.ip_address("93.184.215.1") in rules.own_addresses
    assert ipaddress.ip_network("93.184.215.0/24") in rules.connected_networks
    resolver.answers["router.example.com"] = ["93.184.215.1"]
    async with create_gateway(
        listen=GatewayAddress("127.0.0.1", 0),
        clients=LOOPBACK_CLIENTS,
        rules=rules,
        resolver=resolver,
        connector=internet.connect,
    ) as gateway:
        neighbour = await plain(gateway, "CONNECT videos.example.com:443 HTTP/1.1\nHost: x")
        router = await plain(gateway, "CONNECT router.example.com:443 HTTP/1.1\nHost: x")
    assert neighbour.startswith("HTTP/1.1 403 ")
    assert router.startswith("HTTP/1.1 403 ")
    assert internet.calls == []


async def test_only_listed_clients_are_served(resolver: FakeResolver, internet: Internet) -> None:
    async with create_gateway(
        listen=GatewayAddress("127.0.0.1", 0),
        clients=(ipaddress.ip_network("10.9.0.0/24"),),
        rules=NetworkRules(),
        resolver=resolver,
        connector=internet.connect,
    ) as gateway:
        response = await plain(gateway, "CONNECT videos.example.com:443 HTTP/1.1\nHost: x")
        health = await plain(gateway, "GET /healthz HTTP/1.1\nHost: gateway")
    assert response.startswith("HTTP/1.1 403 ")
    assert "X-Framehall-Refusal: client_not_allowed" in response
    assert internet.calls == []
    # The container's own health check asks over loopback.
    assert health.startswith("HTTP/1.1 200 ")
    assert health.endswith("\r\n\r\nok\n")


type Peers = dict[int, ipaddress.IPv4Address | ipaddress.IPv6Address]


def pretend_peers(gateway: EgressProxy, monkeypatch: pytest.MonkeyPatch) -> Peers:
    """Every test peer is on loopback: let the gateway see some by another address.

    Keyed by the client's port; connections made with ``connect_as``.
    """
    peers: Peers = {}
    real = gateway._peer

    def peer(writer: asyncio.StreamWriter) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
        return peers.get(writer.get_extra_info("peername")[1]) or real(writer)

    monkeypatch.setattr(gateway, "_peer", peer)
    return peers


async def connect_as(
    gateway: EgressProxy, peers: Peers, address: str | None = None
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    assert gateway.port is not None
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    if address is not None:
        peers[sock.getsockname()[1]] = ipaddress.ip_address(address)
    sock.setblocking(False)
    await asyncio.get_running_loop().sock_connect(sock, ("127.0.0.1", gateway.port))
    return await asyncio.open_connection(sock=sock)


async def closed_without_reply(reader: asyncio.StreamReader) -> bool:
    try:
        return await asyncio.wait_for(reader.read(), 5) == b""
    except ConnectionResetError:  # the gateway closed with our request unread
        return True


async def test_outsiders_are_dropped_unread_and_hold_no_client_slot(
    resolver: FakeResolver, internet: Internet, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GW-1: peers outside the client networks cannot use up the clients' slots."""
    async with create_gateway(
        listen=GatewayAddress("127.0.0.1", 0),
        clients=(ipaddress.ip_network("10.9.0.0/24"),),
        rules=NetworkRules(),
        resolver=resolver,
        connector=internet.connect,
        max_connections=1,
    ) as gateway:
        peers = pretend_peers(gateway, monkeypatch)
        outsiders = [await connect_as(gateway, peers, "192.0.2.7") for _ in range(4)]
        for _, writer in outsiders:
            writer.write(b"CONNECT videos.example.com:443 HTTP/1.1\r\n")  # never finished
            await writer.drain()
        reader, writer = await connect_as(gateway, peers, "10.9.0.5")
        writer.write(b"CONNECT videos.example.com:443 HTTP/1.1\r\nHost: x\r\n\r\n")
        await writer.drain()
        answer = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
        writer.close()
        for outsider, _ in outsiders:
            assert await closed_without_reply(outsider)
        for _, outsider_writer in outsiders:
            outsider_writer.close()
    assert answer.startswith(b"HTTP/1.1 200 ")
    assert internet.calls == [("93.184.215.14", 443)]
    assert gateway.stats.refused == 4
    assert gateway.stats.last_refusal == "client_not_allowed"


async def test_health_checks_from_loopback_are_limited(
    resolver: FakeResolver, internet: Internet, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with create_gateway(
        listen=GatewayAddress("127.0.0.1", 0),
        clients=(ipaddress.ip_network("10.9.0.0/24"),),
        rules=NetworkRules(),
        resolver=resolver,
        connector=internet.connect,
        max_connections=1,
    ) as gateway:
        peers = pretend_peers(gateway, monkeypatch)
        slow = [await connect_as(gateway, peers) for _ in range(MAX_HEALTH_CHECKS)]
        for _, writer in slow:
            writer.write(b"GET /healthz HTTP/1.1\r\n")  # never finished
            await writer.drain()
        await asyncio.sleep(0.1)
        extra_reader, extra_writer = await connect_as(gateway, peers)
        extra_writer.write(b"GET /healthz HTTP/1.1\r\nHost: x\r\n\r\n")
        await extra_writer.drain()
        dropped = await closed_without_reply(extra_reader)
        extra_writer.close()
        reader, writer = await connect_as(gateway, peers, "10.9.0.5")
        writer.write(b"CONNECT videos.example.com:443 HTTP/1.1\r\nHost: x\r\n\r\n")
        await writer.drain()
        answer = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
        writer.close()
        for _, slow_writer in slow:
            slow_writer.close()
    assert dropped
    assert answer.startswith(b"HTTP/1.1 200 ")


async def test_the_downloaders_proxy_has_no_health_path(
    resolver: FakeResolver, internet: Internet
) -> None:
    async with EgressProxy(POLICY, resolver=resolver, connector=internet.connect) as proxy:
        response = await status_of(proxy, "GET /healthz HTTP/1.1", authorize=False)
    assert response.startswith("HTTP/1.1 407 ")


async def test_the_health_check_command(gateway: EgressProxy) -> None:
    assert gateway.port is not None
    # The service listens on every interface; the check asks over loopback.
    assert await check(GatewayAddress.parse(f"0.0.0.0:{gateway.port}"))
    assert await check(GatewayAddress("172.30.10.2", gateway.port))
    assert not await check(GatewayAddress("172.30.10.2", 1))


def test_the_gateway_policy_is_public_web_only() -> None:
    policy = gateway_policy(NetworkRules())
    assert policy.schemes == {"http", "https"}
    assert policy.ports == frozenset({80, 443})
    assert policy.network_scope.value == "public"
    assert policy.hosts == frozenset()


# Configuration


def test_client_networks() -> None:
    assert parse_clients("172.30.10.0/24, fd00:30::/64") == (
        ipaddress.ip_network("172.30.10.0/24"),
        ipaddress.ip_network("fd00:30::/64"),
    )
    for wrong in ("", ",", "0.0.0.0/0", "::/0", "172.30.10.1/24", "gateway", "10.0.0.0/33"):
        with pytest.raises(ValueError, match=r".+"):
            parse_clients(wrong)
    with pytest.raises(ValueError, match="1 to 16"):
        parse_clients(",".join(f"10.{n}.0.0/16" for n in range(17)))


def test_a_gateway_needs_clients() -> None:
    with pytest.raises(ValueError, match="client network"):
        create_gateway(listen=GatewayAddress("127.0.0.1", 0), clients=(), rules=NetworkRules())


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("gateway:3128", GatewayAddress("gateway", 3128)),
        ("framehall-egress-gateway:80", GatewayAddress("framehall-egress-gateway", 80)),
        ("172.30.10.2:3128", GatewayAddress("172.30.10.2", 3128)),
        ("[fd00:30::2]:3128", GatewayAddress("fd00:30::2", 3128)),
    ],
)
def test_gateway_addresses(text: str, expected: GatewayAddress) -> None:
    assert GatewayAddress.parse(text) == expected
    assert GatewayAddress.parse(str(expected)) == expected


@pytest.mark.parametrize(
    "text",
    ["gateway", ":3128", "gateway:", "gateway:0", "gateway:65536", "gateway:+80", "gate way:80"],
)
def test_wrong_gateway_addresses(text: str) -> None:
    with pytest.raises(ValueError, match="host:port"):
        GatewayAddress.parse(text)


def test_the_downloader_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FRAMEHALL_SOURCES_EGRESS_GATEWAY", "egress-gateway:3128")
    assert SourcesSettings().egress_gateway == GatewayAddress("egress-gateway", 3128)
    monkeypatch.setenv("FRAMEHALL_SOURCES_EGRESS_GATEWAY", "")
    assert SourcesSettings().egress_gateway is None
    monkeypatch.setenv("FRAMEHALL_SOURCES_EGRESS_GATEWAY", "egress-gateway")
    with pytest.raises(ValueError, match="host:port"):
        SourcesSettings()


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--listen", "0.0.0.0:3128"], "--clients is required"),
        (["--clients", "0.0.0.0/0"], "whole address space"),
        (["--clients", "10.0.0.0/24", "--listen", "3128"], "host:port"),
        (["--clients", "10.0.0.0/24", "--max-connections", "0"], "1 to 4096"),
    ],
)
def test_the_command_refuses_wrong_arguments(
    argv: list[str],
    message: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("FRAMEHALL_GATEWAY_CLIENTS", raising=False)
    with pytest.raises(SystemExit) as stopped:
        main(argv)
    assert stopped.value.code == 2
    assert message in capsys.readouterr().err


def test_the_command_check_fails_when_nothing_listens() -> None:
    assert main(["--check", "--listen", "127.0.0.1:1"]) == 1


# The downloader through the gateway


async def test_the_downloaders_proxy_tunnels_through_the_gateway(
    gateway: EgressProxy, internet: Internet
) -> None:
    no_dns = FakeResolver()
    async with EgressProxy(POLICY, resolver=no_dns, upstream=address_of(gateway)) as proxy:
        reader, writer, response = await send(proxy, "CONNECT videos.example.com:443 HTTP/1.1")
        assert response.startswith("HTTP/1.1 200 ")
        writer.write(b"ping")
        await writer.drain()
        assert await asyncio.wait_for(reader.readexactly(4), 5) == b"ping"
        writer.close()
        _, forwarded, page = await send(proxy, "GET http://videos.example.com/page HTTP/1.1")
        forwarded.close()
    assert page.startswith("HTTP/1.1 200 ")
    assert internet.calls == [("93.184.215.14", 443), ("93.184.215.14", 80)]
    assert no_dns.queries == []
    assert gateway.stats.tunnels == 2


async def test_gateway_refusals_reach_the_tool_with_their_reason(
    gateway: EgressProxy, internet: Internet
) -> None:
    async with EgressProxy(POLICY, resolver=FakeResolver(), upstream=address_of(gateway)) as proxy:
        response = await status_of(proxy, "CONNECT lan.example.com:443 HTTP/1.1")
    assert response.startswith("HTTP/1.1 403 ")
    assert "X-Framehall-Refusal: address_not_allowed" in response
    assert internet.calls == []


async def test_literal_addresses_are_refused_before_the_gateway(
    gateway: EgressProxy, internet: Internet
) -> None:
    async with EgressProxy(POLICY, resolver=FakeResolver(), upstream=address_of(gateway)) as proxy:
        response = await status_of(proxy, "CONNECT 169.254.169.254:443 HTTP/1.1")
    assert response.startswith("HTTP/1.1 403 ")
    assert "X-Framehall-Refusal: address_not_allowed" in response
    assert gateway.stats == EgressStats()  # never asked


async def test_an_unreachable_gateway(resolver: FakeResolver) -> None:
    async with EgressProxy(
        POLICY, resolver=resolver, upstream=GatewayAddress("127.0.0.1", 1)
    ) as proxy:
        response = await status_of(proxy, "CONNECT videos.example.com:443 HTTP/1.1")
    assert response.startswith("HTTP/1.1 502 ")
    assert "X-Framehall-Refusal: upstream_unreachable" in response


async def test_the_http_client_goes_through_the_gateway(
    gateway: EgressProxy, internet: Internet
) -> None:
    internet.routes.pop(("93.184.215.14", 80))
    await internet.serve("93.184.215.14", 80, http_files({"/film.mp4": ("video/mp4", BODY)}))
    no_dns = FakeResolver()
    url = validate_url("http://videos.example.com/film.mp4", POLICY)
    async with (
        SafeHttpClient(resolver=no_dns, gateway=address_of(gateway)) as client,
        client.stream("GET", url, POLICY) as response,
    ):
        assert response.status_code == 200
        body = b"".join([chunk async for chunk in response.iter_bytes(max_bytes=len(BODY))])
    assert body == BODY
    assert no_dns.queries == []
    assert internet.calls == [("93.184.215.14", 80)]


@pytest.mark.parametrize(
    "raw", ["https://lan.example.com/film.mp4", "http://metadata.example.com/latest/"]
)
async def test_the_http_client_reports_gateway_refusals(
    gateway: EgressProxy, internet: Internet, raw: str
) -> None:
    async with SafeHttpClient(resolver=FakeResolver(), gateway=address_of(gateway)) as client:
        with pytest.raises(FetchError) as refused:
            async with client.stream("GET", validate_url(raw, POLICY), POLICY):
                pass
    assert refused.value.failure is FetchFailure.REFUSED
    assert classify(refused.value).retryable is False
    assert internet.calls == []


async def test_the_http_client_refuses_other_ports_before_the_gateway(
    gateway: EgressProxy,
) -> None:
    """A provider may allow more ports (direct URL ``extra_ports``); the gateway never does."""
    url = validate_url("http://videos.example.com:8080/film.mp4", POLICY)
    async with SafeHttpClient(resolver=FakeResolver(), gateway=address_of(gateway)) as client:
        with pytest.raises(UrlRejectedError) as rejected:
            async with client.stream("GET", url, POLICY):
                pass
    assert rejected.value.reason is UrlRejection.PORT_NOT_ALLOWED
    assert gateway.stats == EgressStats()


async def test_the_http_client_without_a_gateway() -> None:
    async with SafeHttpClient(gateway=GatewayAddress("127.0.0.1", 1)) as client:
        with pytest.raises(FetchError) as failed:
            async with client.stream(
                "GET", validate_url("https://videos.example.com/", POLICY), POLICY
            ):
                pass
    assert failed.value.failure is FetchFailure.CONNECTION
    assert classify(failed.value).retryable is True


async def test_providers_use_the_gateway_from_the_registry(
    gateway: EgressProxy, internet: Internet
) -> None:
    internet.routes.pop(("93.184.215.14", 80))
    await internet.serve("93.184.215.14", 80, http_files({"/films/Heat.mp4": ("video/mp4", BODY)}))
    no_dns = FakeResolver()
    registry = ProviderRegistry(
        resolver=no_dns, network_rules=NetworkRules(), egress_gateway=address_of(gateway)
    )
    for cls in BUILTIN_PROVIDERS:
        registry.register(cls)
    await registry.enable("direct-url")
    accepted = await registry.accept_url("http://videos.example.com/films/Heat.mp4")
    assert isinstance(accepted.provider, DirectUrlProvider)
    item = await accepted.provider.resolve_item(accepted.url)
    assert item.size_bytes == len(BODY)
    assert accepted.addresses == ()
    assert no_dns.queries == []
    assert internet.calls == [("93.184.215.14", 80)]


async def test_yt_dlp_reaches_the_gateway_through_the_providers_proxy(
    gateway: EgressProxy, internet: Internet, resolver: FakeResolver
) -> None:
    resolver.answers["www.youtube.com"] = ["93.184.215.14"]
    replies: list[bytes] = []

    @dataclass
    class TunnellingRunner:
        """Opens a tunnel through the provider's proxy, as yt-dlp does."""

        proxy: EgressProxy

        def extract(self, url: str, *, items: tuple[int, int] | None = None) -> dict[str, Any]:
            assert self.proxy.port is not None
            with socket.create_connection(("127.0.0.1", self.proxy.port), timeout=5) as sock:
                sock.sendall(
                    b"CONNECT www.youtube.com:443 HTTP/1.1\r\n"
                    + f"Proxy-Authorization: {auth(self.proxy)}\r\n\r\n".encode()
                )
                replies.append(sock.recv(1024))
            return video()

        def download(self, url: str, **options: Any) -> DownloadResult:
            raise NotImplementedError

    def factory(proxy: EgressProxy, settings: RunnerSettings) -> TunnellingRunner:
        assert settings.js_runtime is None  # no tool paths configured in this test
        return TunnellingRunner(proxy)

    class GatewayYouTube(YouTubeProvider):
        runner_factory = staticmethod(factory)

    no_dns = FakeResolver()
    context = ProviderContext(resolver=no_dns, egress_gateway=address_of(gateway))
    provider = GatewayYouTube(YouTubeConfig(), context)
    watch = validate_url(f"https://www.youtube.com/watch?v={VIDEO_ID}", provider.url_policy)
    await provider.resolve_item(watch)
    assert replies[0].startswith(b"HTTP/1.1 200 ")
    assert no_dns.queries == []
    assert internet.calls == [("93.184.215.14", 443)]
