"""Streaming reader for the MediathekView film list (``Filmliste-akt.xz``).

The list is one JSON object with repeated keys, written by MServer::

    {"Filmliste": [<created (local), created (UTC), version, program, id>],
     "Filmliste": [<column names>],
     "X": [<entry>], "X": [<entry>], ...}

Entry columns: Sender, Thema, Titel, Datum, Zeit, Dauer, Größe [MB],
Beschreibung, Url, Website, Url Untertitel, Url RTMP, Url Klein,
Url RTMP Klein, Url HD, Url RTMP HD, DatumL, Url History, Geo, neu. New
columns are only ever appended. An empty Sender or Thema repeats the previous
entry's value. Url Klein and Url HD are written as ``<n>|<suffix>``: the
first ``n`` characters of Url followed by ``suffix``.

The reader works on chunks, so a list of several hundred megabytes never
has to fit in memory, and it enforces limits on the decompressed size, the
size of one entry and the number of entries.
"""

from __future__ import annotations

import codecs
import hashlib
import json
import lzma
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import ClassVar, Final

from framehall.sources.errors import SourceError
from framehall.sources.jsonlimits import nesting_exceeds
from framehall.sources.models import check_remote_url
from framehall.sources.numbers import parse_decimal

XZ_MAGIC: Final = b"\xfd7zXZ\x00"
MAX_ENTRY_CHARS: Final = 256 * 1024
MAX_ENTRY_NESTING: Final = 4
"""Entries and the header are flat arrays of strings; allow a little room."""
MAX_TITLE_LENGTH: Final = 500
MAX_TOPIC_LENGTH: Final = 300
MAX_DESCRIPTION_LENGTH: Final = 5_000
_DECOMPRESS_CHUNK: Final = 1024 * 1024

# Column positions in an "X" entry.
_CHANNEL, _TOPIC, _TITLE, _DATE, _TIME, _DURATION, _SIZE, _DESCRIPTION = range(8)
_URL, _WEBSITE, _SUBTITLE, _RTMP, _URL_LOW, _RTMP_LOW, _URL_HD, _RTMP_HD = range(8, 16)
_TIMESTAMP, _HISTORY, _GEO, _NEW = range(16, 20)
_MIN_COLUMNS: Final = _TIMESTAMP + 1

_LIST_DATE: Final = re.compile(r"^(\d{2})\.(\d{2})\.(\d{4}), ?(\d{2}):(\d{2})$", re.ASCII)
_DURATION_TEXT: Final = re.compile(r"^(\d{1,3}):([0-5]\d):([0-5]\d)$", re.ASCII)
_GEO_CODES: Final = frozenset({"DE", "AT", "CH", "FR", "EU"})
_UNRESTRICTED: Final = frozenset({"", "WELT", "NONE", "WORLD", "ALL"})


class FilmlistError(SourceError):
    """The film list is malformed, truncated or exceeds a limit."""

    code: ClassVar[str] = "invalid_filmlist"


@dataclass(frozen=True, slots=True)
class FilmlistHeader:
    created_at: datetime | None
    """When MServer wrote the list (UTC)."""
    list_id: str


@dataclass(frozen=True, slots=True)
class FilmEntry:
    channel: str
    topic: str
    title: str
    description: str
    published_at: datetime | None
    duration_seconds: int | None
    size_bytes: int | None
    url: str
    url_low: str | None = None
    url_hd: str | None = None
    url_subtitle: str | None = None
    url_website: str | None = None
    geo: frozenset[str] = frozenset()
    """Regions the item is restricted to (``DE``, ``AT``, ``CH``, ``FR``,
    ``EU``); empty means no restriction is known."""

    @property
    def entry_id(self) -> str:
        """Stable id across list updates: channel, topic, title and page URL."""
        return entry_id(self.channel, self.topic, self.title, self.url_website or self.url)


def entry_id(channel: str, topic: str, title: str, link: str) -> str:
    key = "\x1f".join((channel.casefold(), topic.casefold(), title.casefold(), link))
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]


def clean_text(value: object, max_length: int, *, keep_newlines: bool = False) -> str:
    """Printable text only, whitespace collapsed, cut at ``max_length``."""
    if not isinstance(value, str):
        return ""
    if keep_newlines:
        lines = (
            " ".join("".join(c for c in line if c.isprintable()).split())
            for line in value.splitlines()
        )
        text = "\n".join(line for line in lines if line)
    else:
        text = " ".join("".join(c if c.isprintable() else " " for c in value).split())
    return text[:max_length]


