"""IMDb ratings from IMDb's non-commercial dataset (opt-in).

IMDb has no free API. It publishes daily files "for personal and
non-commercial use" (https://developer.imdb.com/non-commercial-datasets/);
the data must not be republished or turned into a movie database, the
source must be credited with :data:`ATTRIBUTION`, and IMDb may withdraw the
permission at any time. FRAMEHALL therefore (owner decision 2026-12-08):

- never imports anything unless the server administrator has confirmed
  personal, non-commercial use (:class:`ImdbConsent`);
- reads only ``title.ratings.tsv.gz`` and keeps only the ratings of IMDb ids
  that are already in the library (ids come from TMDB, TVmaze, ``.nfo`` files
  and file names), never a copy of the file;
- shows :data:`ATTRIBUTION` wherever an IMDb rating is shown.

The file (about 8 MB compressed) is streamed and decompressed with limits;
nothing is written to disk.
"""

from __future__ import annotations

import zlib
from collections.abc import Collection, Iterable, Iterator
from datetime import datetime
from typing import Final, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from framehall.metadata.ids import normalize_external_id
from framehall.metadata.models import Attribution, Rating
from framehall.metadata.providers.errors import (
    ProviderAuthError,
    ProviderNotConfiguredError,
    ProviderNotFoundError,
    ProviderResponseError,
    ProviderUnavailableError,
)
from framehall.metadata.providers.http import provider_policy
from framehall.sources import NetworkRules, UrlRejectedError, validate_url
from framehall.sources.http import FetchError, FetchFailure, SafeHttpClient

DATASET_URL: Final = "https://datasets.imdbws.com/title.ratings.tsv.gz"
HOSTS: Final = frozenset({"datasets.imdbws.com"})
HEADER: Final = b"tconst\taverageRating\tnumVotes"
MAX_COMPRESSED_BYTES: Final = 64 * 1024 * 1024
MAX_DECOMPRESSED_BYTES: Final = 512 * 1024 * 1024
MAX_LINE_BYTES: Final = 256
_OUTPUT_STEP: Final = 1024 * 1024

ATTRIBUTION: Final = Attribution(
    provider="imdb",
    text="Information courtesy of IMDb (https://www.imdb.com). Used with permission.",
    url="https://www.imdb.com",
    license="IMDb non-commercial datasets: personal and non-commercial use only",
)


class ImdbConsent(BaseModel):
    """The administrator's confirmation that the server is for personal, non-commercial use."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    personal_non_commercial: Literal[True]
    confirmed_by: str = Field(min_length=1, max_length=200, description="Account name")
    confirmed_at: AwareDatetime


def parse_rating_line(line: bytes) -> tuple[str, Rating] | None:
    """``tt0133093\\t8.7\\t2123456`` → id and rating; ``None`` for anything else."""
    parts = line.rstrip(b"\r").split(b"\t")
    if len(parts) != 3 or len(line) > MAX_LINE_BYTES:
        return None
    try:
        title_id = normalize_external_id("imdb", parts[0].decode("ascii"))
        value = float(parts[1])
        votes = int(parts[2])
    except (UnicodeDecodeError, ValueError):
        return None
    if title_id is None or not 0 <= value <= 10 or votes < 0:
        return None
    return title_id, Rating(source="imdb", value=value, votes=votes)


class _Selector:
    """Keeps the ratings of wanted ids from dataset lines; the first line is the header."""

    def __init__(self, wanted: Collection[str]) -> None:
        self._wanted = wanted
        self._header_seen = False
        self.found: dict[str, Rating] = {}

    def add(self, line: bytes) -> None:
        if not self._header_seen:
            if line.rstrip(b"\r") != HEADER:
                raise ProviderResponseError("imdb", "the ratings file has an unknown format")
            self._header_seen = True
            return
        tab = line.find(b"\t")
        if tab < 0 or line[:tab].decode("ascii", errors="replace") not in self._wanted:
            return
        parsed = parse_rating_line(line)
        if parsed is not None:
            self.found[parsed[0]] = parsed[1]

    def finish(self) -> dict[str, Rating]:
        if not self._header_seen:
            raise ProviderResponseError("imdb", "the ratings file is empty")
        return self.found


def select_ratings(lines: Iterable[bytes], wanted: Collection[str]) -> dict[str, Rating]:
    """Ratings of the ``wanted`` ids from the dataset's lines (header first)."""
    selector = _Selector(wanted)
    for line in lines:
        selector.add(line)
    return selector.finish()


