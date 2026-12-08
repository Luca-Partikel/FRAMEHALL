"""MediathekView provider: import, search, items, permissions and downloads."""

from __future__ import annotations

import ipaddress
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from framehall.jobs.types import PermanentJobError
from framehall.sources import (
    Availability,
    DownloadNotPermittedError,
    DownloadReason,
    DownloadRequest,
    InvalidCursorError,
    ItemNotFoundError,
    NetworkRules,
    ProviderConfigError,
    ProviderDisabledError,
    ProviderNotReadyError,
    ProviderRegistry,
    RemoteItem,
    SearchQuery,
    UrlRejectedError,
)
from framehall.sources import jobs as source_jobs
from framehall.sources.http import FetchError, FetchFailure
from framehall.sources.providers import BUILTIN_PROVIDERS, MediathekViewProvider
from framehall.sources.providers.mediathekview import Quality
from framehall.sources.providers.mediathekview.filmlist import FilmlistError
from framehall.sources.subscriptions.jobtypes import (
    ListResult,
    MonitorAction,
    MonitorPayload,
    ResolveFailure,
    ResolveRequest,
    ResolveResult,
)
from framehall.sources.subscriptions.model import SubscriptionKind
from framehall.sources.tasktypes import (
    LookupPayload,
    LookupResult,
    RefreshPayload,
    SourceRefreshResult,
    SourceSearchTerms,
    SourceTaskKind,
)
from tests.sources.conftest import FakeResolver
from tests.sources.fake_http import FakeServer, media_file
from tests.sources.mediathekview_data import SAMPLE, T0, filmlist_xz

NOW = datetime.fromtimestamp(T0, UTC) + timedelta(hours=1)
LIST_PATH = "/Filmliste-akt.xz"
CONFIRMED = {"private_copy_confirmed_by": "admin", "private_copy_confirmed_at": NOW.isoformat()}


@pytest.fixture
def server() -> FakeServer:
    server = FakeServer()
    server.route(
        "liste.mediathekview.de",
        LIST_PATH,
        media_file(filmlist_xz(SAMPLE), content_type="application/x-xz"),
    )
    for path in (
        "/tatort/folge1_1920x1080.mp4",
        "/tatort/folge1_1280x720.mp4",
        "/tatort/folge2.mp4",
        "/orf/zib2.mp4",
    ):
        server.route("media.example.org", path, media_file(path.encode() * 100))
    server.route(
        "media.example.org",
        "/wdr/master.m3u8",
        media_file(b"#EXTM3U", content_type="application/vnd.apple.mpegurl"),
    )
    return server


@pytest.fixture
def mv_resolver(resolver: FakeResolver) -> FakeResolver:
    resolver.answers["liste.mediathekview.de"] = ["93.184.215.20"]
    resolver.answers["mediathekviewweb.de"] = ["93.184.215.21"]
    resolver.answers["mserver.lan.example"] = ["192.168.1.30"]
    return resolver


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


async def make(
    server: FakeServer,
    resolver: FakeResolver,
    state: Path | None,
    config: dict[str, object] | None = None,
    clock: Clock | None = None,
) -> tuple[ProviderRegistry, MediathekViewProvider]:
    registry = ProviderRegistry(
        resolver=resolver,
        network_rules=NetworkRules(
            local_networks=frozenset({ipaddress.ip_network("192.168.1.0/24")})
        ),
        http_transport=server.transport,
        state_directory=state,
        clock=clock or Clock(),
    )
    for cls in BUILTIN_PROVIDERS:
        registry.register(cls)
    await registry.configure("mediathekview", config or {})
    await registry.enable("mediathekview")
    provider = registry.get("mediathekview")
    assert isinstance(provider, MediathekViewProvider)
    return registry, provider


async def imported(
    server: FakeServer, resolver: FakeResolver, tmp_path: Path, **config: object
) -> tuple[ProviderRegistry, MediathekViewProvider]:
    registry, provider = await make(server, resolver, tmp_path, dict(config))
    result = await provider.refresh()
    assert result.updated
    return registry, provider


async def find(provider: MediathekViewProvider, title: str) -> RemoteItem:
    page = await provider.search(SearchQuery(text=title, include_future=True))
    matches = [item for item in page.items if item.title == title]
    assert matches, title
    return matches[0]


# Tasks in the downloader (WP-S9)


