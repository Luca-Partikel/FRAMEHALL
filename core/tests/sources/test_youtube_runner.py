"""yt-dlp runs for real, with fixture extractors, through the real egress proxy.

These tests close security review finding 2: whatever URL an extractor
tries, the connection goes through the proxy, which refuses internal,
metadata and attached-network targets before connecting. The connector that
stands in for the internet records every address the proxy connects to.
"""

from __future__ import annotations

import asyncio
import copy
import ipaddress
import os
import re
import shutil
import subprocess
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, ClassVar

import pytest
from structlog.testing import capture_logs
from yt_dlp.downloader.external import FFmpegFD  # type: ignore[import-untyped]
from yt_dlp.extractor.common import InfoExtractor  # type: ignore[import-untyped]
from yt_dlp.utils import DownloadError  # type: ignore[import-untyped]

from framehall.sources import NetworkRules, UrlPolicy, UrlRejectedError, UrlRejection
from framehall.sources.egress import EgressProxy
from framehall.sources.http import FetchError, FetchFailure
from framehall.sources.paths import PathRejectedError, PathRejection
from framehall.sources.providers.youtube.runner import (
    RunnerSettings,
    YtDlpRunner,
    _GuardedYoutubeDL,
    check_unexpanded,
    staging_directory,
)
from tests.sources.conftest import FakeResolver
from tests.sources.fake_internet import Internet, http_files

MEDIA = bytes(range(256)) * 8
FILES = {
    "/info.json": ("application/json", b'{"title": "Fixture video", "media": "/video.mp4"}'),
    "/video.mp4": ("video/mp4", MEDIA),
}

# Targets a fixture extractor fetches, by the id in its URL.
TARGETS = {
    "ok": "http://media.example.org/info.json",
    "metadata": "http://metadata.example.com/latest/meta-data/",
    "metadata-ip": "http://169.254.169.254/latest/meta-data/",
    "loopback": "http://127.0.0.1/",
    "docker-host": "http://host.docker.internal/",
    "lan": "http://lan.example.com/",
    "service-network": "http://service.example.com/",
    "rebind": "http://rebind.example.com/",
    "port": "http://media.example.org:2375/containers/json",
    "https-internal": "https://lan.example.com/",
}


class FixtureIE(InfoExtractor):  # type: ignore[misc]
    """Fetches one JSON document named by the URL, like a real extractor's API call."""

    IE_NAME = "framehall:fixture"
    _VALID_URL = r"https?://fixture\.example\.com/(?P<id>[a-z-]+)"
    _TESTS: ClassVar[list[Any]] = []

    def _real_extract(self, url: str) -> dict[str, Any]:
        name = self._match_id(url)
        data = self._download_json(TARGETS[name], name)
        return {
            "id": "abcdefghijk",
            "title": data["title"],
            "url": "http://media.example.org" + data["media"],
            "ext": "mp4",
            "protocol": "http",
        }


class FormatsIE(InfoExtractor):  # type: ignore[misc]
    """Offers formats that need programs yt-dlp would start on its own."""

    IE_NAME = "framehall:formats"
    _VALID_URL = r"https?://formats\.example\.com/(?P<id>[a-z0-9_]+)"
    _TESTS: ClassVar[list[Any]] = []

    def _real_extract(self, url: str) -> dict[str, Any]:
        protocol = self._match_id(url)
        if protocol == "split":
            return {
                "id": "abcdefghijk",
                "title": "Split",
                "formats": [
                    {
                        "format_id": "video",
                        "url": "http://media.example.org/v.mp4",
                        "ext": "mp4",
                        "protocol": "http",
                        "vcodec": "mp4v.20.9",
                        "acodec": "none",
                    },
                    {
                        "format_id": "audio",
                        "url": "http://media.example.org/a.m4a",
                        "ext": "m4a",
                        "protocol": "http",
                        "vcodec": "none",
                        "acodec": "mp4a.40.2",
                    },
                ],
            }
        return {
            "id": "abcdefghijk",
            "title": "Formats",
            "formats": [
                {
                    "format_id": protocol,
                    "url": "rtmp://media.example.org/live"
                    if protocol.startswith("rtmp")
                    else "http://media.example.org/video.m3u8",
                    "protocol": protocol,
                    "ext": "mp4",
                }
            ],
            "is_live": protocol == "m3u8",
        }


