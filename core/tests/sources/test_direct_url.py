"""Direct URL provider: probing, downloading, resuming and refusing."""

from __future__ import annotations

import ipaddress
import os
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from framehall.sources import (
    DownloadNotPermittedError,
    DownloadReason,
    DownloadRequest,
    NetworkRules,
    ProviderRegistry,
    RightsBasis,
    UrlRejectedError,
    UrlRejection,
)
from framehall.sources.http import FetchError, FetchFailure
from framehall.sources.models import ItemKind
from framehall.sources.paths import PathRejectedError, PathRejection
from framehall.sources.providers import BUILTIN_PROVIDERS, DirectUrlProvider
from tests.sources.conftest import FakeResolver
from tests.sources.fake_http import FakeServer, media_file, redirect

BODY = bytes(range(256)) * 40  # 10 KiB


@pytest.fixture
def server() -> FakeServer:
    server = FakeServer()
    server.route("videos.example.com", "/films/Heat%20(1995).mp4", media_file(BODY))
    server.route(
        "videos.example.com",
        "/download",
        media_file(
            BODY,
            content_type="application/octet-stream",
            extra_headers={"content-disposition": 'attachment; filename="../../etc/evil.mkv"'},
        ),
    )
    server.route(
        "videos.example.com", "/page.html", media_file(b"<html>", content_type="text/html")
    )
    server.route("videos.example.com", "/norange.mp4", media_file(BODY, supports_range=False))
    server.route("videos.example.com", "/moved", redirect("https://media.example.org/real.mp3"))
    server.route("media.example.org", "/real.mp3", media_file(b"mp3", content_type="audio/mpeg"))
    server.route(
        "videos.example.com", "/stream.m3u8", media_file(b"#EXTM3U", content_type="audio/mpegurl")
    )
    server.route(
        "videos.example.com",
        "/manifest.mpd",
        media_file(b"<MPD/>", content_type="application/dash+xml"),
    )
    return server


async def make_registry(
    server: FakeServer, resolver: FakeResolver, config: dict[str, object] | None = None
) -> ProviderRegistry:
    rules = NetworkRules(local_networks=frozenset({ipaddress.ip_network("192.168.1.0/24")}))
    registry = ProviderRegistry(
        resolver=resolver, network_rules=rules, http_transport=server.transport
    )
    for cls in BUILTIN_PROVIDERS:
        registry.register(cls)
    if config is not None:
        await registry.configure("direct-url", config)
    await registry.enable("direct-url")
    return registry


async def test_resolve_item_probes_without_downloading(
    server: FakeServer, resolver: FakeResolver
) -> None:
    registry = await make_registry(server, resolver)
    accepted = await registry.accept_url("https://videos.example.com/films/Heat%20(1995).mp4")
    assert isinstance(accepted.provider, DirectUrlProvider)
    item = await accepted.provider.resolve_item(accepted.url)
    assert item.kind is ItemKind.VIDEO
    assert item.title == "Heat (1995)"
    assert item.size_bytes == len(BODY)
    assert [seen.method for seen in server.seen] == ["HEAD"]


async def test_probe_uses_content_disposition_safely(
    server: FakeServer, resolver: FakeResolver
) -> None:
    registry = await make_registry(server, resolver)
    provider, url = registry.find_for_url("https://videos.example.com/download")
    assert isinstance(provider, DirectUrlProvider)
    probe = await provider.probe(url)
    assert probe.filename == "evil.mkv"  # directory part dropped
    assert probe.kind is ItemKind.VIDEO  # octet-stream: decided by the extension


async def test_probe_follows_redirects(server: FakeServer, resolver: FakeResolver) -> None:
    registry = await make_registry(server, resolver)
    provider, url = registry.find_for_url("https://videos.example.com/moved")
    assert isinstance(provider, DirectUrlProvider)
    probe = await provider.probe(url)
    assert probe.url.host == "media.example.org"
    assert probe.kind is ItemKind.AUDIO


@pytest.mark.parametrize("path", ["/page.html", "/stream.m3u8", "/manifest.mpd"])
async def test_web_pages_and_manifests_are_not_media(
    server: FakeServer, resolver: FakeResolver, path: str
) -> None:
    registry = await make_registry(server, resolver)
    provider, url = registry.find_for_url(f"https://videos.example.com{path}")
    with pytest.raises(FetchError) as caught:
        await provider.resolve_item(url)
    assert caught.value.failure is FetchFailure.NOT_MEDIA


