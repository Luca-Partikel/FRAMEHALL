from __future__ import annotations

import gzip
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import ValidationError

from framehall.metadata.providers import (
    ImdbConsent,
    ProviderNotConfiguredError,
    ProviderResponseError,
    ProviderUnavailableError,
    import_imdb_ratings,
    select_ratings,
)
from tests.metadata.fakes import FakeServer, client

HOST = "datasets.imdbws.com"
PATH = "/title.ratings.tsv.gz"
NOW = datetime(2026, 12, 8, 6, 0, tzinfo=UTC)
CONSENT = ImdbConsent(personal_non_commercial=True, confirmed_by="luca", confirmed_at=NOW)
LINES = [
    b"tconst\taverageRating\tnumVotes",
    b"tt0000001\t5.7\t2100",
    b"tt0133093\t8.7\t2123456",
    b"tt0903747\t9.5\t2300000",
    b"tt1375666\tbad\t1",
]


def serve(body: bytes) -> FakeServer:
    server = FakeServer()
    server.route(HOST, PATH, lambda _r: httpx.Response(200, content=body))
    return server


def test_consent_must_be_explicit() -> None:
    with pytest.raises(ValidationError):
        ImdbConsent(personal_non_commercial=False, confirmed_by="x", confirmed_at=NOW)
    with pytest.raises(ValidationError):
        ImdbConsent(
            personal_non_commercial=True, confirmed_by="x", confirmed_at=datetime(2026, 1, 1)
        )
    with pytest.raises(ValidationError):
        ImdbConsent(personal_non_commercial=True, confirmed_by="", confirmed_at=NOW)


def test_select_ratings_keeps_only_wanted_ids() -> None:
    found = select_ratings(LINES, {"tt0133093", "tt1375666", "tt9999999"})
    assert list(found) == ["tt0133093"]
    assert (found["tt0133093"].value, found["tt0133093"].votes) == (8.7, 2123456)


@pytest.mark.parametrize("lines", [[b"id\trating\tvotes", b"tt0133093\t8.7\t1"], []])
def test_unknown_formats_are_refused(lines: list[bytes]) -> None:
    with pytest.raises(ProviderResponseError):
        select_ratings(lines, {"tt0133093"})


async def test_import_streams_the_compressed_file() -> None:
    server = serve(gzip.compress(b"\n".join(LINES) + b"\n"))
    found = await import_imdb_ratings(
        client(server), ["tt0903747", "TT0133093", "bad"], CONSENT, now=NOW
    )
    assert {key: rating.value for key, rating in found.items()} == {
        "tt0903747": 9.5,
        "tt0133093": 8.7,
    }
    assert all(rating.source == "imdb" for rating in found.values())


async def test_import_without_consent_makes_no_request() -> None:
    server = serve(b"")
    with pytest.raises(ProviderNotConfiguredError):
        await import_imdb_ratings(client(server), ["tt0133093"], None)
    future = CONSENT.model_copy(update={"confirmed_at": NOW + timedelta(days=1)})
    with pytest.raises(ProviderNotConfiguredError):
        await import_imdb_ratings(client(server), ["tt0133093"], future, now=NOW)
    assert server.seen == []


async def test_nothing_wanted_means_no_download() -> None:
    server = serve(b"")
    assert await import_imdb_ratings(client(server), ["bad"], CONSENT) == {}
    assert server.seen == []


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (gzip.compress(b"\n".join(LINES))[:-20], "truncated"),
        (b"not gzip at all", "not valid gzip"),
        (gzip.compress(b"tconst\taverageRating\tnumVotes\n" + b"x" * 5000), "overlong line"),
    ],
)
async def test_broken_files(body: bytes, message: str) -> None:
    with pytest.raises(ProviderResponseError, match=message):
        await import_imdb_ratings(client(serve(body)), ["tt0133093"], CONSENT)


async def test_decompression_is_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("framehall.metadata.providers.imdb.MAX_DECOMPRESSED_BYTES", 10_000)
    body = gzip.compress(b"tconst\taverageRating\tnumVotes\n" + b"tt0000001\t1.0\t1\n" * 5000)
    with pytest.raises(ProviderResponseError, match="too large"):
        await import_imdb_ratings(client(serve(body)), ["tt0133093"], CONSENT)


async def test_server_errors() -> None:
    server = FakeServer()
    server.route(HOST, PATH, lambda _r: httpx.Response(503))
    with pytest.raises(ProviderUnavailableError):
        await import_imdb_ratings(client(server), ["tt0133093"], CONSENT)
