"""HTTP access for providers, with SSRF protection on every hop.

Requests go only to addresses that :func:`check_destination` approved: the
client connects to the checked IP address and sends the original host name
in the ``Host`` header and as the TLS server name, so certificates are still
verified against the host name. Redirects are followed manually; each target
is validated with the provider's URL policy and resolved and checked again.
Proxy settings from the environment are ignored, because a proxy would
resolve host names itself and bypass these checks.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar, Final

import httpx
import structlog

from framehall import __version__
from framehall.sources.errors import SourceError
from framehall.sources.urls import (
    IPAddress,
    Resolver,
    UrlPolicy,
    ValidatedUrl,
    check_destination,
    system_resolver,
    validate_redirect,
)

log = structlog.get_logger(__name__)

USER_AGENT: Final = f"FRAMEHALL/{__version__} (+https://framehall.de)"
DEFAULT_TIMEOUT: Final = httpx.Timeout(30.0, connect=10.0)
_REDIRECT_STATUSES: Final = frozenset({301, 302, 303, 307, 308})
_DEFAULT_PORTS: Final = {"http": 80, "https": 443}


class FetchFailure(StrEnum):
    CONNECTION = "connection_failed"
    TIMEOUT = "timeout"
    HTTP_STATUS = "http_status"
    TOO_LARGE = "too_large"
    NOT_MEDIA = "not_media"
    PROTOCOL = "protocol_error"


class FetchError(SourceError):
    """A remote request failed. Never contains the URL."""

    code: ClassVar[str] = "fetch_failed"

    def __init__(self, failure: FetchFailure, *, status: int | None = None) -> None:
        detail = f" (HTTP {status})" if status is not None else ""
        super().__init__(f"The remote request failed: {failure.value}{detail}.")
        self.failure = failure
        self.status = status


@dataclass(frozen=True, slots=True)
class SafeResponse:
    """A response together with the validated URL that produced it."""

    url: ValidatedUrl
    response: httpx.Response

    @property
    def status_code(self) -> int:
        return self.response.status_code

    @property
    def headers(self) -> httpx.Headers:
        return self.response.headers

    async def iter_bytes(self, *, max_bytes: int) -> AsyncIterator[bytes]:
        """The body in chunks; raises ``FetchError(TOO_LARGE)`` past ``max_bytes``."""
        received = 0
        try:
            async for chunk in self.response.aiter_bytes():
                received += len(chunk)
                if received > max_bytes:
                    raise FetchError(FetchFailure.TOO_LARGE)
                yield chunk
        except httpx.TimeoutException:
            raise FetchError(FetchFailure.TIMEOUT) from None
        except httpx.TransportError:
            raise FetchError(FetchFailure.CONNECTION) from None
        except httpx.DecodingError:
            raise FetchError(FetchFailure.PROTOCOL) from None


def _pinned_request(
    client: httpx.AsyncClient,
    method: str,
    url: ValidatedUrl,
    address: IPAddress,
    headers: Mapping[str, str],
) -> httpx.Request:
    target = url.path + (f"?{url.query}" if url.query else "")
    pinned = httpx.URL(
        scheme=url.scheme, host=str(address), port=url.port, raw_path=target.encode()
    )
    host_header = (
        url.host if url.ip is None else (f"[{url.host}]" if url.ip.version == 6 else url.host)
    )
    if url.port != _DEFAULT_PORTS[url.scheme]:
        host_header = f"{host_header}:{url.port}"
    extensions: dict[str, str] = {}
    if url.scheme == "https" and url.ip is None:
        extensions["sni_hostname"] = url.host
    return client.build_request(
        method,
        pinned,
        headers={**headers, "Host": host_header},
        extensions=extensions,
    )


class SafeHttpClient:
    def __init__(
        self,
        *,
        resolver: Resolver = system_resolver,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: httpx.Timeout = DEFAULT_TIMEOUT,
    ) -> None:
        self._resolver = resolver
        if transport is None:
            # No keep-alive: pooled connections are matched by address and
            # port only, so a connection whose certificate was checked for one
            # host name could otherwise serve a request for another name.
            transport = httpx.AsyncHTTPTransport(
                limits=httpx.Limits(max_keepalive_connections=0), trust_env=False
            )
        self._client = httpx.AsyncClient(
            transport=transport,
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
            headers={"User-Agent": USER_AGENT},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> SafeHttpClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def _send(
        self, method: str, url: ValidatedUrl, policy: UrlPolicy, headers: Mapping[str, str]
    ) -> httpx.Response:
        addresses = await check_destination(url, policy, resolver=self._resolver)
        last_error: httpx.TransportError | None = None
        for address in addresses:
            request = _pinned_request(self._client, method, url, address, headers)
            try:
                return await self._client.send(request, stream=True)
            except httpx.ConnectError as error:
                last_error = error
                continue
            except httpx.TimeoutException:
                raise FetchError(FetchFailure.TIMEOUT) from None
            except (httpx.TransportError, httpx.DecodingError):
                raise FetchError(FetchFailure.PROTOCOL) from None
        log.info("source_fetch_connect_failed", host=url.host, error=type(last_error).__name__)
        raise FetchError(FetchFailure.CONNECTION)

    @asynccontextmanager
    async def stream(
        self,
        method: str,
        url: ValidatedUrl,
        policy: UrlPolicy,
        *,
        headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[SafeResponse]:
        """Send ``method`` (GET or HEAD) and follow redirects safely.

        Yields the final response with its body unread; redirect responses
        are never yielded.
        """
        if method not in ("GET", "HEAD"):
            msg = "only GET and HEAD are supported"
            raise ValueError(msg)
        current = url
        hops = 0
        while True:
            response = await self._send(method, current, policy, headers or {})
            location = response.headers.get("location")
            if response.status_code in _REDIRECT_STATUSES and location:
                await response.aclose()
                current = validate_redirect(current, location, policy, hops=hops)
                hops += 1
                continue
            try:
                yield SafeResponse(url=current, response=response)
            finally:
                await response.aclose()
            return
