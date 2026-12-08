"""Shared file transfer: resume validators, encodings and file checks."""

from __future__ import annotations

import gzip
import os
from pathlib import Path

import httpx
import pytest

from framehall.sources import UrlPolicy, validate_url
from framehall.sources.http import FetchError, FetchFailure, SafeHttpClient, SafeResponse
from framehall.sources.paths import PathRejectedError, PathRejection
from framehall.sources.transfer import _open_regular, download_file, validator_of
from tests.sources.conftest import FakeResolver
from tests.sources.fake_http import FakeServer, media_file

BODY = bytes(range(256)) * 16
POLICY = UrlPolicy()
URL = "https://videos.example.com/a.mp4"


def accept_video(response: SafeResponse, name: str) -> str:
    return str(response.headers.get("content-type", ""))


async def fetch(server: FakeServer, resolver: FakeResolver, directory: Path) -> object:
    async with SafeHttpClient(resolver=resolver, transport=server.transport) as client:
        return await download_file(
            client,
            validate_url(URL, POLICY),
            POLICY,
            directory,
            "a.mp4",
            max_bytes=1024 * 1024,
            check_media=accept_video,
        )


def names(directory: Path) -> list[str]:
    return sorted(path.name for path in directory.iterdir())


def serve(body: bytes = BODY, **options: object) -> FakeServer:
    server = FakeServer()
    server.route("videos.example.com", "/a.mp4", media_file(body, **options))  # type: ignore[arg-type]
    return server


async def test_first_download_stores_and_removes_the_validator(
    resolver: FakeResolver, tmp_path: Path
) -> None:
    server = serve()
    await fetch(server, resolver, tmp_path)
    assert (tmp_path / "a.mp4").read_bytes() == BODY
    assert names(tmp_path) == ["a.mp4"]
    assert server.seen[0].accept_encoding == "identity"
    assert server.seen[0].range is None


async def test_without_a_validator_the_download_starts_over(
    resolver: FakeResolver, tmp_path: Path
) -> None:
    (tmp_path / "a.mp4.part").write_bytes(b"something else")
    server = serve()
    await fetch(server, resolver, tmp_path)
    assert server.seen[0].range is None
    assert (tmp_path / "a.mp4").read_bytes() == BODY


async def test_a_changed_file_is_not_spliced(resolver: FakeResolver, tmp_path: Path) -> None:
    (tmp_path / "a.mp4.part").write_bytes(b"old version, first half")
    (tmp_path / "a.mp4.part.validator").write_text('"v0"')
    server = serve(etag='"v1"')
    await fetch(server, resolver, tmp_path)
    assert server.seen[0].if_range == '"v0"'
    assert (tmp_path / "a.mp4").read_bytes() == BODY  # whole new file, no old bytes


async def test_last_modified_is_used_without_a_strong_etag(
    resolver: FakeResolver, tmp_path: Path
) -> None:
    stamp = "Mon, 07 Dec 2026 10:00:00 GMT"
    server = serve(etag='W/"weak"', extra_headers={"last-modified": stamp})
    async with SafeHttpClient(resolver=resolver, transport=server.transport) as client:
        url = validate_url(URL, POLICY)
        async with client.stream("HEAD", url, POLICY) as response:
            assert validator_of(response) == stamp


async def test_encoded_bodies_are_refused(resolver: FakeResolver, tmp_path: Path) -> None:
    server = serve(gzip.compress(BODY), extra_headers={"content-encoding": "gzip"})
    with pytest.raises(FetchError) as caught:
        await fetch(server, resolver, tmp_path)
    assert caught.value.failure is FetchFailure.PROTOCOL
    assert not (tmp_path / "a.mp4").exists()


async def test_a_partial_file_with_another_link_is_refused(
    resolver: FakeResolver, tmp_path: Path
) -> None:
    victim = tmp_path / "victim.bin"
    victim.write_bytes(b"keep")
    os.link(victim, tmp_path / "a.mp4.part")
    (tmp_path / "a.mp4.part.validator").write_text('"v1"')
    with pytest.raises(PathRejectedError) as caught:
        await fetch(serve(), resolver, tmp_path)
    assert caught.value.reason is PathRejection.SPECIAL_FILE
    assert victim.read_bytes() == b"keep"


async def test_a_validator_file_with_another_link_is_not_emptied(
    resolver: FakeResolver, tmp_path: Path
) -> None:
    """Security review T-1: the link check comes before truncation."""
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    os.link(victim, downloads / "a.mp4.part.validator")
    with pytest.raises(PathRejectedError) as caught:
        await fetch(serve(etag='"v1"'), resolver, downloads)
    assert caught.value.reason is PathRejection.SPECIAL_FILE
    assert victim.read_text() == "keep"


def test_truncation_needs_the_checked_path() -> None:
    with pytest.raises(ValueError, match="truncate=True"):
        _open_regular(Path("unused"), os.O_WRONLY | os.O_TRUNC)


async def test_a_fifo_as_partial_file_neither_blocks_nor_is_used(
    resolver: FakeResolver, tmp_path: Path
) -> None:
    os.mkfifo(tmp_path / "a.mp4.part")
    with pytest.raises(PathRejectedError) as caught:
        await fetch(serve(), resolver, tmp_path)
    assert caught.value.reason is PathRejection.SPECIAL_FILE


async def test_a_fifo_as_validator_file_is_refused(resolver: FakeResolver, tmp_path: Path) -> None:
    (tmp_path / "a.mp4.part").write_bytes(BODY[:100])
    os.mkfifo(tmp_path / "a.mp4.part.validator")
    with pytest.raises(PathRejectedError):
        await fetch(serve(), resolver, tmp_path)


async def test_a_symlinked_validator_file_is_not_followed(
    resolver: FakeResolver, tmp_path: Path
) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text('"v1"')
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    (downloads / "a.mp4.part").write_bytes(BODY[:100])
    os.symlink(secret, downloads / "a.mp4.part.validator")
    with pytest.raises(PathRejectedError):
        await fetch(serve(), resolver, downloads)
    assert secret.read_text() == '"v1"'


def test_keep_alive_connections_are_not_reused() -> None:
    """Security review N1: a pooled connection verified for one host name must
    not serve a redirect to another name on the same address."""
    client = SafeHttpClient()
    transport = client._client._transport
    assert isinstance(transport, httpx.AsyncHTTPTransport)
    assert transport._pool._max_keepalive_connections == 0
