"""Local egress proxy for tools that open their own connections (yt-dlp).

``check_destination`` protects only the connections FRAMEHALL opens itself.
Tools such as yt-dlp resolve host names and connect on their own, and they
follow URLs taken from remote responses (API endpoints, manifests, thumbnail
links, redirects). They are given this proxy instead: it listens on the
loopback interface, resolves every target itself, checks every address with
the provider's :class:`UrlPolicy` (including the server's network rules) and
connects only to a checked address. A target that fails any check is never
connected to.

Supported requests:

- ``CONNECT host:port`` (HTTPS and other TLS): after the checks the proxy
  relays bytes; TLS stays end to end, so the tool still verifies the
  certificate against the host name.
- Plain HTTP in absolute form (``GET http://host/path HTTP/1.1``) for
  ``GET``, ``HEAD`` and ``POST``: the request goes upstream in origin form
  with ``Connection: close``, without proxy headers.

The proxy requires a random password (``Proxy-Authorization: Basic``), so
other local processes cannot use it. Its URL contains that password and must
not be logged. Refusals are logged with a reason code, never with the host
or URL.

**Through the egress gateway.** In the ``downloader`` container nothing
reaches the internet directly (security review DL-2): ``upstream`` names the
egress gateway (``framehall.sources.gateway``), and every checked target is
reached through a ``CONNECT host:port`` tunnel there. The container cannot
resolve public names, so the proxy checks the URL against the policy and
the gateway resolves the name and checks the addresses. The gateway itself
is this class listening on its own network, admitting only listed client
networks, without a password.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import ipaddress
import secrets
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Self

import structlog

from framehall.sources.errors import UrlRejectedError, UrlRejection
from framehall.sources.numbers import parse_decimal
from framehall.sources.urls import (
    IPAddress,
    IPNetwork,
    Resolver,
    UrlPolicy,
    ValidatedUrl,
    check_destination,
    system_resolver,
    validate_url,
)

log = structlog.get_logger(__name__)

PROXY_USER: Final = "framehall"
LISTEN_HOST: Final = "127.0.0.1"
MAX_HEAD_BYTES: Final = 16 * 1024
MAX_HEADERS: Final = 100
DEFAULT_MAX_CONNECTIONS: Final = 32
DEFAULT_HEAD_TIMEOUT: Final = 10.0
DEFAULT_CONNECT_TIMEOUT: Final = 10.0
DEFAULT_IDLE_TIMEOUT: Final = 60.0
HEALTH_PATH: Final = "/healthz"
MAX_HEALTH_CHECKS: Final = 2
"""Health checks from loopback peers outside the client networks, at a time."""
GATEWAY_PORTS: Final = frozenset({80, 443})
"""The only ports the egress gateway connects to."""
_CHUNK: Final = 64 * 1024
_FORWARD_METHODS: Final = frozenset({"GET", "HEAD", "POST"})
# Hop-by-hop and proxy headers that never go upstream (RFC 9110 section 7.6.1).
_DROPPED_HEADERS: Final = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authorization",
        "proxy-authenticate",
        "proxy-connection",
        "te",
        "trailer",
        "upgrade",
        "host",
    }
)
_TOKEN_CHARS: Final = frozenset(
    "!#$%&'*+-.^_`|~0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
)
_AUTHORITY_CHARS: Final = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-_:[]"
)

type Connector = Callable[[str, int], Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]]]


async def open_connection(
    host: str, port: int
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    return await asyncio.open_connection(host, port)


class EgressRefusal(StrEnum):
    """Why the proxy answered a request without connecting upstream."""

    AUTHENTICATION = "proxy_authentication_required"
    MALFORMED = "malformed_request"
    HEAD_TIMEOUT = "request_timeout"
    HEAD_TOO_LARGE = "request_head_too_large"
    METHOD = "method_not_allowed"
    DESTINATION = "destination_not_allowed"
    BUSY = "too_many_connections"
    UNREACHABLE = "upstream_unreachable"
    TIMEOUT = "upstream_timeout"
    CLIENT = "client_not_allowed"


# Refusal details a gateway may report, passed on to the tool unchanged.
_KNOWN_DETAILS: Final = frozenset(
    {refusal.value for refusal in EgressRefusal} | {rejection.value for rejection in UrlRejection}
)

_STATUS: Final = {
    EgressRefusal.AUTHENTICATION: (407, "Proxy Authentication Required"),
    EgressRefusal.MALFORMED: (400, "Bad Request"),
    EgressRefusal.HEAD_TIMEOUT: (408, "Request Timeout"),
    EgressRefusal.HEAD_TOO_LARGE: (431, "Request Header Fields Too Large"),
    EgressRefusal.METHOD: (405, "Method Not Allowed"),
    EgressRefusal.DESTINATION: (403, "Forbidden"),
    EgressRefusal.BUSY: (503, "Service Unavailable"),
    EgressRefusal.UNREACHABLE: (502, "Bad Gateway"),
    EgressRefusal.TIMEOUT: (504, "Gateway Timeout"),
    EgressRefusal.CLIENT: (403, "Forbidden"),
}


class _RefusedError(Exception):
    def __init__(self, refusal: EgressRefusal, detail: str = "") -> None:
        super().__init__(refusal.value)
        self.refusal = refusal
        self.detail = detail


@dataclass(frozen=True, slots=True)
class _Request:
    method: str
    target: str
    version: str
    headers: tuple[tuple[str, str], ...]

    def header(self, name: str) -> str | None:
        for key, value in self.headers:
            if key.lower() == name:
                return value
        return None


@dataclass(slots=True)
class EgressStats:
    """Counters for tests and the provider self-test."""

    tunnels: int = 0
    forwarded: int = 0
    refused: int = 0
    last_refusal: str | None = None
    """Reason of the latest refusal: a ``UrlRejection`` value or an ``EgressRefusal`` value."""


def _parse_head(data: bytes) -> _Request:
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise _RefusedError(EgressRefusal.MALFORMED) from None
    lines = text.split("\r\n")
    if lines[-2:] != ["", ""]:
        raise _RefusedError(EgressRefusal.MALFORMED)
    lines = lines[:-2]
    if not lines:
        raise _RefusedError(EgressRefusal.MALFORMED)
    parts = lines[0].split(" ")
    if len(parts) != 3 or parts[2] not in {"HTTP/1.1", "HTTP/1.0"}:
        raise _RefusedError(EgressRefusal.MALFORMED)
    method, target, version = parts
    if not method or not set(method) <= _TOKEN_CHARS or not target:
        raise _RefusedError(EgressRefusal.MALFORMED)
    if len(lines) - 1 > MAX_HEADERS:
        raise _RefusedError(EgressRefusal.HEAD_TOO_LARGE)
    headers: list[tuple[str, str]] = []
    for line in lines[1:]:
        name, colon, value = line.partition(":")
        # No obsolete line folding, no empty or invalid names, no control characters.
        if not colon or not name or not set(name) <= _TOKEN_CHARS:
            raise _RefusedError(EgressRefusal.MALFORMED)
        value = value.strip(" \t")
        if any((ord(char) < 0x20 and char != "\t") or ord(char) == 0x7F for char in value):
            raise _RefusedError(EgressRefusal.MALFORMED)
        headers.append((name, value))
    return _Request(method=method, target=target, version=version, headers=tuple(headers))


def _connect_url(authority: str, policy: UrlPolicy) -> ValidatedUrl:
    """The validated destination of ``CONNECT host:port`` (the port is required)."""
    if not set(authority) <= _AUTHORITY_CHARS:
        raise _RefusedError(EgressRefusal.MALFORMED)
    host, colon, port = authority.rpartition(":")
    if not colon or not host or parse_decimal(port, max_digits=5) is None:
        raise _RefusedError(EgressRefusal.MALFORMED)
    bracketed = host.startswith("[")
    if bracketed != host.endswith("]") or (not bracketed and ":" in host):
        raise _RefusedError(EgressRefusal.MALFORMED)
    return validate_url(f"https://{authority}/", policy)


@dataclass(frozen=True, slots=True)
class GatewayAddress:
    """Where the egress gateway listens (``host:port``)."""

    host: str
    port: int

    @classmethod
    def parse(cls, text: str) -> GatewayAddress:
        host, colon, port_text = text.strip().rpartition(":")
        port = parse_decimal(port_text, max_digits=5)
        if not colon or not host or port is None or not 1 <= port <= 65535:
            msg = "expected host:port"
            raise ValueError(msg)
        if host.startswith("[") and host.endswith("]"):
            host = host[1:-1]
        if not set(host) <= _AUTHORITY_CHARS or "[" in host or "]" in host:
            msg = "expected host:port"
            raise ValueError(msg)
        return cls(host, port)

    def __str__(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}"


class EgressProxy:
    """A forward proxy that checks every destination.

    Use as an async context manager; hand :attr:`url` to the tool::

        async with EgressProxy(provider.url_policy) as proxy:
            run_tool(proxy=proxy.url)

    ``policy`` is the provider's URL policy as the registry filled it in, so
    the server's network rules (own addresses, attached networks, local
    listings, deny list) apply to every connection. ``upstream`` sends every
    connection through the egress gateway (module documentation).

    The gateway uses the remaining options: ``host`` and ``port`` to listen
    on, no password, ``clients`` (only peers in these networks are served,
    and they alone count against ``max_connections``; other peers are
    disconnected without a reply, except loopback peers asking for
    ``GET /healthz``) and
    ``refuse_mapped`` (no IPv4-mapped IPv6 destinations).
    """

    def __init__(
        self,
        policy: UrlPolicy,
        *,
        resolver: Resolver = system_resolver,
        connector: Connector = open_connection,
        max_connections: int = DEFAULT_MAX_CONNECTIONS,
        head_timeout: float = DEFAULT_HEAD_TIMEOUT,
        connect_timeout: float = DEFAULT_CONNECT_TIMEOUT,
        idle_timeout: float = DEFAULT_IDLE_TIMEOUT,
        upstream: GatewayAddress | None = None,
        host: str = LISTEN_HOST,
        port: int = 0,
        authenticate: bool = True,
        clients: Iterable[IPNetwork] | None = None,
        refuse_mapped: bool = False,
    ) -> None:
        self._policy = policy
        self._resolver = resolver
        self._connector = connector
        self._max_connections = max_connections
        self._head_timeout = head_timeout
        self._connect_timeout = connect_timeout
        self._idle_timeout = idle_timeout
        self._upstream = upstream
        self._host = host
        self._listen_port = port
        self._authenticate_clients = authenticate
        self._clients = frozenset(clients) if clients is not None else None
        self._refuse_mapped = refuse_mapped
        self._password = secrets.token_urlsafe(24)
        credentials = f"{PROXY_USER}:{self._password}".encode("ascii")
        self._expected_auth = "Basic " + base64.b64encode(credentials).decode("ascii")
        self._server: asyncio.Server | None = None
        self._port: int | None = None
        self._active = 0
        self._health_checks = 0
        self._tasks: set[asyncio.Task[None]] = set()
        self.stats = EgressStats()

    @property
    def url(self) -> str:
        """Proxy URL with credentials. Secret: never log or display it."""
        if self._port is None:
            msg = "the proxy is not running"
            raise RuntimeError(msg)
        host = f"[{self._host}]" if ":" in self._host else self._host
        if not self._authenticate_clients:
            return f"http://{host}:{self._port}"
        return f"http://{PROXY_USER}:{self._password}@{host}:{self._port}"

    @property
    def port(self) -> int | None:
        return self._port

    async def start(self) -> None:
        if self._server is not None:
            return
        self._server = await asyncio.start_server(
            self._accept, host=self._host, port=self._listen_port, limit=_CHUNK
        )
        self._port = int(self._server.sockets[0].getsockname()[1])

    async def close(self) -> None:
        server, self._server = self._server, None
        if server is None:
            return
        server.close()
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        with contextlib.suppress(Exception):
            await server.wait_closed()
        self._port = None

    async def __aenter__(self) -> Self:
        await self.start()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    # Connection handling

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
        try:
            peer = self._peer(writer)
            if not self._admitted(peer):
                await self._outsider(reader, writer, peer)
                return
            if self._active >= self._max_connections:
                await self._refuse(writer, _RefusedError(EgressRefusal.BUSY))
                return
            self._active += 1
            try:
                await self._serve(reader, writer, peer)
            except Exception as error:  # one broken connection must not end the proxy
                log.warning("source_egress_error", error=type(error).__name__)
            finally:
                self._active -= 1
        finally:
            await _close(writer)
            if task is not None:
                self._tasks.discard(task)

    def _peer(self, writer: asyncio.StreamWriter) -> IPAddress | None:
        peer = writer.get_extra_info("peername")
        if not isinstance(peer, tuple) or not peer:
            return None
        try:
            return ipaddress.ip_address(str(peer[0]).split("%", 1)[0])
        except ValueError:
            return None

    def _admitted(self, peer: IPAddress | None) -> bool:
        if self._clients is None:
            return True
        return peer is not None and any(
            peer.version == network.version and peer in network for network in self._clients
        )

    async def _health(self, request: _Request, writer: asyncio.StreamWriter) -> None:
        body = b"ok\n"
        status = "200 OK" if request.method in {"GET", "HEAD"} else "405 Method Not Allowed"
        writer.write(
            f"HTTP/1.1 {status}\r\nContent-Type: text/plain\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode("ascii")
            + (body if request.method == "GET" else b"")
        )
        with contextlib.suppress(ConnectionError):
            await writer.drain()

    async def _outsider(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer: IPAddress | None
    ) -> None:
        """A peer outside the client networks (review GW-1).

        Nothing is read from it and it holds none of the clients' connection
        slots: the connection is closed at once. Only the gateway's own
        health check over loopback is answered, a few at a time.
        """
        if peer is None or not peer.is_loopback or self._health_checks >= MAX_HEALTH_CHECKS:
            self._count_refusal(_RefusedError(EgressRefusal.CLIENT))
            return
        self._health_checks += 1
        try:
            request = await self._read_request(reader)
            if request.target != HEALTH_PATH:
                raise _RefusedError(EgressRefusal.CLIENT)
            await self._health(request, writer)
        except _RefusedError as refused:
            await self._refuse(writer, refused)
        except (ConnectionError, asyncio.IncompleteReadError):
            return
        finally:
            self._health_checks -= 1

    async def _serve(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer: IPAddress | None
    ) -> None:
        try:
            request = await self._read_request(reader)
            if (
                self._clients is not None
                and request.target == HEALTH_PATH
                and peer is not None
                and peer.is_loopback
            ):
                await self._health(request, writer)
                return
            self._authenticate(request)
            tunnel = request.method == "CONNECT"
            if tunnel:
                url = self._checked(lambda: _connect_url(request.target, self._policy))
            else:
                url = self._checked(lambda: self._forward_url(request))
            upstream_reader, upstream_writer = await self._connect(url)
        except _RefusedError as refused:
            await self._refuse(writer, refused)
            return
        except (ConnectionError, asyncio.IncompleteReadError):
            return
        try:
            if tunnel:
                self.stats.tunnels += 1
                writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
                await writer.drain()
            else:
                self.stats.forwarded += 1
                upstream_writer.write(_origin_form(request, url))
                await upstream_writer.drain()
            await self._relay(reader, writer, upstream_reader, upstream_writer, tunnel=tunnel)
        except ConnectionError:
            pass
        finally:
            await _close(upstream_writer)

    async def _read_request(self, reader: asyncio.StreamReader) -> _Request:
        try:
            async with asyncio.timeout(self._head_timeout):
                head = await reader.readuntil(b"\r\n\r\n")
        except asyncio.LimitOverrunError:
            raise _RefusedError(EgressRefusal.HEAD_TOO_LARGE) from None
        except TimeoutError:
            raise _RefusedError(EgressRefusal.HEAD_TIMEOUT) from None
        if len(head) > MAX_HEAD_BYTES:
            raise _RefusedError(EgressRefusal.HEAD_TOO_LARGE)
        return _parse_head(head)

    def _authenticate(self, request: _Request) -> None:
        if not self._authenticate_clients:
            return
        given = (request.header("proxy-authorization") or "").encode("ascii")
        if not secrets.compare_digest(given, self._expected_auth.encode("ascii")):
            raise _RefusedError(EgressRefusal.AUTHENTICATION)

    def _forward_url(self, request: _Request) -> ValidatedUrl:
        if request.method not in _FORWARD_METHODS:
            raise _RefusedError(EgressRefusal.METHOD)
        if not request.target.lower().startswith("http://"):
            # Origin-form requests are not proxy requests; HTTPS goes through CONNECT.
            raise _RefusedError(EgressRefusal.MALFORMED)
        return validate_url(request.target, self._policy)

    def _checked(self, validate: Callable[[], ValidatedUrl]) -> ValidatedUrl:
        try:
            return validate()
        except UrlRejectedError as error:
            raise _RefusedError(EgressRefusal.DESTINATION, error.reason.value) from None

    async def _connect(
        self, url: ValidatedUrl
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        if self._upstream is not None:
            return await self._through_gateway(url, self._upstream)
        try:
            addresses = await check_destination(url, self._policy, resolver=self._resolver)
        except UrlRejectedError as error:
            raise _RefusedError(EgressRefusal.DESTINATION, error.reason.value) from None
        if self._refuse_mapped:
            addresses = tuple(
                address
                for address in addresses
                if not (isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped)
            )
            if not addresses:
                raise _RefusedError(
                    EgressRefusal.DESTINATION, UrlRejection.ADDRESS_NOT_ALLOWED.value
                )
        try:
            async with asyncio.timeout(self._connect_timeout):
                return await self._first_connection(addresses, url.port)
        except TimeoutError:
            raise _RefusedError(EgressRefusal.TIMEOUT) from None

    async def _through_gateway(
        self, url: ValidatedUrl, gateway: GatewayAddress
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """A ``CONNECT`` tunnel to ``url``'s host and port through the gateway.

        The gateway resolves and checks host names; an address given
        literally was already checked against the policy with the URL.
        """
        authority = url.host if url.ip is None or url.ip.version == 4 else f"[{url.host}]"
        target = f"{authority}:{url.port}"
        try:
            async with asyncio.timeout(self._connect_timeout):
                try:
                    reader, writer = await self._connector(gateway.host, gateway.port)
                except OSError:
                    raise _RefusedError(EgressRefusal.UNREACHABLE) from None
                try:
                    writer.write(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
                    await writer.drain()
                    head = await reader.readuntil(b"\r\n\r\n")
                except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
                    await _close(writer)
                    raise _RefusedError(EgressRefusal.UNREACHABLE) from None
        except TimeoutError:
            raise _RefusedError(EgressRefusal.TIMEOUT) from None
        status, detail = _gateway_reply(head)
        if status == 200:
            return reader, writer
        await _close(writer)
        if status == 403:
            raise _RefusedError(EgressRefusal.DESTINATION, detail)
        if status == 504:
            raise _RefusedError(EgressRefusal.TIMEOUT)
        raise _RefusedError(EgressRefusal.UNREACHABLE)

    async def _first_connection(
        self, addresses: tuple[IPAddress, ...], port: int
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        for address in addresses:
            try:
                return await self._connector(address.compressed, port)
            except OSError:
                continue
        raise _RefusedError(EgressRefusal.UNREACHABLE)

    def _count_refusal(self, refused: _RefusedError) -> None:
        self.stats.refused += 1
        self.stats.last_refusal = refused.detail or refused.refusal.value
        log.info(
            "source_egress_refused",
            reason=refused.refusal.value,
            detail=refused.detail or None,
        )

    async def _refuse(self, writer: asyncio.StreamWriter, refused: _RefusedError) -> None:
        self._count_refusal(refused)
        status, phrase = _STATUS[refused.refusal]
        lines = [
            f"HTTP/1.1 {status} {phrase}",
            f"X-Framehall-Refusal: {refused.detail or refused.refusal.value}",
            "Content-Length: 0",
            "Connection: close",
        ]
        if refused.refusal is EgressRefusal.AUTHENTICATION:
            lines.append('Proxy-Authenticate: Basic realm="framehall"')
        with contextlib.suppress(ConnectionError):
            writer.write(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))
            await writer.drain()

    async def _relay(
        self,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
        upstream_reader: asyncio.StreamReader,
        upstream_writer: asyncio.StreamWriter,
        *,
        tunnel: bool,
    ) -> None:
        """Relay bytes both ways until both sides finish or nothing moves.

        A forwarded HTTP request ends when the upstream response ends; a
        tunnel ends when both directions have reached their end.
        """
        activity = _Activity(asyncio.get_running_loop())
        downstream = asyncio.ensure_future(_pump(upstream_reader, client_writer, activity))
        upstream = asyncio.ensure_future(_pump(client_reader, upstream_writer, activity))
        guard = asyncio.ensure_future(activity.idle(self._idle_timeout))
        pending: set[asyncio.Future[None]] = {downstream, upstream, guard}
        try:
            while pending:
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                if guard in done:
                    log.info("source_egress_idle_timeout")
                    return
                if downstream.done() and (not tunnel or upstream.done()):
                    return
        finally:
            for future in (downstream, upstream, guard):
                future.cancel()
            await asyncio.gather(downstream, upstream, guard, return_exceptions=True)


class _Activity:
    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self.last = loop.time()

    def touch(self) -> None:
        self.last = self._loop.time()

    async def idle(self, seconds: float) -> None:
        """Return once nothing has moved for ``seconds``."""
        # Waiting for the absence of events, so an Event does not fit; the
        # loop wakes at most once a second.
        while (remaining := self.last + seconds - self._loop.time()) > 0:  # noqa: ASYNC110
            await asyncio.sleep(min(remaining, 1.0))


async def _pump(
    source: asyncio.StreamReader, target: asyncio.StreamWriter, activity: _Activity
) -> None:
    with contextlib.suppress(OSError):
        while chunk := await source.read(_CHUNK):
            activity.touch()
            target.write(chunk)
            await target.drain()
        if target.can_write_eof():
            target.write_eof()


def _gateway_reply(head: bytes) -> tuple[int, str]:
    """Status and refusal detail of the gateway's answer to ``CONNECT``."""
    lines = head.decode("ascii", errors="replace").split("\r\n")
    parts = lines[0].split(" ", 2)
    status = parse_decimal(parts[1], max_digits=3) if len(parts) >= 2 else None
    detail = ""
    for line in lines[1:]:
        name, _, value = line.partition(":")
        if name.strip().lower() == "x-framehall-refusal":
            detail = value.strip()
    if detail not in _KNOWN_DETAILS:
        detail = EgressRefusal.DESTINATION.value
    return (status if status is not None else 0), detail


def _origin_form(request: _Request, url: ValidatedUrl) -> bytes:
    target = url.path + (f"?{url.query}" if url.query else "")
    authority = url.host if url.ip is None or url.ip.version == 4 else f"[{url.host}]"
    if url.port != 80:
        authority = f"{authority}:{url.port}"
    named_in_connection = {
        token.strip().lower()
        for token in (request.header("connection") or "").split(",")
        if token.strip()
    }
    lines = [f"{request.method} {target} HTTP/1.1", f"Host: {authority}"]
    for name, value in request.headers:
        lowered = name.lower()
        if lowered in _DROPPED_HEADERS or lowered in named_in_connection:
            continue
        lines.append(f"{name}: {value}")
    lines.append("Connection: close")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")


async def _close(writer: asyncio.StreamWriter) -> None:
    if writer.is_closing():
        return
    writer.close()
    with contextlib.suppress(Exception):
        await writer.wait_closed()
