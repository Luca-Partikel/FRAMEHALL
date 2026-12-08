"""Local directory provider: listing, paging, resolving and traversal attempts."""

from __future__ import annotations

from pathlib import Path

import pytest

from framehall.sources import (
    DownloadReason,
    NetworkRules,
    NoProviderForUrlError,
    ProviderConfigError,
    ProviderRegistry,
)
from framehall.sources.errors import InvalidCursorError
from framehall.sources.models import CollectionKind, ItemKind
from framehall.sources.paths import PathRejectedError, PathRejection
from framehall.sources.providers import BUILTIN_PROVIDERS, LocalDirectoryProvider


@pytest.fixture
def media(tmp_path: Path) -> Path:
    base = tmp_path / "media"
    (base / "Movies").mkdir(parents=True)
    for index in range(5):
        (base / "Movies" / f"film{index}.mkv").write_bytes(b"m" * (index + 1))
    (base / "Movies" / "cover.jpg").write_bytes(b"jpg")
    (base / "Podcasts").mkdir()
    (base / "Podcasts" / "episode.mp3").write_bytes(b"a")
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "private.mkv").write_bytes(b"s")
    (base / "Movies" / "link").symlink_to(secret, target_is_directory=True)
    return base


async def make_provider(media: Path, **config: object) -> LocalDirectoryProvider:
    registry = ProviderRegistry(network_rules=NetworkRules())
    for cls in BUILTIN_PROVIDERS:
        registry.register(cls)
    await registry.configure("local-directory", {"roots": {"media": str(media)}, **config})
    await registry.enable("local-directory")
    provider = registry.get("local-directory")
    assert isinstance(provider, LocalDirectoryProvider)
    return provider


async def test_lists_media_files_of_a_root(media: Path) -> None:
    provider = await make_provider(media)
    page = await provider.list_directory("media")
    assert page.kind is CollectionKind.DIRECTORY
    assert page.url == "local:media"
    assert [entry.external_id for entry in page.entries] == [
        "media/Movies/film0.mkv",
        "media/Movies/film1.mkv",
        "media/Movies/film2.mkv",
        "media/Movies/film3.mkv",
        "media/Movies/film4.mkv",
        "media/Podcasts/episode.mp3",
    ]
    assert page.entries[0].url == "local:media/Movies/film0.mkv"
    assert page.entries[0].title == "film0"
    assert not page.truncated
    assert page.next_cursor is None


async def test_lists_a_subdirectory_with_paging(media: Path) -> None:
    provider = await make_provider(media, page_size=2)
    first = await provider.list_directory("local:media/Movies")
    assert first.external_id == "media/Movies"
    assert [entry.title for entry in first.entries] == ["film0", "film1"]
    assert first.next_cursor == "2"
    second = await provider.list_directory("media/Movies", cursor=first.next_cursor)
    assert [entry.title for entry in second.entries] == ["film2", "film3"]
    third = await provider.list_directory("media/Movies", cursor=second.next_cursor)
    assert [entry.title for entry in third.entries] == ["film4"]
    assert third.next_cursor is None


@pytest.mark.parametrize("cursor", ["-1", "abc", "99", "1e3", "9" * 20, "\u00b2", "1_0", "\u0661"])
async def test_invalid_cursors(media: Path, cursor: str) -> None:
    provider = await make_provider(media)
    with pytest.raises(InvalidCursorError):
        await provider.list_directory("media/Movies", cursor=cursor)


async def test_truncation_is_reported(media: Path) -> None:
    provider = await make_provider(media, max_entries=3)
    page = await provider.list_directory("media")
    assert len(page.entries) == 3
    assert page.truncated


@pytest.mark.parametrize(
    ("location", "reason"),
    [
        ("media/../secret", PathRejection.TRAVERSAL),
        ("media/Movies/../../secret", PathRejection.TRAVERSAL),
        ("media//etc", PathRejection.ABSOLUTE),
        ("media/Movies/link", PathRejection.OUTSIDE_ROOT),
        ("media/Movies\\..\\..", PathRejection.INVALID),
        ("other/Movies", PathRejection.UNKNOWN_ROOT),
        ("../media", PathRejection.UNKNOWN_ROOT),
        ("media/Movies/film0.mkv", PathRejection.NOT_A_DIRECTORY),
        ("media/missing", PathRejection.NOT_FOUND),
    ],
)
async def test_listing_refuses_escapes(media: Path, location: str, reason: PathRejection) -> None:
    provider = await make_provider(media)
    with pytest.raises(PathRejectedError) as caught:
        await provider.list_directory(location)
    assert caught.value.reason is reason