def valid_link(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        check_remote_url(value)
    except ValueError:
        return None
    return value


def expand_url(base: str, value: str) -> str | None:
    """Resolve a ``<n>|<suffix>`` reference against ``base``; full URLs pass."""
    count, bar, suffix = value.partition("|")
    if not bar:
        return valid_link(value)
    length = parse_decimal(count, max_digits=6)
    if length is None or length > len(base):
        return None
    return valid_link(base[:length] + suffix)


def parse_duration(value: str) -> int | None:
    match = _DURATION_TEXT.fullmatch(value.strip())
    if not match:
        return None
    hours, minutes, seconds = (int(part) for part in match.groups())
    return hours * 3600 + minutes * 60 + seconds


def parse_geo(value: str) -> frozenset[str]:
    """``DE-AT-CH`` to ``{"DE", "AT", "CH"}``; unknown parts are kept as given."""
    text = value.strip().upper()
    if text in _UNRESTRICTED:
        return frozenset()
    if text in {"DACH"}:
        return frozenset({"DE", "AT", "CH"})
    return frozenset(part for part in re.split(r"[-_ ,]+", text) if part)


def _parse_list_date(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    match = _LIST_DATE.fullmatch(value.strip())
    if not match:
        return None
    day, month, year, hour, minute = (int(part) for part in match.groups())
    try:
        return datetime(year, month, day, hour, minute, tzinfo=UTC)
    except ValueError:
        return None


def _header_from(value: object) -> FilmlistHeader:
    if not isinstance(value, list):
        msg = "film list header is not a list"
        raise FilmlistError(msg)
    created = _parse_list_date(value[1]) if len(value) > 1 else None
    list_id = value[4] if len(value) > 4 and isinstance(value[4], str) else ""
    return FilmlistHeader(created_at=created, list_id=clean_text(list_id, 100))


def _int_or_none(value: str) -> int | None:
    return parse_decimal(value.strip(), max_digits=12)


class FilmlistParser:
    """Incremental parser: feed text, receive entries.

    ``channels`` limits the result to these channel names (case-insensitive).
    Malformed entries are skipped and counted in ``skipped``.
    """

    def __init__(
        self,
        *,
        channels: Iterable[str] = (),
        max_entries: int = 3_000_000,
        max_entry_chars: int = MAX_ENTRY_CHARS,
    ) -> None:
        self.header: FilmlistHeader | None = None
        self.entries_read = 0
        self.skipped = 0
        self._channels = frozenset(name.casefold() for name in channels)
        self._max_entries = max_entries
        self._max_entry_chars = max_entry_chars
        self._decoder = json.JSONDecoder()
        self._buffer = ""
        self._state = "start"
        self._key: str | None = None
        self._headers_seen = 0
        self._channel = ""
        self._topic = ""

    def feed(self, text: str) -> list[FilmEntry]:
        self._buffer += text
        return self._parse(final=False)

    def close(self) -> list[FilmEntry]:
        entries = self._parse(final=True)
        if self._state != "end":
            msg = "film list is truncated"
            raise FilmlistError(msg)
        if self.header is None:
            msg = "film list has no header"
            raise FilmlistError(msg)
        return entries

    def _parse(self, *, final: bool) -> list[FilmEntry]:
        entries: list[FilmEntry] = []
        buffer = self._buffer
        pos = 0
        length = len(buffer)
        while True:
            while pos < length and buffer[pos] in " \t\r\n":
                pos += 1
            if pos >= length:
                break
            if self._state == "end":
                msg = "unexpected data after the film list"
                raise FilmlistError(msg)
            if self._state == "start":
                if buffer[pos] != "{":
                    msg = "film list does not start with an object"
                    raise FilmlistError(msg)
                pos += 1
                self._state = "key"
                continue
            if self._state == "separator":
                if buffer[pos] == ",":
                    pos += 1
                    self._state = "key"
                    continue
                if buffer[pos] == "}":
                    pos += 1
                    self._state = "end"
                    continue
                msg = "film list entries are not separated correctly"
                raise FilmlistError(msg)
            if self._state == "colon":
                if buffer[pos] != ":":
                    msg = "film list key without value"
                    raise FilmlistError(msg)
                pos += 1
                self._state = "value"
                continue
            if self._state == "key" and buffer[pos] == "}" and self._key is None:
                pos += 1
                self._state = "end"
                continue
            try:
                value, end = self._decoder.raw_decode(buffer, pos)
            except json.JSONDecodeError:
                if final:
                    msg = "film list is truncated or not valid JSON"
                    raise FilmlistError(msg) from None
                if length - pos > self._max_entry_chars:
                    msg = "film list entry is too large"
                    raise FilmlistError(msg) from None
                break
            except (ValueError, RecursionError):
                # Numbers beyond Python's digit limit, values nested too deeply.
                msg = "film list entry cannot be decoded"
                raise FilmlistError(msg) from None
            if end - pos > self._max_entry_chars:
                msg = "film list entry is too large"
                raise FilmlistError(msg)
            if nesting_exceeds(value, MAX_ENTRY_NESTING):
                # Some Python versions decode deep nesting without RecursionError.
                msg = "film list entry cannot be decoded"
                raise FilmlistError(msg)
            pos = end
            if self._state == "key":
                if not isinstance(value, str):
                    msg = "film list key is not a string"
                    raise FilmlistError(msg)
                self._key = value
                self._state = "colon"
                continue
            self._state = "separator"
            entry = self._handle(self._key, value)
            self._key = None
            if entry is not None:
                entries.append(entry)
        self._buffer = buffer[pos:]
        return entries

    def _handle(self, key: str | None, value: object) -> FilmEntry | None:
        if key == "Filmliste":
            if self._headers_seen == 0:
                self.header = _header_from(value)
            self._headers_seen += 1
            return None
        if key != "X":
            return None
        self.entries_read += 1
        if self.entries_read > self._max_entries:
            msg = "film list has too many entries"
            raise FilmlistError(msg)
        if not isinstance(value, list) or len(value) < _MIN_COLUMNS:
            self.skipped += 1
            return None
        row = [item if isinstance(item, str) else "" for item in value]
        if row[_CHANNEL]:
            self._channel = clean_text(row[_CHANNEL], 100)
        if row[_TOPIC]:
            self._topic = clean_text(row[_TOPIC], MAX_TOPIC_LENGTH)
        if self._channels and self._channel.casefold() not in self._channels:
            return None
        entry = self._entry(row)
        if entry is None:
            self.skipped += 1
        return entry

    def _entry(self, row: list[str]) -> FilmEntry | None:
        title = clean_text(row[_TITLE], MAX_TITLE_LENGTH)
        url = valid_link(row[_URL])
        if not title or not self._channel or url is None:
            return None
        timestamp = _int_or_none(row[_TIMESTAMP])
        size_mb = _int_or_none(row[_SIZE])
        return FilmEntry(
            channel=self._channel,
            topic=self._topic,
            title=title,
            description=clean_text(row[_DESCRIPTION], MAX_DESCRIPTION_LENGTH, keep_newlines=True),
            published_at=datetime.fromtimestamp(timestamp, UTC) if timestamp else None,
            duration_seconds=parse_duration(row[_DURATION]),
            size_bytes=size_mb * 1024 * 1024 if size_mb else None,
            url=url,
            url_low=expand_url(url, row[_URL_LOW]) if row[_URL_LOW] else None,
            url_hd=expand_url(url, row[_URL_HD]) if row[_URL_HD] else None,
            url_subtitle=valid_link(row[_SUBTITLE]),
            url_website=valid_link(row[_WEBSITE]),
            geo=parse_geo(row[_GEO]) if len(row) > _GEO else frozenset(),
        )


class FilmlistDecoder:
    """Bytes of an ``.xz`` or plain JSON film list to text, with a size limit.

    The format is detected from the first bytes. ``max_bytes`` limits the
    decompressed size (protection against compression bombs).
    """

    def __init__(self, *, max_bytes: int) -> None:
        self._max_bytes = max_bytes
        self._total = 0
        self._head = b""
        self._compressed: bool | None = None
        self._lzma: lzma.LZMADecompressor | None = None
        self._text = codecs.getincrementaldecoder("utf-8")(errors="replace")

    def decode(self, data: bytes) -> str:
        if self._compressed is None:
            self._head += data
            if len(self._head) < len(XZ_MAGIC):
                return ""
            data, self._head = self._head, b""
            self._compressed = data.startswith(XZ_MAGIC)
        if self._compressed:
            raw = self._decompress(data)
        else:
            self._count(len(data))
            raw = data
        return self._text.decode(raw)

    def finish(self) -> str:
        if self._compressed is None:
            data, self._head = self._head, b""
            self._compressed = False
            self._count(len(data))
            return self._text.decode(data, final=True)
        if self._compressed and (self._lzma is None or not self._lzma.eof):
            msg = "compressed film list is truncated"
            raise FilmlistError(msg)
        return self._text.decode(b"", final=True)

    def _count(self, size: int) -> None:
        self._total += size
        if self._total > self._max_bytes:
            msg = "film list exceeds the size limit"
            raise FilmlistError(msg)

    def _decompress(self, data: bytes) -> bytes:
        """Decompress in bounded steps, counting as it goes; handles
        concatenated xz streams and trailing stream padding."""
        parts: list[bytes] = []
        while True:
            if self._lzma is None or self._lzma.eof:
                if self._lzma is not None:
                    data = self._lzma.unused_data + data
                if not data.strip(b"\x00"):
                    break
                self._lzma = lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
            elif not data and self._lzma.needs_input:
                break
            try:
                part = self._lzma.decompress(data, max_length=_DECOMPRESS_CHUNK)
            except lzma.LZMAError:
                msg = "film list is not a valid xz file"
                raise FilmlistError(msg) from None
            data = b""
            self._count(len(part))
            parts.append(part)
        return b"".join(parts)
