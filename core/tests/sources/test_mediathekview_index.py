"""MediathekView local index: build, atomic swap, search and the web cache."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from framehall.sources import SearchOrder, SearchQuery
from framehall.sources.providers.mediathekview import index
from framehall.sources.providers.mediathekview.filmlist import FilmEntry, FilmlistParser
from tests.sources.mediathekview_data import SAMPLE, T0, filmlist_text

NOW = datetime.fromtimestamp(T0, UTC) + timedelta(hours=1)


def sample_entries() -> list[FilmEntry]:
    parser = FilmlistParser()
    entries = parser.feed(filmlist_text(SAMPLE))
    return entries + parser.close()


def build(directory: Path, entries: list[FilmEntry] | None = None) -> index.IndexInfo:
    builder = index.IndexBuilder(directory)
    builder.add(entries if entries is not None else sample_entries())
    return builder.commit(
        list_created_at=datetime(2026, 12, 8, 1, tzinfo=UTC), list_id="abc", source="s", now=NOW
    )


def titles(directory: Path, query: SearchQuery, **options: int) -> list[str]:
    entries, _ = index.search(
        directory,
        query,
        offset=options.get("offset", 0),
        limit=options.get("limit", 50),
        now=NOW,
    )
    return [entry.title for entry in entries]


def files(directory: Path) -> list[str]:
    return sorted(path.name for path in directory.iterdir())


def test_build_and_read_info(tmp_path: Path) -> None:
    assert index.read_info(tmp_path) is None
    info = build(tmp_path)
    assert info.entries == len(SAMPLE)
    assert index.read_info(tmp_path) == info
    assert files(tmp_path) == [index.INDEX_FILE]
    assert (tmp_path / index.INDEX_FILE).stat().st_mode & 0o777 == 0o640


def test_duplicate_entries_are_stored_once(tmp_path: Path) -> None:
    entries = sample_entries()
    info = build(tmp_path, entries + entries)
    assert info.entries == len(SAMPLE)


def test_text_search_matches_word_prefixes_and_ignores_accents(tmp_path: Path) -> None:
    build(tmp_path)
    assert titles(tmp_path, SearchQuery(text="borowski haus")) == ["Borowski und das Haus am Meer"]
    assert titles(tmp_path, SearchQuery(text="Murm")) == ["Murot und das Murmeltier"]
    assert titles(tmp_path, SearchQuery(text="munchen")) == ["Kulturzeit aus München"]
    assert titles(tmp_path, SearchQuery(text="mystere")) == ["Le mystère des pyramides"]
    # Topic words match too; descriptions do not.
    assert len(titles(tmp_path, SearchQuery(text="tatort"))) == 2
    assert titles(tmp_path, SearchQuery(text="Zeile")) == []


@pytest.mark.parametrize(
    "text",
    ['"tatort" OR *', "tatort) OR (x", "NEAR(tatort borowski)", "title:tatort", "^tatort -murot"],
)
def test_search_syntax_is_not_interpreted(tmp_path: Path, text: str) -> None:
    build(tmp_path)
    titles(tmp_path, SearchQuery(text=text))  # no error, words only


def test_filters(tmp_path: Path) -> None:
    build(tmp_path)
    assert titles(tmp_path, SearchQuery(channel="zdf")) == ["heute journal vom 7. Dezember"]
    assert titles(tmp_path, SearchQuery(series="TATORT")) == [
        "Borowski und das Haus am Meer",
        "Murot und das Murmeltier",
    ]
    assert titles(tmp_path, SearchQuery(series="Tat")) == []  # topics match exactly
    short = SearchQuery(max_duration_seconds=30 * 60)
    assert titles(tmp_path, short) == ["heute journal vom 7. Dezember", "ZIB 2"]
    long = SearchQuery(channel="ARD", min_duration_seconds=3600)
    assert "Borowski und das Haus am Meer" in titles(tmp_path, long)


def test_future_items_only_on_request(tmp_path: Path) -> None:
    build(tmp_path)
    assert "Vorschau: Länderspiel" not in titles(tmp_path, SearchQuery())
    assert titles(tmp_path, SearchQuery(include_future=True))[0] == "Vorschau: Länderspiel"


def test_order_paging_and_total(tmp_path: Path) -> None:
    build(tmp_path)
    newest = titles(tmp_path, SearchQuery())
    assert newest[0] == "Borowski und das Haus am Meer"
    oldest = titles(tmp_path, SearchQuery(order=SearchOrder.OLDEST))
    assert oldest == list(reversed(newest))
    page, total = index.search(tmp_path, SearchQuery(), offset=2, limit=2, now=NOW)
    assert [entry.title for entry in page] == newest[2:4]
    assert total == len(newest)


def test_get_by_id(tmp_path: Path) -> None:
    build(tmp_path)
    entry = sample_entries()[0]
    found = index.get(tmp_path, entry.entry_id)
    assert found == entry
    assert index.get(tmp_path, "0" * 32) is None
    assert index.get(tmp_path / "missing", entry.entry_id) is None


def test_rebuild_swaps_atomically_and_abort_cleans_up(tmp_path: Path) -> None:
    build(tmp_path)
    builder = index.IndexBuilder(tmp_path)
    builder.add(sample_entries()[:1])
    # Until commit, searches see the old index.
    assert len(titles(tmp_path, SearchQuery())) == len(SAMPLE) - 1
    builder.abort()
    assert files(tmp_path) == [index.INDEX_FILE]
    build(tmp_path, sample_entries()[:2])
    assert titles(tmp_path, SearchQuery()) == [
        "Borowski und das Haus am Meer",
        "Murot und das Murmeltier",
    ]


def test_missing_index(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        index.search(tmp_path, SearchQuery(), offset=0, limit=10, now=NOW)


def test_web_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entries = sample_entries()
    monkeypatch.setattr(index, "WEB_CACHE_LIMIT", 3)
    assert index.recall(tmp_path, entries[0].entry_id) is None
    index.remember(tmp_path, entries[:2], NOW)
    assert index.recall(tmp_path, entries[0].entry_id) == entries[0]
    index.remember(tmp_path, entries[2:5], NOW + timedelta(minutes=1))
    assert index.recall(tmp_path, entries[0].entry_id) is None  # oldest dropped
    assert index.recall(tmp_path, entries[4].entry_id) == entries[4]


def test_fts_expression() -> None:
    assert index.fts_expression("") is None
    assert index.fts_expression("  -- ") is None
    assert index.fts_expression('Tatort "Münster"') == '"Tatort"* AND "Münster"*'
    many = index.fts_expression(" ".join(f"w{n}" for n in range(20)))
    assert many is not None
    assert many.count("AND") == 9
