"""Remote data from providers is checked before it reaches clients."""

from __future__ import annotations

import pytest

from framehall.sources import (
    CollectionKind,
    CollectionPage,
    ItemKind,
    ItemReference,
    LicenseInfo,
    RemoteItem,
    Thumbnail,
)
from framehall.sources.models import check_remote_url

BAD_URLS = [
    "javascript:alert(1)",
    "JAVASCRIPT:alert(1)",
    "data:text/html;base64,PHNjcmlwdD4=",
    "file:///etc/passwd",
    "vbscript:msgbox",
    "//no-scheme.example.com/x",
    "https://user:pw@example.com/",
    "https://",
    "https://example.com/a b",
    "https://example.com/\r\nx",
    "local:Media/x.mkv",
    "local:media/\u202evkm.exe",
    "https://example.com/\u202egnp.exe",  # right-to-left override disguises the name
    "https://exa\u200bmple.com/",  # zero-width space
    "https://example.com/\u00a0x",  # no-break space
]


@pytest.mark.parametrize("url", BAD_URLS)
def test_unsafe_remote_urls_are_refused(url: str) -> None:
    with pytest.raises(ValueError):  # noqa: PT011
        check_remote_url(url, allow_local=url.startswith("local:"))


@pytest.mark.parametrize("url", ["https://example.com/a?b=c", "http://example.com"])
def test_plain_links_pass(url: str) -> None:
    check_remote_url(url)


def test_local_locators_only_where_allowed() -> None:
    check_remote_url("local:media/Movies/Heat.mkv", allow_local=True)
    with pytest.raises(ValueError):  # noqa: PT011
        check_remote_url("local:media/Movies/Heat.mkv")


def test_models_check_their_urls() -> None:
    with pytest.raises(ValueError):  # noqa: PT011
        Thumbnail(url="javascript:alert(1)")
    with pytest.raises(ValueError):  # noqa: PT011
        LicenseInfo(name="x", url="data:,x")
    with pytest.raises(ValueError):  # noqa: PT011
        ItemReference(external_id="1", url="javascript:alert(1)")
    with pytest.raises(ValueError):  # noqa: PT011
        RemoteItem(
            provider_id="p", external_id="1", kind=ItemKind.VIDEO, title="t", url="file:///x"
        )
    with pytest.raises(ValueError):  # noqa: PT011
        CollectionPage(
            provider_id="p",
            external_id="1",
            kind=CollectionKind.PLAYLIST,
            title="t",
            url="javascript:x",
            entries=(),
        )


def test_search_query_validation() -> None:
    from framehall.sources import SearchOrder, SearchQuery

    assert SearchQuery().is_empty
    assert not SearchQuery(series="Tatort").is_empty
    assert SearchQuery(text="x", order=SearchOrder.OLDEST).order is SearchOrder.OLDEST
    for bad in (
        {"text": "x" * 201},
        {"text": "a\x00b"},
        {"channel": "ARD\n"},
        {"series": "‮Tatort"},
        {"min_duration_seconds": -1},
        {"min_duration_seconds": 60, "max_duration_seconds": 30},
    ):
        with pytest.raises(ValueError):  # noqa: PT011
            SearchQuery(**bad)
