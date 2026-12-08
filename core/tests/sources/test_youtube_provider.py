"""YouTube provider: routing, listings, permissions and the yt-dlp boundary.

yt-dlp is replaced by a fake runner here (``test_youtube_runner.py`` runs
the real one); the egress proxy is real, so each call starts and stops one.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from framehall.sources import (
    Capability,
    DownloadNotPermittedError,
    DownloadRequest,
    InvalidCursorError,
    ItemUnavailableError,
    NetworkRules,
    NoProviderForUrlError,
    ProviderConfigError,
    ProviderContext,
    ProviderDisabledError,
    ProviderRegistry,
    RightsBasis,
    ToolPaths,
    validate_url,
)
from framehall.sources.egress import EgressProxy
from framehall.sources.http import FetchError, FetchFailure
from framehall.sources.paths import PathRejectedError, PathRejection
from framehall.sources.providers import BUILTIN_PROVIDERS
from framehall.sources.providers.youtube import YouTubeConfig, YouTubeProvider
from framehall.sources.providers.youtube.provider import EGRESS_HOSTS, file_stem
from framehall.sources.providers.youtube.runner import (
    DownloadResult,
    RunnerSettings,
    staging_directory,
)
from tests.sources.conftest import FakeResolver
from tests.sources.youtube_data import CHANNEL_ID, VIDEO_ID, listing, video


@dataclass
class FakeRunner:
    """Stands in for yt-dlp; records what the provider asked for."""

    infos: dict[str, dict[str, Any]] = field(default_factory=dict)
    calls: list[tuple[str, Any]] = field(default_factory=list)
    proxy_urls: list[str] = field(default_factory=list)
    settings: list[RunnerSettings] = field(default_factory=list)
    error: Exception | None = None

    def extract(self, url: str, *, items: tuple[int, int] | None = None) -> dict[str, Any]:
        self.calls.append(("extract", (url, items)))
        if self.error is not None:
            raise self.error
        if items is not None:
            playlist_id = url.rsplit("=", 1)[-1] if "list=" in url else "UUchannel"
            return listing(playlist_id, "Listing", items[0], items[1])
        return self.infos.get(url, video())

    def download(self, url: str, **options: Any) -> DownloadResult:
        self.calls.append(("download", (url, options)))
        directory: Path = options["directory"]
        path = directory / f"{options['stem']}.mkv"
        path.write_bytes(b"media")
        return DownloadResult(path=path, size_bytes=5)


def provider_class(runner: FakeRunner) -> type[YouTubeProvider]:
    def factory(proxy: EgressProxy, settings: RunnerSettings) -> FakeRunner:
        runner.proxy_urls.append(proxy.url)
        runner.settings.append(settings)
        return runner

    class TestYouTubeProvider(YouTubeProvider):
        runner_factory = staticmethod(factory)

    return TestYouTubeProvider


def make(
    runner: FakeRunner, resolver: FakeResolver, tmp_path: Path, **config: Any
) -> YouTubeProvider:
    context = ProviderContext(resolver=resolver, state_directory=tmp_path / "state")
    return provider_class(runner)(YouTubeConfig(**config), context)


def url(raw: str) -> Any:
    return validate_url(raw, YouTubeProvider.info.url_policy)


WATCH = f"https://www.youtube.com/watch?v={VIDEO_ID}"


async def test_registration_and_defaults(resolver: FakeResolver) -> None:
    registry = ProviderRegistry(resolver=resolver, network_rules=NetworkRules())
    for cls in BUILTIN_PROVIDERS:
        registry.register(cls)
    status = registry.status("youtube")
    assert not status.enabled  # disabled by default (PROVIDERS.md section 3)
    assert status.terms_url == "https://www.youtube.com/static?template=terms"
    assert Capability.DOWNLOAD in status.capabilities
    rules = YouTubeProvider.info.download_rules
    assert rules.rights_bases == {RightsBasis.RIGHTS_HOLDER, RightsBasis.WRITTEN_PERMISSION}
    assert not rules.open_licenses
    assert not rules.private_copy


async def test_urls_route_to_youtube_only_when_enabled(resolver: FakeResolver) -> None:
    registry = ProviderRegistry(resolver=resolver, network_rules=NetworkRules())
    for cls in BUILTIN_PROVIDERS:
        registry.register(cls)
    # Every provider is off: the answer names YouTube, so the user knows what
    # to turn on, and leaves it off.
    for raw in ("https://youtu.be/BaW_jenozKc", WATCH):
        with pytest.raises(ProviderDisabledError) as caught:
            registry.find_for_url(raw)
        assert caught.value.provider_id == "youtube"
    with pytest.raises(ProviderDisabledError):
        registry.get("youtube")
    await registry.configure("direct-url", {})
    await registry.enable("direct-url")
    await registry.configure("youtube", {})
    provider, _ = registry.find_for_url(WATCH)
    assert provider.info.id == "direct-url"  # YouTube still disabled
    await registry.enable("youtube")
    for raw in (WATCH, "https://youtu.be/BaW_jenozKc", "https://www.youtube.com/@BlenderStudio"):
        provider, _ = registry.find_for_url(raw)
        assert provider.info.id == "youtube"
    await registry.disable("direct-url")
    # Not a YouTube video, playlist or channel: only Direct URL would take it.
    with pytest.raises(ProviderDisabledError) as caught:
        registry.find_for_url("https://www.youtube.com/feed/subscriptions")
    assert caught.value.provider_id == "direct-url"
    with pytest.raises(NoProviderForUrlError):
        registry.find_for_url("ftp://www.youtube.com/watch?v=BaW_jenozKc")


async def test_items_formats_and_subtitles(resolver: FakeResolver, tmp_path: Path) -> None:
    runner = FakeRunner()
    provider = make(runner, resolver, tmp_path)
    item = await provider.resolve_item(url(f"https://youtu.be/{VIDEO_ID}?t=1"))
    assert item.external_id == VIDEO_ID
    assert provider.external_link(item) == WATCH
    assert [fmt.format_id for fmt in await provider.list_formats(item)] == ["18", "137", "140"]
    assert [track.language for track in await provider.list_subtitles(item)] == [
        "en",
        "en-orig",
        "en",
    ]
    # yt-dlp only ever sees canonical URLs built from the validated id.
    assert {call[1][0] for call in runner.calls} == {WATCH}
    assert all(proxy.startswith("http://framehall:") for proxy in runner.proxy_urls)
    assert runner.settings[0].cache_directory == tmp_path / "state" / "youtube" / "cache"


async def test_an_extractor_returning_another_video_is_refused(
    resolver: FakeResolver, tmp_path: Path
) -> None:
    runner = FakeRunner(infos={WATCH: video(id="otherVideo1")})
    provider = make(runner, resolver, tmp_path)
    with pytest.raises(FetchError) as caught:
        await provider.resolve_item(url(WATCH))
    assert caught.value.failure is FetchFailure.PROTOCOL


async def test_capabilities_check_the_link_kind(resolver: FakeResolver, tmp_path: Path) -> None:
    provider = make(FakeRunner(), resolver, tmp_path)
    with pytest.raises(ItemUnavailableError, match="not_a_video"):
        await provider.resolve_item(url("https://www.youtube.com/playlist?list=PLabcdefgh12345"))
    with pytest.raises(ItemUnavailableError, match="not_a_playlist"):
        await provider.list_playlist(url(WATCH))
    with pytest.raises(ItemUnavailableError, match="not_a_channel"):
        await provider.list_channel(url(WATCH))


async def test_playlist_paging(resolver: FakeResolver, tmp_path: Path) -> None:
    runner = FakeRunner()
    provider = make(runner, resolver, tmp_path, page_size=3)
    playlist = url("https://www.youtube.com/playlist?list=PLabcdefgh12345")
    first = await provider.list_playlist(playlist)
    assert [entry.external_id for entry in first.entries] == [
        "vid00000001",
        "vid00000002",
        "vid00000003",
    ]
    assert first.next_cursor == "4"
    third = await provider.list_playlist(playlist, cursor="7")
    assert [entry.external_id for entry in third.entries] == ["vid00000007"]
    assert third.next_cursor is None
    assert runner.calls[0] == (
        "extract",
        ("https://www.youtube.com/playlist?list=PLabcdefgh12345", (1, 4)),
    )
    for cursor in ("0", "-1", "abc", "²", "100001", "9" * 7):
        with pytest.raises(InvalidCursorError):
            await provider.list_playlist(playlist, cursor=cursor)


async def test_channel_listing_uses_the_videos_tab(resolver: FakeResolver, tmp_path: Path) -> None:
    runner = FakeRunner()
    provider = make(runner, resolver, tmp_path)
    page = await provider.list_channel(url(f"https://www.youtube.com/channel/{CHANNEL_ID}"))
    assert page.url == f"https://www.youtube.com/channel/{CHANNEL_ID}/videos"
    assert runner.calls[0][1][0] == f"https://www.youtube.com/channel/{CHANNEL_ID}/videos"


async def test_errors_from_yt_dlp_pass_through(resolver: FakeResolver, tmp_path: Path) -> None:
    runner = FakeRunner(error=ItemUnavailableError("private"))
    provider = make(runner, resolver, tmp_path)
    with pytest.raises(ItemUnavailableError, match="private"):
        await provider.resolve_item(url(WATCH))


async def test_the_egress_policy_carries_the_registry_rules(
    resolver: FakeResolver, tmp_path: Path
) -> None:
    """Security conditions (3): the proxy uses provider.url_policy from the registry."""
    rules = NetworkRules(denied_networks=frozenset())
    context = ProviderContext(resolver=resolver, network_rules=rules)
    provider = YouTubeProvider(YouTubeConfig(), context)
    policy = provider.egress_policy
    assert policy.network is rules
    assert policy.schemes == {"https"}
    assert policy.ports == frozenset({443})
    assert policy.hosts == EGRESS_HOSTS
    assert "example.com" not in policy.hosts


# Downloads


async def test_downloads_need_a_rights_basis(resolver: FakeResolver, tmp_path: Path) -> None:
    runner = FakeRunner()
    provider = make(runner, resolver, tmp_path)
    with pytest.raises(DownloadNotPermittedError, match="rights_basis_required"):
        await provider.download(VIDEO_ID, tmp_path, rights_basis=None)
    assert not [call for call in runner.calls if call[0] == "download"]


@pytest.mark.parametrize("basis", [RightsBasis.RIGHTS_HOLDER, RightsBasis.WRITTEN_PERMISSION])
async def test_downloads_with_a_rights_basis(
    resolver: FakeResolver, tmp_path: Path, basis: RightsBasis
) -> None:
    runner = FakeRunner()
    provider = make(runner, resolver, tmp_path, max_height=720, max_file_size_mib=10)
    outcome = await provider.download(VIDEO_ID, tmp_path, rights_basis=basis)
    assert outcome.path == tmp_path / f"Test video evil with control characters [{VIDEO_ID}].mkv"
    _, (download_url, options) = runner.calls[-1]
    assert download_url == WATCH
    assert options["max_bytes"] == 10 * 1024 * 1024
    assert "[height<=?720]" in options["format_spec"]
    assert "[has_drm!=?maybe]" in options["format_spec"]
    assert isinstance(options["cancel"], threading.Event)


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"availability": "private"}, "unavailable"),
        ({"formats": [{"format_id": "1", "has_drm": True}]}, "drm_protected"),
        ({"live_status": "is_upcoming", "release_timestamp": 4_102_444_800}, "not_yet_available"),
    ],
)
async def test_protections_come_before_the_rights_basis(
    resolver: FakeResolver, tmp_path: Path, changes: dict[str, Any], reason: str
) -> None:
    runner = FakeRunner(infos={WATCH: video(**changes)})
    provider = make(runner, resolver, tmp_path)
    with pytest.raises(DownloadNotPermittedError, match=reason):
        await provider.download(VIDEO_ID, tmp_path, rights_basis=RightsBasis.RIGHTS_HOLDER)


async def test_live_streams_are_not_downloaded(resolver: FakeResolver, tmp_path: Path) -> None:
    runner = FakeRunner(infos={WATCH: video(live_status="is_live")})
    provider = make(runner, resolver, tmp_path)
    with pytest.raises(FetchError) as caught:
        await provider.download(VIDEO_ID, tmp_path, rights_basis=RightsBasis.RIGHTS_HOLDER)
    assert caught.value.failure is FetchFailure.NOT_MEDIA


async def test_existing_files_are_never_reused(resolver: FakeResolver, tmp_path: Path) -> None:
    runner = FakeRunner()
    provider = make(runner, resolver, tmp_path)
    (tmp_path / "Mine.mp4").write_bytes(b"old")
    with pytest.raises(PathRejectedError) as caught:
        await provider.download(
            VIDEO_ID, tmp_path, rights_basis=RightsBasis.RIGHTS_HOLDER, filename="Mine"
        )
    assert caught.value.reason is PathRejection.ALREADY_EXISTS
    (tmp_path / "Other.mkv.part").write_bytes(b"not ours")
    outcome = await provider.download(
        VIDEO_ID, tmp_path, rights_basis=RightsBasis.RIGHTS_HOLDER, filename="Other"
    )
    assert outcome.path.name == "Other.mkv"


@pytest.mark.parametrize("video_id", ["../../etc/x", "short", "BaW_jenozKc\n", ""])
async def test_invalid_ids_never_reach_yt_dlp(
    resolver: FakeResolver, tmp_path: Path, video_id: str
) -> None:
    runner = FakeRunner()
    provider = make(runner, resolver, tmp_path)
    with pytest.raises(ItemUnavailableError, match="invalid_id"):
        await provider.download(video_id, tmp_path, rights_basis=RightsBasis.RIGHTS_HOLDER)
    assert runner.calls == []


def test_file_stems() -> None:
    assert file_stem("../../etc/passwd") == "passwd"
    assert file_stem("A: title? [abc]") == "A_ title_ [abc]"
    assert len(file_stem("x" * 400).encode()) <= 200
    assert file_stem("") == "download"
    assert file_stem("...") == "download"
    # Plain text: the stem never reaches yt-dlp's templates (review Y-1).
    assert file_stem("Clip ${HOME} %(id)s {x} [abc]") == "Clip ${HOME} %(id)s {x} [abc]"
    assert file_stem("v1.2 final") == "v1.2 final"


async def test_programs_come_from_server_configuration(
    resolver: FakeResolver, tmp_path: Path
) -> None:
    runner = FakeRunner()
    tools = ToolPaths(ffmpeg=Path("/opt/tools/ffmpeg"), deno=Path("/opt/tools/deno"))
    context = ProviderContext(resolver=resolver, state_directory=tmp_path / "state", tools=tools)
    provider = provider_class(runner)(YouTubeConfig(), context)
    library = tmp_path / "library"
    library.mkdir()
    await provider.download(VIDEO_ID, library, rights_basis=RightsBasis.RIGHTS_HOLDER)
    assert runner.settings[-1].ffmpeg == Path("/opt/tools/ffmpeg")
    assert runner.settings[-1].js_runtime == Path("/opt/tools/deno")
    _, (_, options) = runner.calls[-1]
    assert options["key"] == VIDEO_ID
    assert "+ba" in options["format_spec"]  # merging, because FFmpeg is configured
    with pytest.raises(ValueError, match="absolute"):
        ToolPaths(ffmpeg=Path("ffmpeg"))
    with pytest.raises(ValueError, match="absolute"):
        ToolPaths(deno=Path("/usr/bin/deno\n"))


async def test_download_directories_yt_dlp_would_expand_are_refused(
    resolver: FakeResolver, tmp_path: Path
) -> None:
    runner = FakeRunner()
    provider = make(runner, resolver, tmp_path)
    directory = tmp_path / "${HOME}"
    directory.mkdir()
    with pytest.raises(PathRejectedError) as caught:
        await provider.download(VIDEO_ID, directory, rights_basis=RightsBasis.RIGHTS_HOLDER)
    assert caught.value.reason is PathRejection.INVALID
    assert all(call[0] != "download" for call in runner.calls)


def test_format_selection(resolver: FakeResolver) -> None:
    provider = YouTubeProvider(YouTubeConfig(max_height=480), ProviderContext(resolver=resolver))
    merged = provider.format_spec(merge=True)
    single = provider.format_spec(merge=False)
    assert merged.startswith("bv*[height<=?480]")
    assert merged.endswith(single)
    assert "rtmp" not in merged
    assert "protocol~='^(https|m3u8_native|http_dash_segments)$'" in single


@pytest.mark.parametrize(
    "config",
    [
        # Programs come from server configuration only (security review Y-2).
        {"js_runtime_path": "/usr/bin/deno"},
        {"ffmpeg_path": "/usr/bin/ffmpeg"},
        {"page_size": 0},
        {"max_height": 100_000},
        {"cookies": "x"},
    ],
)
async def test_invalid_configuration(resolver: FakeResolver, config: dict[str, Any]) -> None:
    registry = ProviderRegistry(resolver=resolver, network_rules=NetworkRules())
    registry.register(YouTubeProvider)
    with pytest.raises(ProviderConfigError):
        await registry.configure("youtube", config)


async def test_self_test_reports_tools(resolver: FakeResolver) -> None:
    provider = YouTubeProvider(YouTubeConfig(), ProviderContext(resolver=resolver))
    checks = {check.name: check for check in await provider.self_test()}
    assert checks["yt_dlp"].detail == "yt-dlp 2026.12.06"
    assert checks["egress_proxy"].passed
    assert {"javascript_runtime", "ffmpeg"} <= set(checks)


async def test_partial_files_of_an_abandoned_download_are_removed(
    resolver: FakeResolver, tmp_path: Path
) -> None:
    provider = make(FakeRunner(), resolver, tmp_path)
    library = tmp_path / "library"
    staging = staging_directory(library, VIDEO_ID)
    staging.mkdir(parents=True)
    (staging / "download.f137.mp4.part").write_bytes(b"partial")
    outside = tmp_path / "outside.mkv"
    outside.write_bytes(b"keep")
    (staging / "link").symlink_to(outside)
    (library / "Other video.mkv").write_bytes(b"keep")
    await provider.discard_partial(VIDEO_ID, library)
    assert not staging.exists()
    assert outside.read_bytes() == b"keep"
    assert [path.name for path in library.iterdir()] == ["Other video.mkv"]
    await provider.discard_partial(VIDEO_ID, library)  # nothing left: no error
    with pytest.raises(PathRejectedError):
        await provider.discard_partial(VIDEO_ID, tmp_path / "$HOME")


async def test_fetch_for_the_download_manager(resolver: FakeResolver, tmp_path: Path) -> None:
    runner = FakeRunner()
    provider = make(runner, resolver, tmp_path)
    request = DownloadRequest(VIDEO_ID, rights_basis=RightsBasis.WRITTEN_PERMISSION)
    outcome = await provider.fetch(request, tmp_path)
    assert outcome.path == tmp_path / "download.mkv"
    _, (download_url, options) = runner.calls[-1]
    assert download_url == WATCH
    assert options["stem"] == "download"
    with pytest.raises(DownloadNotPermittedError):
        await provider.fetch(DownloadRequest(VIDEO_ID), tmp_path)