async def test_probe_falls_back_to_a_range_request(resolver: FakeResolver) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "HEAD":
            return httpx.Response(405)
        assert request.headers["range"] == "bytes=0-0"
        return httpx.Response(
            206,
            headers={"content-type": "video/webm", "content-range": "bytes 0-0/4242"},
            content=b"x",
        )

    server = FakeServer()
    server.route("videos.example.com", "/a.webm", handler)
    registry = await make_registry(server, resolver)
    provider, url = registry.find_for_url("https://videos.example.com/a.webm")
    item = await provider.resolve_item(url)
    assert item.size_bytes == 4242


async def test_http_errors_are_reported(server: FakeServer, resolver: FakeResolver) -> None:
    registry = await make_registry(server, resolver)
    provider, url = registry.find_for_url("https://videos.example.com/missing.mp4")
    with pytest.raises(FetchError) as caught:
        await provider.resolve_item(url)
    assert (caught.value.failure, caught.value.status) == (FetchFailure.HTTP_STATUS, 404)


async def test_size_limit_is_checked_before_downloading(
    server: FakeServer, resolver: FakeResolver
) -> None:
    big = media_file(b"", extra_headers={"content-length": str(3 * 1024 * 1024)})
    server.route("videos.example.com", "/big.mp4", big)
    registry = await make_registry(server, resolver, {"max_file_size_mib": 2})
    provider, url = registry.find_for_url("https://videos.example.com/big.mp4")
    with pytest.raises(FetchError) as caught:
        await provider.resolve_item(url)
    assert caught.value.failure is FetchFailure.TOO_LARGE


async def test_download_writes_partial_then_final_file(
    server: FakeServer, resolver: FakeResolver, tmp_path: Path
) -> None:
    registry = await make_registry(server, resolver)
    provider, url = registry.find_for_url("https://videos.example.com/films/Heat%20(1995).mp4")
    assert isinstance(provider, DirectUrlProvider)
    progress: list[tuple[int, int | None]] = []
    outcome = await provider.download(
        url,
        tmp_path,
        "Heat (1995).mp4",
        progress=lambda done, total: progress.append((done, total)),
    )
    assert outcome.path == tmp_path / "Heat (1995).mp4"
    assert outcome.path.read_bytes() == BODY
    assert not outcome.resumed
    assert not (tmp_path / "Heat (1995).mp4.part").exists()
    assert progress[-1] == (len(BODY), len(BODY))


async def test_download_resumes_a_partial_file(
    server: FakeServer, resolver: FakeResolver, tmp_path: Path
) -> None:
    (tmp_path / "Heat.mp4.part").write_bytes(BODY[:4000])
    (tmp_path / "Heat.mp4.part.validator").write_text('"v1"')
    registry = await make_registry(server, resolver)
    provider, url = registry.find_for_url("https://videos.example.com/films/Heat%20(1995).mp4")
    assert isinstance(provider, DirectUrlProvider)
    outcome = await provider.download(url, tmp_path, "Heat.mp4")
    assert outcome.resumed
    assert outcome.path.read_bytes() == BODY
    assert server.seen[-1].range == "bytes=4000-"
    assert server.seen[-1].if_range == '"v1"'
    assert server.seen[-1].accept_encoding == "identity"
    assert not (tmp_path / "Heat.mp4.part.validator").exists()


async def test_download_publishes_a_partial_file_that_is_already_complete(
    server: FakeServer, resolver: FakeResolver, tmp_path: Path
) -> None:
    (tmp_path / "Heat.mp4.part").write_bytes(BODY)
    (tmp_path / "Heat.mp4.part.validator").write_text('"v1"')
    registry = await make_registry(server, resolver)
    provider, url = registry.find_for_url("https://videos.example.com/films/Heat%20(1995).mp4")
    assert isinstance(provider, DirectUrlProvider)
    outcome = await provider.download(url, tmp_path, "Heat.mp4")
    assert outcome.resumed
    assert outcome.content_type is None
    assert outcome.path.read_bytes() == BODY
    assert not (tmp_path / "Heat.mp4.part").exists()