SERVICE_NETWORK = ipaddress.ip_network("172.18.0.0/16")
POLICY = UrlPolicy(
    schemes=frozenset({"http", "https"}),
    ports=frozenset({80, 443}),
    network=NetworkRules(connected_networks=frozenset({SERVICE_NETWORK})),
)


@pytest.fixture
async def internet() -> AsyncIterator[Internet]:
    net = Internet()
    await net.serve("93.184.215.15", 80, http_files(FILES))
    yield net
    await net.close()


@pytest.fixture
def ytdlp_resolver(resolver: FakeResolver) -> FakeResolver:
    resolver.answers["service.example.com"] = ["172.18.0.5"]
    resolver.answers["fixture.example.com"] = ["93.184.215.15"]
    return resolver


def mp4_files(directory: Path) -> list[Path]:
    return list(directory.glob("*.mp4"))


def settings() -> RunnerSettings:
    return RunnerSettings(extractors=(), extra_extractors=(FixtureIE, FormatsIE), socket_timeout=5)


async def run_extract(
    resolver: FakeResolver, internet: Internet, url: str, policy: UrlPolicy = POLICY
) -> dict[str, Any]:
    async with EgressProxy(policy, resolver=resolver, connector=internet.connect) as proxy:
        runner = YtDlpRunner(proxy.url, settings(), refusal=lambda: proxy.stats.last_refusal)
        return await asyncio.to_thread(runner.extract, url)


async def test_extraction_goes_through_the_proxy(
    ytdlp_resolver: FakeResolver, internet: Internet
) -> None:
    info = await run_extract(ytdlp_resolver, internet, "http://fixture.example.com/ok")
    assert info["title"] == "Fixture video"
    assert internet.calls == [("93.184.215.15", 80)]


