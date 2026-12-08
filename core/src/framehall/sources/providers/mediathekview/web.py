"""Client for the MediathekViewWeb search API (``GET /api/query``).

MediathekViewWeb indexes the same film list and answers searches, so a
server can search without keeping its own index. Requests go through
:class:`SafeHttpClient`. MediathekViewWeb matches words loosely, so exact
channel and topic conditions are checked again on the results. Its results
carry no geo restriction.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final
from urllib.parse import quote

from framehall.sources.http import FetchError, FetchFailure, SafeHttpClient
from framehall.sources.jsonlimits import nesting_exceeds
from framehall.sources.models import SearchOrder, SearchQuery
from framehall.sources.numbers import parse_decimal
from framehall.sources.providers.mediathekview.filmlist import (
    MAX_DESCRIPTION_LENGTH,
    MAX_TITLE_LENGTH,
    MAX_TOPIC_LENGTH,
    FilmEntry,
    clean_text,
    valid_link,
)
from framehall.sources.urls import UrlPolicy, validate_url

MAX_RESPONSE_BYTES: Final = 4 * 1024 * 1024
MAX_PAGE_SIZE: Final = 50


@dataclass(frozen=True, slots=True)
class WebResult:
    entries: list[FilmEntry]
    total: int | None


def build_query(query: SearchQuery, *, offset: int, size: int) -> dict[str, Any]:
    queries: list[dict[str, Any]] = []
    if query.text.strip():
        queries.append({"fields": ["title", "topic"], "query": query.text.strip()})
    if query.channel:
        queries.append({"fields": ["channel"], "query": query.channel})
    if query.series:
        queries.append({"fields": ["topic"], "query": query.series})
    body: dict[str, Any] = {
        "queries": queries,
        "sortBy": "timestamp",
        "sortOrder": "desc" if query.order is SearchOrder.NEWEST else "asc",
        "future": query.include_future,
        "offset": offset,
        "size": min(size, MAX_PAGE_SIZE),
    }
    if query.min_duration_seconds is not None:
        body["duration_min"] = query.min_duration_seconds
    if query.max_duration_seconds is not None:
        body["duration_max"] = query.max_duration_seconds
    return body


def _int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value >= 0:
        return value
    if isinstance(value, str):
        return parse_decimal(value, max_digits=15)
    return None


def entry_from_result(result: object) -> FilmEntry | None:
    """A result object to an entry; ``None`` when it lacks a usable video URL."""
    if not isinstance(result, dict):
        return None
    url = valid_link(result.get("url_video"))
    channel = clean_text(result.get("channel"), 100)
    title = clean_text(result.get("title"), MAX_TITLE_LENGTH)
    if url is None or not channel or not title:
        return None
    timestamp = _int(result.get("timestamp"))
    return FilmEntry(
        channel=channel,
        topic=clean_text(result.get("topic"), MAX_TOPIC_LENGTH),
        title=title,
        description=clean_text(
            result.get("description"), MAX_DESCRIPTION_LENGTH, keep_newlines=True
        ),
        published_at=datetime.fromtimestamp(timestamp, UTC) if timestamp else None,
        duration_seconds=_int(result.get("duration")),
        size_bytes=_int(result.get("size")) or None,
        url=url,
        url_low=valid_link(result.get("url_video_low")),
        url_hd=valid_link(result.get("url_video_hd")),
        url_subtitle=valid_link(result.get("url_subtitle")),
        url_website=valid_link(result.get("url_website")),
    )


def _matches(entry: FilmEntry, query: SearchQuery) -> bool:
    if query.channel and entry.channel.casefold() != query.channel.casefold():
        return False
    return not (query.series and entry.topic.casefold() != query.series.casefold())


async def search(
    client: SafeHttpClient,
    base_url: str,
    policy: UrlPolicy,
    query: SearchQuery,
    *,
    offset: int,
    size: int,
) -> WebResult:
    body = json.dumps(build_query(query, offset=offset, size=size), separators=(",", ":"))
    endpoint = f"{base_url.rstrip('/')}/api/query?query={quote(body, safe='')}"
    url = validate_url(endpoint, policy)
    async with client.stream(
        "GET", url, policy, headers={"Accept": "application/json"}
    ) as response:
        if response.status_code != 200:
            raise FetchError(FetchFailure.HTTP_STATUS, status=response.status_code)
        data = bytearray()
        async for chunk in response.iter_bytes(max_bytes=MAX_RESPONSE_BYTES):
            data += chunk
    try:
        document = json.loads(data)
        if nesting_exceeds(document):
            raise FetchError(FetchFailure.PROTOCOL)
        result = document["result"]
        raw_results = result["results"]
        info = result.get("queryInfo") or {}
    except (ValueError, KeyError, TypeError, RecursionError):
        raise FetchError(FetchFailure.PROTOCOL) from None
    if not isinstance(raw_results, list):
        raise FetchError(FetchFailure.PROTOCOL)
    entries = [
        entry
        for entry in (entry_from_result(item) for item in raw_results)
        if entry is not None and _matches(entry, query)
    ]
    total = _int(info.get("totalResults")) if isinstance(info, dict) else None
    return WebResult(entries=entries, total=total)