async def test_refreshes_and_searches_run_as_downloader_tasks(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    registry, _ = await make(server, mv_resolver, tmp_path)
    task_id = uuid.uuid4()
    refreshed = await source_jobs.refresh(
        RefreshPayload(task_id=task_id, provider_id="mediathekview"), registry
    )
    assert refreshed.updated
    assert refreshed.entries == len(SAMPLE)
    found = await source_jobs.lookup(
        LookupPayload(
            task_id=task_id,
            kind=SourceTaskKind.SEARCH,
            provider_id="mediathekview",
            search=SourceSearchTerms(series="Tatort"),
        ),
        registry,
    )
    assert isinstance(found, LookupResult)
    assert found.items[0].title == "Borowski und das Haus am Meer"
    assert (found.items[0].channel, found.items[0].series) == ("ARD", "Tatort")
    # What Core reads back: strict JSON, every item a RemoteItem again.
    assert LookupResult.model_validate_json(found.model_dump_json(), strict=True) == found
    again = await source_jobs.refresh(
        RefreshPayload(task_id=task_id, provider_id="mediathekview"), registry
    )
    assert again == SourceRefreshResult(updated=True, entries=len(SAMPLE))  # forced: asked for


async def test_only_the_film_list_backend_has_an_index_to_refresh(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    registry, provider = await make(server, mv_resolver, tmp_path, {"backend": "mediathekviewweb"})
    assert not provider.has_index
    with pytest.raises(PermanentJobError) as caught:
        await source_jobs.refresh(
            RefreshPayload(task_id=uuid.uuid4(), provider_id="mediathekview"), registry
        )
    assert caught.value.code == "refresh_not_offered"


# Import


async def test_refresh_imports_the_film_list(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    _, provider = await make(server, mv_resolver, tmp_path)
    result = await provider.refresh()
    assert result.updated
    assert result.info is not None
    assert result.info.entries == len(SAMPLE)
    assert result.info.source == "https://liste.mediathekview.de/Filmliste-akt.xz"
    request = server.seen[0]
    assert (request.method, request.host, request.path) == (
        "GET",
        "liste.mediathekview.de",
        LIST_PATH,
    )
    assert request.accept_encoding == "identity"
    assert sorted(path.name for path in (tmp_path / "mediathekview").iterdir()) == [
        "filmlist.sqlite3"
    ]


async def test_refresh_waits_for_the_interval(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    clock = Clock()
    _, provider = await make(server, mv_resolver, tmp_path, {"refresh_interval_hours": 6}, clock)
    assert (await provider.refresh()).updated
    clock.now += timedelta(hours=5)
    assert not (await provider.refresh()).updated
    assert (await provider.refresh(force=True)).updated
    clock.now += timedelta(hours=7)
    assert (await provider.refresh()).updated
    assert len(server.seen) == 3


async def test_a_failed_import_keeps_the_previous_index(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    _, provider = await imported(server, mv_resolver, tmp_path)
    server.route("liste.mediathekview.de", LIST_PATH, media_file(filmlist_xz(SAMPLE)[:-50]))
    with pytest.raises(FilmlistError):
        await provider.refresh(force=True)
    page = await provider.search(SearchQuery(text="Borowski"))
    assert len(page.items) == 1
    assert sorted(path.name for path in (tmp_path / "mediathekview").iterdir()) == [
        "filmlist.sqlite3"
    ]


async def test_list_size_limit(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    big = bytes(range(256)) * 8192  # 2 MiB that does not compress
    server.route("liste.mediathekview.de", LIST_PATH, media_file(big))
    _, provider = await make(server, mv_resolver, tmp_path, {"max_filmlist_size_mib": 1})
    with pytest.raises(FetchError) as caught:
        await provider.refresh()
    assert caught.value.failure is FetchFailure.TOO_LARGE


async def test_channel_selection_and_own_mserver(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    server.route("mserver.lan.example", "/filme.xz", media_file(filmlist_xz(SAMPLE)))
    config: dict[str, object] = {
        "filmlist_url": "http://mserver.lan.example/filme.xz",
        "channels": ["ZDF", "3Sat"],
    }
    _, provider = await make(server, mv_resolver, tmp_path, config)
    with pytest.raises(UrlRejectedError):  # local network not allowed by default
        await provider.refresh()
    _, provider = await make(server, mv_resolver, tmp_path, {**config, "allow_local_network": True})
    result = await provider.refresh()
    assert result.info is not None
    assert result.info.entries == 2


async def test_not_ready_without_index_or_state_directory(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    _, provider = await make(server, mv_resolver, tmp_path)
    with pytest.raises(ProviderNotReadyError):
        await provider.search(SearchQuery(text="tatort"))
    _, provider = await make(server, mv_resolver, None)
    with pytest.raises(ProviderNotReadyError):
        await provider.refresh()


# Search and items


async def test_search_returns_items(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    _, provider = await imported(server, mv_resolver, tmp_path)
    page = await provider.search(SearchQuery(series="Tatort"))
    assert page.total == 2
    first = page.items[0]
    assert first.provider_id == "mediathekview"
    assert first.title == "Borowski und das Haus am Meer"
    assert first.url == "https://www.ardmediathek.de/video/tatort/folge1"
    assert (first.channel, first.series) == ("ARD", "Tatort")
    assert first.duration_seconds == 5310
    assert first.private_copy_eligible
    assert first.availability is Availability.AVAILABLE  # country unknown
    assert provider.external_link(first) == first.url
    assert await provider.get_item(first.external_id) == first


async def test_paging(server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path) -> None:
    _, provider = await imported(server, mv_resolver, tmp_path, page_size=3)
    first = await provider.search(SearchQuery())
    assert len(first.items) == 3
    assert first.next_cursor == "3"
    second = await provider.search(SearchQuery(), cursor=first.next_cursor)
    assert second.next_cursor == "6"
    last = await provider.search(SearchQuery(), cursor=second.next_cursor)
    assert last.next_cursor is None
    for cursor in ("-1", "abc", "99999999", "10001", "\u00b2", "+3", " 3", "\u0663"):
        with pytest.raises(InvalidCursorError):
            await provider.search(SearchQuery(), cursor=cursor)


async def test_unknown_items(server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path) -> None:
    _, provider = await imported(server, mv_resolver, tmp_path)
    for external_id in ("0" * 32, "../../etc/passwd", "", "A" * 32):
        with pytest.raises(ItemNotFoundError):
            await provider.get_item(external_id)


async def test_geo_restrictions_follow_the_server_country(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    _, provider = await imported(server, mv_resolver, tmp_path, server_country="fr")
    tatort = await find(provider, "Borowski und das Haus am Meer")  # DE-AT-CH
    assert tatort.availability is Availability.GEO_BLOCKED
    _, provider = await make(server, mv_resolver, tmp_path, {"server_country": "AT"})
    assert (await find(provider, "Borowski und das Haus am Meer")).availability is (
        Availability.AVAILABLE
    )
    assert (await find(provider, "ZIB 2")).availability is Availability.AVAILABLE


async def test_formats_and_subtitles(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    _, provider = await imported(server, mv_resolver, tmp_path)
    tatort = await find(provider, "Borowski und das Haus am Meer")
    formats = await provider.list_formats(tatort)
    assert [(item.format_id, item.container) for item in formats] == [
        ("low", "mp4"),
        ("normal", "mp4"),
        ("hd", "mp4"),
    ]
    assert formats[1].filesize_bytes == 1700 * 1024 * 1024
    subtitles = await provider.list_subtitles(tatort)
    assert [(track.language, track.format) for track in subtitles] == [("de", "ttml")]
    arte = await find(provider, "Le mystère des pyramides")
    assert [(track.language, track.format) for track in await provider.list_subtitles(arte)] == [
        ("fr", "vtt")
    ]
    murot = await find(provider, "Murot und das Murmeltier")
    assert await provider.list_subtitles(murot) == []


# Download permission and downloads


async def test_download_decisions(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    registry, provider = await imported(server, mv_resolver, tmp_path, server_country="DE")

    async def reason(title: str) -> DownloadReason:
        item = await find(provider, title)
        return registry.decide_download("mediathekview", item, rights_basis=None).reason

    assert (
        await reason("Borowski und das Haus am Meer") is DownloadReason.PRIVATE_COPY_NOT_CONFIRMED
    )
    assert await reason("ZIB 2") is DownloadReason.GEO_BLOCKED  # AT only
    await registry.configure("mediathekview", {"server_country": "DE", **CONFIRMED})
    provider = registry.get("mediathekview")  # type: ignore[assignment]
    assert await reason("Borowski und das Haus am Meer") is DownloadReason.PRIVATE_COPY
    assert await reason("Kulturzeit aus München") is DownloadReason.PRIVATE_COPY  # 3sat
    assert await reason("Le mystère des pyramides") is DownloadReason.PRIVATE_COPY  # ARTE
    assert await reason("Vorschau: Länderspiel") is DownloadReason.NOT_YET_AVAILABLE
    await registry.configure("mediathekview", {"server_country": "AT", **CONFIRMED})
    provider = registry.get("mediathekview")  # type: ignore[assignment]
    assert await reason("ZIB 2") is DownloadReason.NOT_PERMITTED_BY_OPERATOR  # ORF: link only
    await registry.disable("mediathekview")
    item = await find(provider, "Borowski und das Haus am Meer")
    assert registry.decide_download("mediathekview", item, rights_basis=None).reason is (
        DownloadReason.PRIVATE_COPY_NOT_CONFIRMED
    )


async def test_download_needs_the_confirmation(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    _, provider = await imported(server, mv_resolver, tmp_path / "state", server_country="DE")
    tatort = await find(provider, "Borowski und das Haus am Meer")
    with pytest.raises(DownloadNotPermittedError) as caught:
        await provider.download(tatort.external_id, tmp_path)
    assert caught.value.reason == "private_copy_not_confirmed"
    assert not [request for request in server.seen if request.host == "media.example.org"]


async def test_confirmed_download_in_the_chosen_quality(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    state, target = tmp_path / "state", tmp_path / "library"
    target.mkdir()
    _, provider = await imported(server, mv_resolver, state, server_country="DE", **CONFIRMED)
    tatort = await find(provider, "Borowski und das Haus am Meer")
    outcome = await provider.download(tatort.external_id, target)
    assert outcome.path == target / "Tatort - Borowski und das Haus am Meer.mp4"
    assert outcome.path.read_bytes() == b"/tatort/folge1_1920x1080.mp4" * 100
    normal = await provider.download(
        tatort.external_id, target, quality=Quality.NORMAL, filename="normal.mp4"
    )
    assert normal.path.read_bytes() == b"/tatort/folge1_1280x720.mp4" * 100
    murot = await find(provider, "Murot und das Murmeltier")  # no HD: falls back to normal
    fallback = await provider.download(murot.external_id, target)
    assert fallback.path.read_bytes() == b"/tatort/folge2.mp4" * 100


async def test_streaming_playlists_are_not_downloaded(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    _, provider = await imported(
        server, mv_resolver, tmp_path / "state", server_country="DE", **CONFIRMED
    )
    live = await find(provider, "WDR Livestream")
    with pytest.raises(FetchError) as caught:
        await provider.download(live.external_id, tmp_path)
    assert caught.value.failure is FetchFailure.NOT_MEDIA


# Configuration


@pytest.mark.parametrize(
    "config",
    [
        {"private_copy_confirmed_by": "admin"},
        {"private_copy_confirmed_at": NOW.isoformat(), "private_copy_confirmed_by": "a"},
        {**CONFIRMED, "server_country": "DE", "private_copy_confirmed_at": "2026-12-08T10:00:00"},
        {"server_country": "Germany"},
        {"filmlist_url": "javascript:alert(1)"},
        {"filmlist_url": "https://liste.mediathekview.de/a.xz?token=x"},
        {"mediathekviewweb_url": "ftp://mediathekviewweb.de"},
        {"channels": ["ARD\n"]},
        {"extra_ports": [0]},
        {"refresh_interval_hours": 0},
        {"backend": "youtube"},
    ],
)
async def test_invalid_configuration(
    server: FakeServer, mv_resolver: FakeResolver, config: dict[str, object]
) -> None:
    registry = ProviderRegistry(resolver=mv_resolver, network_rules=NetworkRules())
    for cls in BUILTIN_PROVIDERS:
        registry.register(cls)
    with pytest.raises(ProviderConfigError):
        await registry.configure("mediathekview", config)


async def test_status_names_the_source(mv_resolver: FakeResolver) -> None:
    registry = ProviderRegistry(resolver=mv_resolver, network_rules=NetworkRules())
    for cls in BUILTIN_PROVIDERS:
        registry.register(cls)
    status = registry.status("mediathekview")
    assert status.attribution == "Film list: MediathekView (https://mediathekview.de)"
    assert not status.enabled
    assert "search" in status.capabilities


async def test_urls_are_never_routed_to_mediathekview(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    registry, _ = await make(server, mv_resolver, tmp_path)
    raw = "https://www.ardmediathek.de/video/tatort/folge1"
    # Only Direct URL (disabled) would take the link, MediathekView never.
    with pytest.raises(ProviderDisabledError) as caught:
        registry.find_for_url(raw)
    assert caught.value.provider_id == "direct-url"
    await registry.configure("direct-url", {})
    await registry.enable("direct-url")
    provider, _ = registry.find_for_url(raw)
    assert provider.info.id == "direct-url"


async def test_self_test(server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path) -> None:
    registry, provider = await make(server, mv_resolver, tmp_path)
    result = await registry.test("mediathekview")
    assert {(check.name, check.passed) for check in result.checks} == {
        ("film_list", False),
        ("source", True),
    }
    await provider.refresh()
    result = await registry.test("mediathekview")
    assert result.passed
    registry, _ = await make(server, mv_resolver, None)
    result = await registry.test("mediathekview")
    assert ("state_directory", False) in {(check.name, check.passed) for check in result.checks}


# MediathekViewWeb backend


def web_result(entries: list[dict[str, object]], total: int | None = None) -> bytes:
    info = {"totalResults": total if total is not None else len(entries)}
    return json.dumps({"result": {"results": entries, "queryInfo": info}, "err": None}).encode()


WEB_ENTRY: dict[str, object] = {
    "channel": "ARD",
    "topic": "Tatort",
    "title": "Borowski und das Haus am Meer",
    "description": "Krimi",
    "timestamp": T0,
    "duration": 5310,
    "size": 1782579200,
    "url_website": "https://www.ardmediathek.de/video/tatort/folge1",
    "url_subtitle": "",
    "url_video": "https://media.example.org/tatort/folge1_1280x720.mp4",
    "url_video_low": "https://media.example.org/tatort/folge1_640x360.mp4",
    "url_video_hd": "https://media.example.org/tatort/folge1_1920x1080.mp4",
    "id": "opaque",
}


async def test_web_backend_searches_and_remembers_items(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    queries: list[dict[str, object]] = []

    def api(request: httpx.Request) -> httpx.Response:
        query = parse_qs(urlsplit(str(request.url)).query)["query"][0]
        queries.append(json.loads(query))
        other = {**WEB_ENTRY, "topic": "Tatort: Die Spieler", "title": "Andere"}
        bad = {**WEB_ENTRY, "url_video": "javascript:alert(1)", "title": "Böse"}
        return httpx.Response(200, content=web_result([WEB_ENTRY, other, bad], total=400))

    server.route("mediathekviewweb.de", "/api/query", api)
    _, provider = await make(server, mv_resolver, tmp_path, {"backend": "mediathekviewweb"})
    page = await provider.search(SearchQuery(text="borowski", series="Tatort"), cursor="10")
    assert [item.title for item in page.items] == ["Borowski und das Haus am Meer"]
    assert page.total == 400
    assert page.next_cursor == "60"
    assert queries[0] == {
        "queries": [
            {"fields": ["title", "topic"], "query": "borowski"},
            {"fields": ["topic"], "query": "Tatort"},
        ],
        "sortBy": "timestamp",
        "sortOrder": "desc",
        "future": False,
        "offset": 10,
        "size": 50,
    }
    item = page.items[0]
    assert item.size_bytes == 1782579200
    assert await provider.get_item(item.external_id) == item
    assert [fmt.format_id for fmt in await provider.list_formats(item)] == ["low", "normal", "hd"]
    assert (await provider.refresh()).updated is False


@pytest.mark.parametrize(
    ("response", "failure"),
    [
        (httpx.Response(500), FetchFailure.HTTP_STATUS),
        (httpx.Response(200, content=b"<html>"), FetchFailure.PROTOCOL),
        (httpx.Response(200, content=b'{"result": null, "err": ["x"]}'), FetchFailure.PROTOCOL),
        (httpx.Response(200, content=b'{"result": {"results": {}}}'), FetchFailure.PROTOCOL),
        # Security review M-1: nesting and number limits of the JSON decoder.
        (httpx.Response(200, content=b"[" * 50_000 + b"]" * 50_000), FetchFailure.PROTOCOL),
        (httpx.Response(200, content=b'{"result": ' + b"9" * 5_000 + b"}"), FetchFailure.PROTOCOL),
        # Deep nesting in an otherwise valid answer: refused on every Python version.
        (
            httpx.Response(
                200,
                content=b'{"result": {"results": [], "queryInfo": '
                + b"[" * 50_000
                + b"]" * 50_000
                + b"}}",
            ),
            FetchFailure.PROTOCOL,
        ),
        (
            httpx.Response(
                200,
                content=b'{"result": {"results": [], "queryInfo": ' + b"[" * 40 + b"]" * 40 + b"}}",
            ),
            FetchFailure.PROTOCOL,
        ),
    ],
)
async def test_web_backend_errors(
    server: FakeServer,
    mv_resolver: FakeResolver,
    tmp_path: Path,
    response: httpx.Response,
    failure: FetchFailure,
) -> None:
    server.route("mediathekviewweb.de", "/api/query", lambda request: response)
    _, provider = await make(server, mv_resolver, tmp_path, {"backend": "mediathekviewweb"})
    with pytest.raises(FetchError) as caught:
        await provider.search(SearchQuery(text="x"))
    assert caught.value.failure is failure


async def test_web_backend_self_test(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    server.route(
        "mediathekviewweb.de",
        "/api/query",
        lambda request: httpx.Response(200, content=web_result([])),
    )
    registry, _ = await make(server, mv_resolver, tmp_path, {"backend": "mediathekviewweb"})
    result = await registry.test("mediathekview")
    assert result.passed


async def test_fetch_for_the_download_manager(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    state, target = tmp_path / "state", tmp_path / "work"
    target.mkdir()
    _, provider = await imported(server, mv_resolver, state, server_country="DE", **CONFIRMED)
    tatort = await find(provider, "Borowski und das Haus am Meer")
    normal = await provider.fetch(
        DownloadRequest(tatort.external_id, options={"quality": "normal"}), target
    )
    assert normal.path.read_bytes() == b"/tatort/folge1_1280x720.mp4" * 100
    with pytest.raises(ValueError, match="best"):
        await provider.fetch(
            DownloadRequest(tatort.external_id, options={"quality": "best"}), target
        )


# Saved searches for subscriptions (WP-S6)


def watching(action: MonitorAction, **values: object) -> MonitorPayload:
    return MonitorPayload.model_validate(
        {
            "subscription_id": str(uuid.uuid4()),
            "action": action,
            "provider_id": "mediathekview",
            "kind": SubscriptionKind.SEARCH,
            "search": {"series": "Tatort"},
            **values,
        }
    )


async def test_a_saved_search_is_listed_page_by_page(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    registry, provider = await imported(server, mv_resolver, tmp_path, page_size=1)
    expected = [
        *(await provider.search(SearchQuery(series="Tatort"))).items,
        *(await provider.search(SearchQuery(series="Tatort"), cursor="1")).items,
    ]
    listed = await source_jobs.monitor(watching(MonitorAction.LIST), registry)
    assert isinstance(listed, ListResult)
    assert not listed.truncated
    assert [(entry.external_id, entry.url, entry.title) for entry in listed.entries] == [
        (item.external_id, item.url, item.title) for item in expected
    ]
    assert len(listed.entries) == 2
    assert all(provider.valid_external_id(entry.external_id) for entry in listed.entries)
    # What Core reads back: strict JSON.
    assert ListResult.model_validate_json(listed.model_dump_json(), strict=True) == listed
    capped = await source_jobs.monitor(watching(MonitorAction.LIST, max_entries=1), registry)
    assert isinstance(capped, ListResult)
    assert (len(capped.entries), capped.truncated) == (1, True)


async def test_a_saved_search_resolves_its_items_by_id(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    registry, provider = await imported(server, mv_resolver, tmp_path)
    first = (await provider.search(SearchQuery(series="Tatort"))).items[0]
    unknown = "0" * 32
    resolved = await source_jobs.monitor(
        watching(
            MonitorAction.RESOLVE,
            items=[
                ResolveRequest(external_id=first.external_id),
                ResolveRequest(external_id=unknown),
            ],
        ),
        registry,
    )
    assert isinstance(resolved, ResolveResult)
    assert [item.external_id for item in resolved.items] == [first.external_id]
    assert resolved.items[0].private_copy_eligible
    assert resolved.failures == [ResolveFailure(external_id=unknown, code="item_not_found")]
    assert ResolveResult.model_validate_json(resolved.model_dump_json(), strict=True) == resolved


async def test_mediathekview_ids_are_checked_by_their_form(
    server: FakeServer, mv_resolver: FakeResolver, tmp_path: Path
) -> None:
    _, provider = await make(server, mv_resolver, tmp_path)
    assert provider.valid_external_id("0123456789abcdef0123456789abcdef")
    for external_id in ("", "0" * 31, "0" * 33, "A" * 32, "../" + "0" * 29, "0" * 31 + "\n"):
        assert not provider.valid_external_id(external_id)
