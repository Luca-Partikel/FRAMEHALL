"""HTTP for metadata providers: allowlisted hosts, rate limits, retries, size limits.

Every request goes through the Source Manager's :class:`SafeHttpClient`
with a :class:`UrlPolicy` that allows only the provider's own HTTPS hosts on
port 443 in the public network scope. The client resolves each host itself,
refuses private, loopback and link-local addresses, connects to the checked
address and re-checks every redirect, so a provider response cannot point
FRAMEHALL at an internal service (threat model SRC-01).

Responses are read up to a byte limit, decoded as JSON and checked for
nesting depth. Errors carry no URL, key or body.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

import structlog

from framehall.metadata.providers.errors import (
    MetadataProviderError,
    ProviderAuthError,
    ProviderNotFoundError,
    ProviderRateLimitedError,
    ProviderResponseError,
    ProviderUnavailableError,
)
from framehall.sources import NetworkRules, NetworkScope, UrlPolicy, UrlRejectedError, validate_url
from framehall.sources.http import FetchError, FetchFailure, SafeHttpClient
from framehall.sources.jsonlimits import nesting_exceeds

log = structlog.get_logger(__name__)

MAX_JSON_BYTES: Final = 8 * 1024 * 1024
MAX_IMAGE_BYTES: Final = 20 * 1024 * 1024
MAX_RETRY_AFTER: Final = 30.0
DEFAULT_RETRIES: Final = 2
_BACKOFF: Final = (1.0, 3.0, 8.0)

type Sleep = Callable[[float], Awaitable[None]]
type Clock = Callable[[], float]

# Magic numbers of the image formats providers serve.
_IMAGE_SIGNATURES: Final = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"RIFF", "image/webp"),
)


def provider_policy(hosts: frozenset[str], network: NetworkRules | None = None) -> UrlPolicy:
    """HTTPS on port 443 to ``hosts`` (and their subdomains), public addresses only."""
    return UrlPolicy(
        schemes=frozenset({"https"}),
        hosts=hosts,
        ports=frozenset({443}),
        network_scope=NetworkScope.PUBLIC,
        network=network or NetworkRules(),
    )


class RateLimiter:
    """At most ``rate`` requests in any ``per`` seconds, shared by all callers."""

    def __init__(
        self, rate: int, per: float, *, clock: Clock = time.monotonic, sleep: Sleep = asyncio.sleep
    ) -> None:
        if rate < 1 or per <= 0:
            msg = "rate must be at least 1 and per positive"
            raise ValueError(msg)
        self._rate = rate
        self._per = per
        self._clock = clock
        self._sleep = sleep
        self._sent: deque[float] = deque()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                now = self._clock()
                while self._sent and now - self._sent[0] >= self._per:
                    self._sent.popleft()
                if len(self._sent) < self._rate:
                    self._sent.append(now)
                    return
                await self._sleep(self._per - (now - self._sent[0]))


@dataclass(frozen=True, slots=True)
class FetchedImage:
    data: bytes
    content_type: str


def _retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    text = value.strip()
    if not text.isascii() or not text.isdigit() or len(text) > 6:
        return None
    return min(float(text), MAX_RETRY_AFTER)


def image_type(data: bytes) -> str | None:
    """Content type from the first bytes, for JPEG, PNG and WebP only."""
    for signature, content_type in _IMAGE_SIGNATURES:
        if data.startswith(signature):
            if content_type == "image/webp" and data[8:12] != b"WEBP":
                return None
            return content_type
    return None


class ProviderHttp:
    """GET requests of one provider with its policy, limiter and retry rules."""

    def __init__(
        self,
        provider: str,
        client: SafeHttpClient,
        policy: UrlPolicy,
        limiter: RateLimiter,
        *,
        retries: int = DEFAULT_RETRIES,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self.provider = provider
        self._client = client
        self._policy = policy
        self._limiter = limiter
        self._retries = retries
        self._sleep = sleep

    async def get_json(self, url: str, *, headers: Mapping[str, str] | None = None) -> Any:
        """The decoded JSON document at ``url``.

        404 raises :class:`ProviderNotFoundError`, 401 and 403
        :class:`ProviderAuthError`; 429, 5xx, time-outs and connection
        failures are retried with back-off and then raised as
        :class:`ProviderRateLimitedError` or :class:`ProviderUnavailableError`.
        """
        body = await self._get(
            url, {"Accept": "application/json", **(headers or {})}, MAX_JSON_BYTES
        )
        try:
            document = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            raise ProviderResponseError(self.provider, "the response is not JSON") from None
        if nesting_exceeds(document):
            raise ProviderResponseError(self.provider, "the response is nested too deeply")
        return document

    async def get_image(self, url: str) -> FetchedImage:
        """An image (JPEG, PNG or WebP by its content, not its headers)."""
        data = await self._get(url, {"Accept": "image/webp,image/jpeg,image/png"}, MAX_IMAGE_BYTES)
        content_type = image_type(data)
        if content_type is None:
            raise ProviderResponseError(self.provider, "the response is not a supported image")
        return FetchedImage(data, content_type)

    async def _get(self, url: str, headers: Mapping[str, str], max_bytes: int) -> bytes:
        try:
            validated = validate_url(url, self._policy)
        except UrlRejectedError as error:
            raise ProviderResponseError(self.provider, f"refused URL ({error.reason})") from None
        last: MetadataProviderError | None = None
        for attempt in range(self._retries + 1):
            await self._limiter.acquire()
            delay = _BACKOFF[min(attempt, len(_BACKOFF) - 1)]
            try:
                async with self._client.stream(
                    "GET", validated, self._policy, headers=headers
                ) as response:
                    status = response.status_code
                    if status == 200:
                        chunks = [chunk async for chunk in response.iter_bytes(max_bytes=max_bytes)]
                        return b"".join(chunks)
                    if status == 404:
                        raise ProviderNotFoundError(self.provider, "not found")
                    if status in (401, 403):
                        raise ProviderAuthError(self.provider, f"access refused (HTTP {status})")
                    if status == 429:
                        retry_after = _retry_after(response.headers.get("retry-after"))
                        last = ProviderRateLimitedError(
                            self.provider, "rate limited", retry_after=retry_after
                        )
                        delay = max(delay, retry_after or 0.0)
                    elif status >= 500:
                        last = ProviderUnavailableError(
                            self.provider, f"server error (HTTP {status})"
                        )
                    else:
                        raise ProviderResponseError(self.provider, f"unexpected HTTP {status}")
            except FetchError as error:
                if error.failure is FetchFailure.TOO_LARGE:
                    raise ProviderResponseError(
                        self.provider, "the response is too large"
                    ) from None
                last = ProviderUnavailableError(self.provider, f"request failed ({error.failure})")
            except UrlRejectedError as error:
                # DNS answered with a refused address or a redirect left the allowlist.
                raise ProviderUnavailableError(
                    self.provider, f"destination refused ({error.reason})"
                ) from None
            log.info(
                "metadata_provider_retry",
                provider=self.provider,
                attempt=attempt + 1,
                error=last.code,
            )
            if attempt < self._retries:
                await self._sleep(delay)
        raise last or ProviderUnavailableError(self.provider, "request failed")