async def test_download_starts_over_after_an_unusable_range_answer(
    resolver: FakeResolver, tmp_path: Path
) -> None:
    def wrong_part(request: httpx.Request) -> httpx.Response:
        headers = {"content-type": "video/mp4", "content-range": f"bytes 0-9/{len(BODY)}"}
        return httpx.Response(206, headers=headers, content=BODY[:10])

    def gone(request: httpx.Request) -> httpx.Response:
        return httpx.Response(416, headers={"content-range": "bytes */100"})

    partial = tmp_path / "a.mp4.part"
    for handler, failure in [(wrong_part, FetchFailure.PROTOCOL), (gone, FetchFailure.HTTP_STATUS)]:
        partial.write_bytes(BODY[:4000])
        (tmp_path / "a.mp4.part.validator").write_text('"v1"')
        server = FakeServer()
        server.route("videos.example.com", "/a.mp4", handler)
        registry = await make_registry(server, resolver)
        provider, url = registry.find_for_url("https://videos.example.com/a.mp4")
        assert isinstance(provider, DirectUrlProvider)
        with pytest.raises(FetchError) as caught:
            await provider.download(url, tmp_path, "a.mp4")
        assert caught.value.failure is failure
        assert partial.stat().st_size == 0  # the next attempt starts from the beginning
        assert not (tmp_path / "a.mp4").exists()


async def test_download_restarts_when_the_server_ignores_ranges(
    server: FakeServer, resolver: FakeResolver, tmp_path: Path
) -> None:
    (tmp_path / "a.mp4.part").write_bytes(b"stale data")
    (tmp_path / "a.mp4.part.validator").write_text('"v1"')
    registry = await make_registry(server, resolver)
    provider, url = registry.find_for_url("https://videos.example.com/norange.mp4")
    assert isinstance(provider, DirectUrlProvider)
    outcome = await provider.download(url, tmp_path, "a.mp4")
    assert not outcome.resumed
    assert outcome.path.read_bytes() == BODY


async def test_download_never_replaces_existing_files(
    server: FakeServer, resolver: FakeResolver, tmp_path: Path
) -> None:
    (tmp_path / "Heat.mp4").write_bytes(b"original")
    registry = await make_registry(server, resolver)
    provider, url = registry.find_for_url("https://videos.example.com/films/Heat%20(1995).mp4")
    assert isinstance(provider, DirectUrlProvider)
    with pytest.raises(PathRejectedError) as caught:
        await provider.download(url, tmp_path, "Heat.mp4")
    assert caught.value.reason is PathRejection.ALREADY_EXISTS
    assert (tmp_path / "Heat.mp4").read_bytes() == b"original"


@pytest.mark.parametrize("name", ["../../escape.mp4", "/etc/escape.mp4", "..\\escape.mp4"])
async def test_download_file_name_cannot_leave_the_directory(
    server: FakeServer, resolver: FakeResolver, tmp_path: Path, name: str
) -> None:
    target = tmp_path / "downloads"
    target.mkdir()
    registry = await make_registry(server, resolver)
    provider, url = registry.find_for_url("https://videos.example.com/films/Heat%20(1995).mp4")
    assert isinstance(provider, DirectUrlProvider)
    outcome = await provider.download(url, target, name)
    assert outcome.path == target / "escape.mp4"
    assert not (tmp_path / "escape.mp4").exists()


async def test_download_refuses_a_symlinked_partial_file(
    server: FakeServer, resolver: FakeResolver, tmp_path: Path
) -> None:
    victim = tmp_path / "victim"
    victim.write_bytes(b"keep")
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    os.symlink(victim, downloads / "a.mp4.part")
    registry = await make_registry(server, resolver)
    provider, url = registry.find_for_url("https://videos.example.com/films/Heat%20(1995).mp4")
    assert isinstance(provider, DirectUrlProvider)
    with pytest.raises(PathRejectedError):
        await provider.download(url, downloads, "a.mp4")
    assert victim.read_bytes() == b"keep"