class _GzipLines:
    """Splits gzip-compressed chunks into lines, with output and line limits."""

    def __init__(self) -> None:
        self._decompressor = zlib.decompressobj(wbits=16 + zlib.MAX_WBITS)
        self._pending = b""
        self._produced = 0

    def feed(self, chunk: bytes) -> Iterator[bytes]:
        data = chunk
        while data:
            try:
                output = self._decompressor.decompress(data, _OUTPUT_STEP)
            except zlib.error:
                raise ProviderResponseError("imdb", "the ratings file is not valid gzip") from None
            data = self._decompressor.unconsumed_tail
            yield from self._split(output)

    def finish(self) -> Iterator[bytes]:
        if not self._decompressor.eof:
            raise ProviderResponseError("imdb", "the ratings file is truncated")
        if self._pending:
            yield self._pending
            self._pending = b""

    def _split(self, output: bytes) -> Iterator[bytes]:
        self._produced += len(output)
        if self._produced > MAX_DECOMPRESSED_BYTES:
            raise ProviderResponseError("imdb", "the ratings file is too large")
        lines = (self._pending + output).split(b"\n")
        self._pending = lines.pop()
        if len(self._pending) > MAX_LINE_BYTES:
            raise ProviderResponseError("imdb", "the ratings file has an overlong line")
        yield from lines


async def import_imdb_ratings(
    client: SafeHttpClient,
    wanted: Collection[str],
    consent: ImdbConsent | None,
    *,
    network: NetworkRules | None = None,
    now: datetime | None = None,
) -> dict[str, Rating]:
    """Download the ratings file once and return the ratings of ``wanted`` IMDb ids.

    Refuses (``metadata_provider_not_configured``) without ``consent``. Call
    at most once a day: IMDb refreshes the file daily.
    """
    if consent is None:
        raise ProviderNotConfiguredError(
            "imdb", "IMDb ratings need the administrator's confirmation of personal use"
        )
    if now is not None and consent.confirmed_at > now:
        raise ProviderNotConfiguredError("imdb", "the confirmation lies in the future")
    ids = {cleaned for value in wanted if (cleaned := normalize_external_id("imdb", value))}
    if not ids:
        return {}
    policy = provider_policy(HOSTS, network)
    try:
        url = validate_url(DATASET_URL, policy)
        lines = _GzipLines()
        selector = _Selector(ids)
        async with client.stream("GET", url, policy) as response:
            if response.status_code == 404:
                raise ProviderNotFoundError("imdb", "the ratings file is not available")
            if response.status_code in (401, 403):
                raise ProviderAuthError("imdb", f"access refused (HTTP {response.status_code})")
            if response.status_code != 200:
                raise ProviderUnavailableError("imdb", f"HTTP {response.status_code}")
            async for chunk in response.iter_bytes(max_bytes=MAX_COMPRESSED_BYTES):
                for line in lines.feed(chunk):
                    selector.add(line)
        for line in lines.finish():
            selector.add(line)
    except FetchError as error:
        if error.failure is FetchFailure.TOO_LARGE:
            raise ProviderResponseError("imdb", "the ratings file is too large") from None
        raise ProviderUnavailableError("imdb", f"request failed ({error.failure})") from None
    except UrlRejectedError as error:
        raise ProviderUnavailableError("imdb", f"destination refused ({error.reason})") from None
    return selector.finish()