async def test_symlinked_directory_outside_the_root_is_not_listed(media: Path) -> None:
    provider = await make_provider(media)
    page = await provider.list_directory("media/Movies")
    assert all("private" not in entry.external_id for entry in page.entries)


async def test_resolve_location(media: Path) -> None:
    provider = await make_provider(media)
    item = await provider.resolve_location("local:media/Podcasts/episode.mp3")
    assert item.kind is ItemKind.AUDIO
    assert item.size_bytes == 1
    assert item.external_id == "media/Podcasts/episode.mp3"
    with pytest.raises(PathRejectedError) as caught:
        await provider.resolve_location("media/Movies/cover.jpg")
    assert caught.value.reason is PathRejection.NOT_A_FILE
    with pytest.raises(PathRejectedError) as caught:
        await provider.resolve_location("media/Movies/link/private.mkv")
    assert caught.value.reason is PathRejection.OUTSIDE_ROOT


def _modification_times(root: Path) -> dict[Path, int]:
    return {path: path.stat().st_mtime_ns for path in root.rglob("*") if path.is_file()}


async def test_files_are_never_modified(media: Path) -> None:
    before = _modification_times(media)
    provider = await make_provider(media)
    await provider.list_directory("media")
    await provider.resolve_location("media/Movies/film0.mkv")
    assert _modification_times(media) == before


async def test_protected_directories_are_refused_as_roots(tmp_path: Path) -> None:
    data = tmp_path / "data"
    (data / "config").mkdir(parents=True)
    registry = ProviderRegistry(network_rules=NetworkRules(), protected_paths=[data])
    for cls in BUILTIN_PROVIDERS:
        registry.register(cls)
    await registry.configure("local-directory", {"roots": {"all": str(tmp_path)}})
    await registry.enable("local-directory")
    provider = registry.get("local-directory")
    with pytest.raises(PathRejectedError) as caught:
        await provider.list_directory("all")
    assert caught.value.reason is PathRejection.PROTECTED
    result = await registry.test("local-directory")
    assert not result.passed
    assert result.checks[0].detail == "protected_directory"


async def test_self_test(media: Path, tmp_path: Path) -> None:
    registry = ProviderRegistry(network_rules=NetworkRules())
    for cls in BUILTIN_PROVIDERS:
        registry.register(cls)
    empty = await registry.test("local-directory")
    assert not empty.passed
    assert empty.checks[0].detail == "no roots configured"
    await registry.configure(
        "local-directory", {"roots": {"media": str(media), "gone": str(tmp_path / "gone")}}
    )
    result = await registry.test("local-directory")
    assert not result.passed
    assert {(check.name, check.passed, check.detail) for check in result.checks} == {
        ("root:media", True, ""),
        ("root:gone", False, "not_found"),
    }


@pytest.mark.parametrize(
    "roots",
    [{"media": "relative/path"}, {"Bad Name": "/srv/media"}, {"media": "/srv/../etc"}],
)
async def test_root_configuration_is_validated(roots: dict[str, str]) -> None:
    registry = ProviderRegistry(network_rules=NetworkRules())
    for cls in BUILTIN_PROVIDERS:
        registry.register(cls)
    with pytest.raises(ProviderConfigError):
        await registry.configure("local-directory", {"roots": roots})


async def test_local_provider_takes_no_urls_and_imports_own_files(media: Path) -> None:
    registry = ProviderRegistry(network_rules=NetworkRules())
    registry.register(BUILTIN_PROVIDERS[0])
    await registry.configure("local-directory", {"roots": {"media": str(media)}})
    await registry.enable("local-directory")
    with pytest.raises(NoProviderForUrlError):
        registry.find_for_url("https://videos.example.com/watch")
    provider = registry.get("local-directory")
    assert isinstance(provider, LocalDirectoryProvider)
    item = await provider.resolve_location("media/Movies/film0.mkv")
    decision = registry.decide_download("local-directory", item, rights_basis=None)
    assert decision.reason is DownloadReason.OWN_STORAGE