async def test_download_stops_at_the_size_limit_without_content_length(
    resolver: FakeResolver, tmp_path: Path
) -> None:
    async def endless() -> AsyncIterator[bytes]:
        for _ in range(4):
            yield b"x" * (1024 * 1024)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "video/mp4"}, content=endless())

    server = FakeServer()
    server.route("videos.example.com", "/live.mp4", handler)
    registry = await make_registry(server, resolver, {"max_file_size_mib": 2})
    provider, url = registry.find_for_url("https://videos.example.com/live.mp4")
    assert isinstance(provider, DirectUrlProvider)
    with pytest.raises(FetchError) as caught:
        await provider.download(url, tmp_path, "live.mp4")
    assert caught.value.failure is FetchFailure.TOO_LARGE
    assert not (tmp_path / "live.mp4").exists()


async def test_truncated_transfer_keeps_the_partial_for_resume(
    resolver: FakeResolver, tmp_path: Path
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "video/mp4", "content-length": "100"},
            content=b"x" * 60,
        )

    server = FakeServer()
    server.route("videos.example.com", "/cut.mp4", handler)
    registry = await make_registry(server, resolver)
    provider, url = registry.find_for_url("https://videos.example.com/cut.mp4")
    assert isinstance(provider, DirectUrlProvider)
    with pytest.raises((FetchError, httpx.HTTPError)):
        await provider.download(url, tmp_path, "cut.mp4")
    assert not (tmp_path / "cut.mp4").exists()


async def test_policy_scheme_ports_and_local_network(
    server: FakeServer, resolver: FakeResolver
) -> None:
    registry = await make_registry(server, resolver)
    for raw, reason in [
        ("https://videos.example.com:8443/a.mp4", UrlRejection.PORT_NOT_ALLOWED),
        ("http://192.168.1.20/a.mp4", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("http://127.0.0.1/a.mp4", UrlRejection.ADDRESS_NOT_ALLOWED),
    ]:
        with pytest.raises(UrlRejectedError) as caught:
            await registry.accept_url(raw)
        assert caught.value.reason is reason

    await registry.configure("direct-url", {"allow_local_network": True, "extra_ports": [8443]})
    await registry.accept_url("https://videos.example.com:8443/a.mp4")
    accepted = await registry.accept_url("http://192.168.1.20/a.mp4")
    assert str(accepted.addresses[0]) == "192.168.1.20"
    with pytest.raises(UrlRejectedError):
        await registry.accept_url("http://192.168.2.20/a.mp4")  # not listed
    with pytest.raises(UrlRejectedError):
        await registry.accept_url("http://192.168.1.20:8443/a.mp4")  # local ports: 80/443


async def test_downloads_need_a_rights_basis(server: FakeServer, resolver: FakeResolver) -> None:
    registry = await make_registry(server, resolver)
    provider, url = registry.find_for_url("https://videos.example.com/films/Heat%20(1995).mp4")
    item = await provider.resolve_item(url)
    assert registry.decide_download("direct-url", item, rights_basis=None).reason is (
        DownloadReason.RIGHTS_BASIS_REQUIRED
    )
    decision = registry.decide_download(
        "direct-url", item, rights_basis=RightsBasis.WRITTEN_PERMISSION
    )
    assert decision.permitted


async def test_fetch_checks_the_rights_basis_again(
    server: FakeServer, resolver: FakeResolver, tmp_path: Path
) -> None:
    registry = await make_registry(server, resolver)
    provider = registry.get("direct-url")
    film = "https://videos.example.com/films/Heat%20(1995).mp4"
    with pytest.raises(DownloadNotPermittedError, match="rights_basis_required"):
        await provider.fetch(DownloadRequest(film), tmp_path)
    assert not os.listdir(tmp_path)
    request = DownloadRequest(film, rights_basis=RightsBasis.RIGHTS_HOLDER)
    outcome = await provider.fetch(request, tmp_path)
    assert outcome.path == tmp_path / "Heat (1995).mp4"
    assert outcome.path.read_bytes() == BODY


async def test_config_validation(server: FakeServer, resolver: FakeResolver) -> None:
    from framehall.sources import ProviderConfigError

    registry = await make_registry(server, resolver)
    with pytest.raises(ProviderConfigError):
        await registry.configure("direct-url", {"extra_ports": [0]})
    with pytest.raises(ProviderConfigError):
        await registry.configure("direct-url", {"max_file_size_mib": 0})