@pytest.mark.parametrize(
    ("target", "reason"),
    [
        ("metadata", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("metadata-ip", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("loopback", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("docker-host", UrlRejection.INTERNAL_HOST),
        ("lan", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("service-network", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("rebind", UrlRejection.ADDRESS_NOT_ALLOWED),
        ("port", UrlRejection.PORT_NOT_ALLOWED),
        ("https-internal", UrlRejection.ADDRESS_NOT_ALLOWED),
    ],
)
async def test_internal_targets_are_never_connected(
    ytdlp_resolver: FakeResolver, internet: Internet, target: str, reason: UrlRejection
) -> None:
    with pytest.raises(UrlRejectedError) as caught:
        await run_extract(ytdlp_resolver, internet, f"http://fixture.example.com/{target}")
    assert caught.value.reason is reason
    assert internet.calls == []


async def test_the_egress_host_allowlist_holds(
    ytdlp_resolver: FakeResolver, internet: Internet
) -> None:
    from dataclasses import replace

    policy = replace(POLICY, hosts=frozenset({"googlevideo.com"}))
    with pytest.raises(UrlRejectedError) as caught:
        await run_extract(ytdlp_resolver, internet, "http://fixture.example.com/ok", policy)
    assert caught.value.reason is UrlRejection.HOST_NOT_ALLOWED
    assert internet.calls == []


async def test_only_the_named_extractors_run(
    ytdlp_resolver: FakeResolver, internet: Internet
) -> None:
    """No generic extractor: an unknown page is not fetched at all."""
    with pytest.raises(Exception) as caught:  # noqa: PT011 - the mapped error type is checked below
        await run_extract(ytdlp_resolver, internet, "http://media.example.org/page.html")
    assert getattr(caught.value, "reason", None) == "unsupported"
    assert internet.calls == []


async def download(
    resolver: FakeResolver,
    internet: Internet,
    directory: Path,
    *,
    url: str = "http://fixture.example.com/ok",
    max_bytes: int = 1024 * 1024,
    stem: str = "Fixture 100% [abcdefghijk]",
    format_spec: str = "best",
    runner_settings: RunnerSettings | None = None,
) -> Path:
    async with EgressProxy(POLICY, resolver=resolver, connector=internet.connect) as proxy:
        runner = YtDlpRunner(
            proxy.url, runner_settings or settings(), refusal=lambda: proxy.stats.last_refusal
        )
        result = await asyncio.to_thread(
            runner.download,
            url,
            directory=directory,
            key="abcdefghijk",
            stem=stem,
            format_spec=format_spec,
            max_bytes=max_bytes,
        )
    return result.path


def all_names(directory: Path) -> set[str]:
    return {str(path.relative_to(directory)) for path in directory.rglob("*")}


async def test_media_downloads_go_through_the_proxy(
    ytdlp_resolver: FakeResolver, internet: Internet, tmp_path: Path
) -> None:
    path = await download(ytdlp_resolver, internet, tmp_path)
    assert path == tmp_path / "Fixture 100% [abcdefghijk].mp4"
    assert path.read_bytes() == MEDIA
    assert set(internet.calls) == {("93.184.215.15", 80)}
    assert all_names(tmp_path) == {path.name}  # the staging directory is gone


async def test_the_size_limit_holds(
    ytdlp_resolver: FakeResolver, internet: Internet, tmp_path: Path
) -> None:
    with pytest.raises(FetchError) as caught:
        await download(ytdlp_resolver, internet, tmp_path, max_bytes=1000)
    assert caught.value.failure is FetchFailure.TOO_LARGE
    assert not mp4_files(tmp_path)
    # Partial files stay in the staging directory only, for the next attempt.
    staging = staging_directory(tmp_path, "abcdefghijk")
    assert {name.split("/")[0] for name in all_names(tmp_path)} == {staging.name}
    assert re.fullmatch(r"framehall-[0-9a-f]{32}", staging.name)


@pytest.mark.parametrize(
    "stem",
    [
        "Clip ${FRAMEHALL_PROBE_SECRET} [abcdefghijk]",
        "Clip $FRAMEHALL_PROBE_SECRET [abcdefghijk]",
        "Clip $$FRAMEHALL_PROBE_SECRET %(id)s %% [abcdefghijk]",
        "~ Clip [abcdefghijk]",
    ],
)
async def test_titles_are_never_expanded_with_the_environment(
    ytdlp_resolver: FakeResolver,
    internet: Internet,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stem: str,
) -> None:
    """Security review Y-1: yt-dlp expands ``$VAR`` and ``~`` in its templates."""
    monkeypatch.setenv("FRAMEHALL_PROBE_SECRET", "postgresql://framehall:hunter2@db")
    path = await download(ytdlp_resolver, internet, tmp_path, stem=stem)
    assert path == tmp_path / f"{stem}.mp4"
    assert all_names(tmp_path) == {path.name}
    assert not any("hunter2" in name for name in all_names(tmp_path))


async def test_a_directory_valued_variable_writes_nothing_elsewhere(
    ytdlp_resolver: FakeResolver,
    internet: Internet,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    library = tmp_path / "library"
    elsewhere = tmp_path / "elsewhere"
    library.mkdir()
    elsewhere.mkdir()
    monkeypatch.setenv("PROBE_DIR", f"{elsewhere}/")
    path = await download(ytdlp_resolver, internet, library, stem="${PROBE_DIR} [abcdefghijk]")
    assert path == library / "${PROBE_DIR} [abcdefghijk].mp4"
    assert list(elsewhere.iterdir()) == []
    with pytest.raises(FetchError):
        await download(ytdlp_resolver, internet, library, stem="${PROBE_DIR} x", max_bytes=10)
    assert list(elsewhere.iterdir()) == []


@pytest.mark.parametrize("name", ["$HOME", "a${PROBE_DIR}b"])
async def test_download_directories_that_yt_dlp_would_expand_are_refused(
    ytdlp_resolver: FakeResolver, internet: Internet, tmp_path: Path, name: str
) -> None:
    directory = tmp_path / name
    directory.mkdir()
    with pytest.raises(PathRejectedError) as caught:
        await download(ytdlp_resolver, internet, directory)
    assert caught.value.reason is PathRejection.INVALID
    assert internet.calls == []
    assert list(directory.iterdir()) == []
    with pytest.raises(PathRejectedError):
        check_unexpanded(Path("~/videos"))


@pytest.mark.parametrize("stem", ["", "../escape", "a/b", ".hidden", "a\\b"])
async def test_unsafe_stems_are_refused(
    ytdlp_resolver: FakeResolver, internet: Internet, tmp_path: Path, stem: str
) -> None:
    with pytest.raises(ValueError, match="safe file name"):
        await download(ytdlp_resolver, internet, tmp_path, stem=stem)
    assert internet.calls == []


async def test_an_existing_file_is_never_replaced(
    ytdlp_resolver: FakeResolver, internet: Internet, tmp_path: Path
) -> None:
    existing = tmp_path / "Fixture 100% [abcdefghijk].mp4"
    existing.symlink_to(tmp_path / "target-of-a-planted-link")
    with pytest.raises(PathRejectedError) as caught:
        await download(ytdlp_resolver, internet, tmp_path)
    assert caught.value.reason is PathRejection.ALREADY_EXISTS
    assert not (tmp_path / "target-of-a-planted-link").exists()


def test_the_merger_reads_local_files_only() -> None:
    """Security review Y-3: ``-protocol_whitelist file`` before every ``-i``."""
    from yt_dlp.postprocessor.ffmpeg import FFmpegMergerPP  # type: ignore[import-untyped]

    runner = YtDlpRunner("http://framehall:x@127.0.0.1:9", settings())
    with runner._youtube_dl(runner._params(_messages())) as ydl:
        merger = FFmpegMergerPP(ydl)
        for number in (1, 2):
            arguments = merger._configuration_args("ffmpeg", [f"_i{number}", "_i"])
            assert arguments == ["-protocol_whitelist", "file"]


def make_split_media(media: Path) -> dict[str, tuple[str, bytes]]:
    """A tiny video-only MP4 and audio-only M4A, made by FFmpeg."""
    media.mkdir()
    for name, source, codec in (
        ("v.mp4", "color=c=black:s=16x16:d=0.2", ["-c:v", "mpeg4", "-an"]),
        ("a.m4a", "anullsrc=r=8000:cl=mono", ["-t", "0.2", "-c:a", "aac", "-vn"]),
    ):
        subprocess.run(  # noqa: S603 - fixed arguments
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, *codec, str(media / name)],  # noqa: S607
            check=True,
        )
    return {
        "/v.mp4": ("video/mp4", (media / "v.mp4").read_bytes()),
        "/a.m4a": ("audio/mp4", (media / "a.m4a").read_bytes()),
    }


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs FFmpeg")
async def test_separate_video_and_audio_are_merged_in_the_staging_directory(
    ytdlp_resolver: FakeResolver, tmp_path: Path
) -> None:
    files = await asyncio.to_thread(make_split_media, tmp_path / "media")
    net = Internet()
    await net.serve("93.184.215.15", 80, http_files(files))
    library = tmp_path / "library"
    library.mkdir()
    try:
        path = await download(
            ytdlp_resolver,
            net,
            library,
            url="http://formats.example.com/split",
            stem="Merged ${HOME} [abcdefghijk]",
            format_spec="video+audio",
            runner_settings=replace(settings(), ffmpeg=Path(str(shutil.which("ffmpeg")))),
        )
    finally:
        await net.close()
    assert path.parent == library
    assert path.name.startswith("Merged ${HOME} [abcdefghijk].")
    assert path.suffix in {".mkv", ".mp4"}
    assert all_names(library) == {path.name}
    assert set(net.calls) == {("93.184.215.15", 80)}


@contextmanager
def held_and_moved(folder: Path, elsewhere: Path) -> Iterator[Path]:
    """``/proc/<pid>/fd/<n>`` of ``folder``, which is then moved away and
    replaced by a link to ``elsewhere`` (DJ-7c: the download manager hands
    providers such a path of the work directory it holds open)."""
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        folder.rename(folder.with_name("moved"))
        folder.symlink_to(elsewhere, target_is_directory=True)
        yield Path(f"/proc/{os.getpid()}/fd/{fd}")
    finally:
        os.close(fd)


async def test_downloads_stay_in_a_held_folder_that_was_moved(
    ytdlp_resolver: FakeResolver, internet: Internet, tmp_path: Path
) -> None:
    work, elsewhere = tmp_path / "work", tmp_path / "elsewhere"
    work.mkdir()
    elsewhere.mkdir()
    with held_and_moved(work, elsewhere) as directory:
        path = await download(ytdlp_resolver, internet, directory)
        assert path == directory / "Fixture 100% [abcdefghijk].mp4"
    assert (tmp_path / "moved" / path.name).read_bytes() == MEDIA
    assert all_names(tmp_path / "moved") == {path.name}
    assert list(elsewhere.iterdir()) == []


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs FFmpeg")
async def test_ffmpeg_merges_inside_a_held_folder_that_was_moved(
    ytdlp_resolver: FakeResolver, tmp_path: Path
) -> None:
    """FFmpeg, a child process, reaches the folder through its parent's descriptor."""
    files = await asyncio.to_thread(make_split_media, tmp_path / "media")
    net = Internet()
    await net.serve("93.184.215.15", 80, http_files(files))
    work, elsewhere = tmp_path / "work", tmp_path / "elsewhere"
    work.mkdir()
    elsewhere.mkdir()
    try:
        with held_and_moved(work, elsewhere) as directory:
            path = await download(
                ytdlp_resolver,
                net,
                directory,
                url="http://formats.example.com/split",
                format_spec="video+audio",
                runner_settings=replace(settings(), ffmpeg=Path(str(shutil.which("ffmpeg")))),
            )
    finally:
        await net.close()
    assert all_names(tmp_path / "moved") == {path.name}
    assert path.suffix in {".mkv", ".mp4"}
    assert list(elsewhere.iterdir()) == []


@pytest.mark.parametrize("protocol", ["rtmp", "m3u8", "rtmp_ffmpeg"])
async def test_programs_that_connect_on_their_own_never_start(
    ytdlp_resolver: FakeResolver, internet: Internet, tmp_path: Path, protocol: str
) -> None:
    with pytest.raises(FetchError):
        await download(
            ytdlp_resolver, internet, tmp_path, url=f"http://formats.example.com/{protocol}"
        )
    assert internet.calls == []


def test_external_downloaders_are_disabled_everywhere(tmp_path: Path) -> None:
    """Also where yt-dlp creates FFmpegFD itself (HLS fallback)."""
    with _GuardedYoutubeDL({"quiet": True}) as ydl:
        downloader = FFmpegFD(ydl, ydl.params)
        with pytest.raises(DownloadError, match="External downloaders are disabled"):
            downloader.real_download(str(tmp_path / "x.mp4"), {"url": "http://media.example.org/"})


def test_no_plugins_are_loaded() -> None:
    from yt_dlp import globals as ytdlp_globals  # type: ignore[import-untyped]

    assert ytdlp_globals.plugin_dirs.value == []


async def test_messages_and_the_proxy_password_are_never_logged(
    ytdlp_resolver: FakeResolver, internet: Internet
) -> None:
    with capture_logs() as logs:
        async with EgressProxy(
            POLICY, resolver=ytdlp_resolver, connector=internet.connect
        ) as proxy:
            password = proxy.url.split("@")[0].rsplit(":", 1)[1]
            runner = YtDlpRunner(proxy.url, settings(), refusal=lambda: proxy.stats.last_refusal)
            await asyncio.to_thread(runner.extract, "http://fixture.example.com/ok")
            with pytest.raises(UrlRejectedError):
                await asyncio.to_thread(runner.extract, "http://fixture.example.com/metadata")
    text = repr(logs)
    assert password not in text
    assert "fixture.example.com" not in text
    assert "Fixture video" not in text


async def test_no_proxy_settings_do_not_open_a_way_around_the_proxy(
    ytdlp_resolver: FakeResolver, internet: Internet, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The standard library skips proxies for hosts in NO_PROXY; yt-dlp here never does."""
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "localhost,127.0.0.1,media.example.org,.example.com")
    with pytest.raises(UrlRejectedError):
        await run_extract(ytdlp_resolver, internet, "http://fixture.example.com/loopback")
    info = await run_extract(ytdlp_resolver, internet, "http://fixture.example.com/ok")
    assert info["title"] == "Fixture video"
    assert internet.calls == [("93.184.215.15", 80)]


def test_sockets_open_only_to_the_current_proxy() -> None:
    from framehall.sources.providers.youtube.runner import _proxy_only_connection

    with pytest.raises(OSError, match="outside the egress proxy"):
        _proxy_only_connection(("93.184.215.15", 80), timeout=1)
    runner = YtDlpRunner("http://framehall:x@127.0.0.1:9", settings())
    with runner._only_through_proxy(), pytest.raises(OSError, match="outside the egress proxy"):
        _proxy_only_connection(("127.0.0.1", 80), timeout=1)


def test_only_the_built_in_request_handlers_are_used() -> None:
    runner = YtDlpRunner("http://framehall:x@127.0.0.1:9", settings())
    with runner._youtube_dl(runner._params(_messages())) as ydl:
        assert set(ydl._request_director.handlers) <= {"Urllib", "Websockets"}
        assert "Urllib" in ydl._request_director.handlers


def _messages() -> Any:
    from framehall.sources.providers.youtube.runner import _Messages

    return _Messages()


def _format(format_id: str, protocol: str, **fields: Any) -> dict[str, Any]:
    return {
        "format_id": format_id,
        "url": f"https://r1.googlevideo.com/{format_id}",
        "protocol": protocol,
        "ext": "mp4",
        "vcodec": "avc1",
        "acodec": "mp4a",
        **fields,
    }


SELECTION_INFO: dict[str, Any] = {
    "id": "BaW_jenozKc",
    "title": "Formats",
    "extractor": "youtube",
    "extractor_key": "Youtube",
    "webpage_url": "https://www.youtube.com/watch?v=BaW_jenozKc",
    "formats": [
        _format("18", "https", height=360, width=640, tbr=500),
        _format("137", "https", height=1080, width=1920, acodec="none", tbr=4500),
        _format("299", "https", height=1080, width=1920, acodec="none", tbr=6000, has_drm=True),
        _format(
            "maybe", "https", height=1080, width=1920, acodec="none", tbr=9999, has_drm="maybe"
        ),
        _format("400", "rtmp", height=1080, width=1920, acodec="none", tbr=9000),
        _format("hls", "m3u8", height=1080, width=1920, acodec="none", tbr=8000),
        _format("dash-720", "http_dash_segments", height=720, width=1280, acodec="none", tbr=3000),
        _format("140", "https", vcodec="none", ext="m4a", tbr=128),
        _format("251", "rtmp", vcodec="none", ext="webm", tbr=160),
    ],
}


@pytest.mark.parametrize(
    ("max_height", "merge", "selected"),
    [
        (1080, True, "137+140"),
        (720, True, "dash-720+140"),
        (480, True, "18"),
        (1080, False, "18"),
    ],
)
def test_the_provider_format_selection_with_yt_dlp(
    max_height: int, merge: bool, selected: str
) -> None:
    """No DRM (also not "maybe"), no RTMP, no FFmpeg-only HLS, within the height."""
    from framehall.sources import ProviderContext
    from framehall.sources.providers.youtube import YouTubeConfig, YouTubeProvider
    from framehall.sources.providers.youtube.runner import _Messages

    provider = YouTubeProvider(YouTubeConfig(max_height=max_height), ProviderContext())
    params = {"format": provider.format_spec(merge=merge), "logger": _Messages(), "simulate": True}
    with _GuardedYoutubeDL(params) as ydl:
        result = ydl.process_ie_result(copy.deepcopy(SELECTION_INFO), download=False)
    assert result["format_id"] == selected
