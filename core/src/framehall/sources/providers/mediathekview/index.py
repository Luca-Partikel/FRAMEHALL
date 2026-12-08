"""Local search index of the film list (SQLite, standard library).

The film list is a public, regularly replaced data set, so it is kept as a
cache file in the provider's state directory, not in PostgreSQL. A refresh
builds a new file next to the current one and swaps it in atomically, so
searches never see a half-built index. Text search uses SQLite FTS5 on
title and topic (word prefixes, accents ignored).

All functions are blocking; callers run them in a worker thread.
"""

from __future__ import annotations

import contextlib
import os
import re
import sqlite3
import tempfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from framehall.sources.models import SearchOrder, SearchQuery
from framehall.sources.providers.mediathekview.filmlist import FilmEntry

INDEX_FILE: Final = "filmlist.sqlite3"
MAX_SEARCH_TERMS: Final = 10
FUTURE_TOLERANCE_SECONDS: Final = 3600

_SCHEMA: Final = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE films (
    id TEXT NOT NULL UNIQUE,
    channel TEXT NOT NULL,
    topic TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    published_at INTEGER,
    duration INTEGER,
    size_bytes INTEGER,
    url TEXT NOT NULL,
    url_low TEXT,
    url_hd TEXT,
    url_subtitle TEXT,
    url_website TEXT,
    geo TEXT NOT NULL
);
CREATE VIRTUAL TABLE films_text USING fts5(
    title, topic, content='films', content_rowid='rowid',
    tokenize='unicode61 remove_diacritics 2'
);
"""
_INDEXES: Final = """
CREATE INDEX films_channel_topic ON films (channel COLLATE NOCASE, topic COLLATE NOCASE);
CREATE INDEX films_published ON films (published_at);
INSERT INTO films_text (films_text) VALUES ('rebuild');
"""
_COLUMNS: Final = (
    "id, channel, topic, title, description, published_at, duration, size_bytes, "
    "url, url_low, url_hd, url_subtitle, url_website, geo"
)
_WORD: Final = re.compile(r"\w+")


@dataclass(frozen=True, slots=True)
class IndexInfo:
    entries: int
    list_created_at: datetime | None
    imported_at: datetime
    list_id: str
    source: str


def _row(entry: FilmEntry) -> tuple[object, ...]:
    return (
        entry.entry_id,
        entry.channel,
        entry.topic,
        entry.title,
        entry.description,
        int(entry.published_at.timestamp()) if entry.published_at else None,
        entry.duration_seconds,
        entry.size_bytes,
        entry.url,
        entry.url_low,
        entry.url_hd,
        entry.url_subtitle,
        entry.url_website,
        "-".join(sorted(entry.geo)),
    )


def _entry(row: sqlite3.Row) -> FilmEntry:
    published = row["published_at"]
    geo = row["geo"]
    return FilmEntry(
        channel=row["channel"],
        topic=row["topic"],
        title=row["title"],
        description=row["description"],
        published_at=datetime.fromtimestamp(published, UTC) if published is not None else None,
        duration_seconds=row["duration"],
        size_bytes=row["size_bytes"],
        url=row["url"],
        url_low=row["url_low"],
        url_hd=row["url_hd"],
        url_subtitle=row["url_subtitle"],
        url_website=row["url_website"],
        geo=frozenset(geo.split("-")) if geo else frozenset(),
    )


class IndexBuilder:
    """Writes a new index file; :meth:`commit` swaps it in."""

    def __init__(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True, mode=0o750)
        self._directory = directory
        fd, name = tempfile.mkstemp(prefix=".filmlist-", suffix=".tmp", dir=directory)
        os.close(fd)
        self._path = Path(name)
        # Calls come from worker threads one after another, never concurrently.
        self._db = sqlite3.connect(self._path, check_same_thread=False)
        self._db.executescript("PRAGMA journal_mode = OFF; PRAGMA synchronous = OFF;" + _SCHEMA)
        self.entries = 0

    def add(self, entries: Iterable[FilmEntry]) -> None:
        rows = [_row(entry) for entry in entries]
        cursor = self._db.executemany(
            f"INSERT OR IGNORE INTO films ({_COLUMNS}) VALUES ({', '.join('?' * 14)})",  # noqa: S608
            rows,
        )
        self.entries += max(cursor.rowcount, 0)

    def commit(
        self, *, list_created_at: datetime | None, list_id: str, source: str, now: datetime
    ) -> IndexInfo:
        info = IndexInfo(
            entries=self.entries,
            list_created_at=list_created_at,
            imported_at=now,
            list_id=list_id,
            source=source,
        )
        meta = {
            "entries": str(info.entries),
            "list_created_at": list_created_at.isoformat() if list_created_at else "",
            "imported_at": now.isoformat(),
            "list_id": list_id,
            "source": source,
        }
        self._db.executemany("INSERT INTO meta (key, value) VALUES (?, ?)", meta.items())
        self._db.executescript(_INDEXES)
        self._db.commit()
        self._db.close()
        os.chmod(self._path, 0o600)
        os.replace(self._path, self._directory / INDEX_FILE)
        return info

    def abort(self) -> None:
        with contextlib.suppress(sqlite3.Error):
            self._db.close()
        self._path.unlink(missing_ok=True)


@contextlib.contextmanager
def _open(directory: Path) -> Iterator[sqlite3.Connection]:
    path = directory / INDEX_FILE
    if not path.is_file():
        raise FileNotFoundError(INDEX_FILE)
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        yield db
    finally:
        db.close()


def read_info(directory: Path) -> IndexInfo | None:
    """Metadata of the current index, or ``None`` when there is none yet."""
    try:
        with _open(directory) as db:
            meta = dict(db.execute("SELECT key, value FROM meta").fetchall())
    except (FileNotFoundError, sqlite3.Error):
        return None
    created = meta.get("list_created_at") or None
    return IndexInfo(
        entries=int(meta.get("entries", "0")),
        list_created_at=datetime.fromisoformat(created) if created else None,
        imported_at=datetime.fromisoformat(meta["imported_at"]),
        list_id=meta.get("list_id", ""),
        source=meta.get("source", ""),
    )


def fts_expression(text: str) -> str | None:
    """Every word of ``text`` as a prefix term; ``None`` when there is none."""
    words = _WORD.findall(text)[:MAX_SEARCH_TERMS]
    if not words:
        return None
    return " AND ".join(f'"{word}"*' for word in words)


def search(
    directory: Path, query: SearchQuery, *, offset: int, limit: int, now: datetime
) -> tuple[list[FilmEntry], int]:
    """Matching entries (one page) and the number of all matches."""
    conditions: list[str] = []
    params: list[object] = []
    join = ""
    expression = fts_expression(query.text)
    if expression is not None:
        join = "JOIN films_text ON films_text.rowid = films.rowid"
        conditions.append("films_text MATCH ?")
        params.append(expression)
    if query.channel:
        conditions.append("films.channel = ? COLLATE NOCASE")
        params.append(query.channel)
    if query.series:
        conditions.append("films.topic = ? COLLATE NOCASE")
        params.append(query.series)
    if query.min_duration_seconds is not None:
        conditions.append("films.duration >= ?")
        params.append(query.min_duration_seconds)
    if query.max_duration_seconds is not None:
        conditions.append("films.duration <= ?")
        params.append(query.max_duration_seconds)
    if not query.include_future:
        conditions.append("(films.published_at IS NULL OR films.published_at <= ?)")
        params.append(int(now.timestamp()) + FUTURE_TOLERANCE_SECONDS)
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    direction = "DESC" if query.order is SearchOrder.NEWEST else "ASC"
    with _open(directory) as db:
        total = db.execute(f"SELECT count(*) FROM films {join} {where}", params).fetchone()[0]  # noqa: S608
        rows = db.execute(
            f"SELECT films.* FROM films {join} {where} "  # noqa: S608
            f"ORDER BY films.published_at {direction}, films.rowid {direction} LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
    return [_entry(row) for row in rows], int(total)


def get(directory: Path, entry_id: str) -> FilmEntry | None:
    try:
        with _open(directory) as db:
            row = db.execute(f"SELECT {_COLUMNS} FROM films WHERE id = ?", (entry_id,)).fetchone()  # noqa: S608
    except FileNotFoundError:
        return None
    return _entry(row) if row is not None else None


# Entries seen in MediathekViewWeb results, so that items found there can be
# looked up again by id (formats, subtitles, downloads).

WEB_CACHE_FILE: Final = "web-cache.sqlite3"
WEB_CACHE_LIMIT: Final = 20_000


def _open_web_cache(directory: Path) -> sqlite3.Connection:
    directory.mkdir(parents=True, exist_ok=True, mode=0o750)
    db = sqlite3.connect(directory / WEB_CACHE_FILE)
    db.row_factory = sqlite3.Row
    db.execute(
        "CREATE TABLE IF NOT EXISTS films ("
        "id TEXT PRIMARY KEY, channel TEXT NOT NULL, topic TEXT NOT NULL, title TEXT NOT NULL, "
        "description TEXT NOT NULL, published_at INTEGER, duration INTEGER, size_bytes INTEGER, "
        "url TEXT NOT NULL, url_low TEXT, url_hd TEXT, url_subtitle TEXT, url_website TEXT, "
        "geo TEXT NOT NULL, seen_at INTEGER NOT NULL)"
    )
    return db


def remember(directory: Path, entries: Iterable[FilmEntry], now: datetime) -> None:
    rows = [(*_row(entry), int(now.timestamp())) for entry in entries]
    if not rows:
        return
    db = _open_web_cache(directory)
    try:
        with db:
            db.executemany(
                f"INSERT OR REPLACE INTO films ({_COLUMNS}, seen_at) "  # noqa: S608
                f"VALUES ({', '.join('?' * 15)})",
                rows,
            )
            db.execute(
                "DELETE FROM films WHERE id NOT IN "
                "(SELECT id FROM films ORDER BY seen_at DESC LIMIT ?)",
                (WEB_CACHE_LIMIT,),
            )
    finally:
        db.close()


def recall(directory: Path, entry_id: str) -> FilmEntry | None:
    if not (directory / WEB_CACHE_FILE).is_file():
        return None
    db = _open_web_cache(directory)
    try:
        row = db.execute(f"SELECT {_COLUMNS} FROM films WHERE id = ?", (entry_id,)).fetchone()  # noqa: S608
    finally:
        db.close()
    return _entry(row) if row is not None else None
