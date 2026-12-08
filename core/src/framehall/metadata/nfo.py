"""Reading ``.nfo`` files (Kodi format, also written by Jellyfin, Emby and tools).

An ``.nfo`` file is either XML with a root element ``<movie>``,
``<tvshow>``, ``<season>``, ``<episodedetails>`` (several of them for a
multi-episode file) or ``<musicvideo>``, or a plain text file with a link to
a provider page (``https://www.themoviedb.org/movie/603``), or XML followed by
such a link. :func:`read_nfo` returns what FRAMEHALL uses from it: titles,
dates, plot, genres, studios, certification and age rating, season and
episode numbers, people and provider ids, and whether the file asks to keep
the metadata as it is (``<lockdata>``).

The input is untrusted: it is capped at :data:`MAX_NFO_BYTES`, files with a
document type or entity declaration are not parsed as XML (entity expansion
attacks), only text encodings are honoured, every text value is trimmed and
length-limited, and the work for one file is linear in its size: list fields,
repeated elements and link searches stop after fixed counts.
"""

from __future__ import annotations

import codecs
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date
from itertools import islice
from typing import Final, Literal

from framehall.metadata.ids import clean_external_ids
from framehall.metadata.ratings import age_from_certification
from framehall.metadata.text import strip_unsafe

MAX_NFO_BYTES: Final = 512 * 1024
MAX_PEOPLE: Final = 100
MAX_LIST_ITEMS: Final = 30
_MAX_SHORT_TEXT: Final = 500
_MAX_LONG_TEXT: Final = 20_000
# Upper bounds for the work on one file: elements visited per list field,
# characters of one list element, ``<uniqueid>`` elements, episode roots and
# provider links looked at.
_MAX_LIST_ELEMENTS: Final = 200
_MAX_LIST_TEXT: Final = 2_000
_MAX_UNIQUE_IDS: Final = 50
_MAX_EPISODES: Final = 50
_MAX_LINK_HITS: Final = 20
_MAX_LINK_PATH: Final = 200
_MAX_DECLARATION: Final = 200

type NfoKind = Literal["movie", "show", "season", "episode", "video"]

_ROOTS: Final[dict[str, NfoKind]] = {
    "movie": "movie",
    "tvshow": "show",
    "season": "season",
    "episodedetails": "episode",
    "musicvideo": "video",
}
_DECLARATION: Final = re.compile(r"^\s*<\?xml[^>]*\?>", re.IGNORECASE)
_ENCODING: Final = re.compile(rb"""^\s*<\?xml[^>]*encoding\s*=\s*["']([A-Za-z0-9._-]{1,40})["']""")
# Codec names (as ``codecs.lookup`` spells them) that decode text. Anything
# else a file declares (``zlib``, ``base64``, ``idna``, ``undefined`` ...) is
# read as UTF-8.
_TEXT_CODECS: Final = re.compile(
    r"utf-(?:8|8-sig|16|16-le|16-be|32|32-le|32-be)|ascii|iso8859-\d{1,2}|cp\d{3,5}"
    r"|mac-[a-z]+|koi8-[a-z]|shift_jis(?:_2004|x0213)?|euc_(?:jp|kr|jis_2004|jisx0213)"
    r"|gb2312|gbk|gb18030|big5(?:hkscs)?|tis-620"
)
_FORBIDDEN: Final = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)", re.IGNORECASE)
# Each link pattern is tried only where its fixed prefix occurs, at most
# _MAX_LINK_HITS times, and reads at most _MAX_LINK_PATH characters there.
_URL_IDS: Final = (
    ("tmdb", "themoviedb.org/", re.compile(r"themoviedb\.org/(?:movie|tv)/(\d{1,12})")),
    ("imdb", "imdb.com/title/", re.compile(r"imdb\.com/title/(tt\d{7,10})")),
    (
        "tvdb",
        "thetvdb.com/",
        re.compile(
            rf"thetvdb\.com/(?:dereferrer/series/|[^\s<>\"']{{0,{_MAX_LINK_PATH}}}?[?&/]id[=/])"
            r"(\d{1,12})"
        ),
    ),
)
_UNIQUEID_TYPES: Final = {
    "tmdb": "tmdb",
    "imdb": "imdb",
    "tvdb": "tvdb",
    "musicbrainz": "musicbrainz",
}
_LEGACY_ID_TAGS: Final = {"tmdbid": "tmdb", "imdbid": "imdb", "imdb_id": "imdb", "tvdbid": "tvdb"}
_IMDB_ID: Final = re.compile(r"tt\d{7,10}")
_LIST_SEPARATOR: Final = " / "


@dataclass(frozen=True, slots=True)
class NfoPerson:
    name: str
    role: str | None = None
    order: int | None = None


@dataclass(frozen=True, slots=True)
class NfoData:
    """Fields read from an ``.nfo`` file. ``kind`` is ``None`` for a link-only file."""

    kind: NfoKind | None = None
    title: str | None = None
    original_title: str | None = None
    sort_title: str | None = None
    year: int | None = None
    release_date: date | None = None
    overview: str | None = None
    tagline: str | None = None
    runtime_minutes: int | None = None
    genres: tuple[str, ...] = ()
    studios: tuple[str, ...] = ()
    certification: str | None = None
    age_rating: int | None = None
    show_title: str | None = None
    season_number: int | None = None
    episode_numbers: tuple[int, ...] = ()
    air_date: date | None = None
    directors: tuple[str, ...] = ()
    cast: tuple[NfoPerson, ...] = ()
    external_ids: dict[str, str] = field(default_factory=dict, hash=False)
    locked: bool = False


def read_nfo(data: bytes, *, country: str | None = None) -> NfoData | None:
    """Parse an ``.nfo`` file's bytes; ``None`` when nothing usable is in it.

    ``country`` (ISO 3166-1 alpha-2) picks the certification when the file
    lists several (``US:PG-13 / DE:12``); without it, or when that country is
    missing, the highest age among them is used.
    """
    if len(data) > MAX_NFO_BYTES or not data.strip():
        return None
    text = _decode(data)
    url_ids = _ids_from_urls(text)
    roots = [] if _FORBIDDEN.search(text) else _parse_roots(text)
    if not roots:
        return NfoData(external_ids=url_ids) if url_ids else None
    return _from_roots(roots, url_ids, country)


def _decode(data: bytes) -> str:
    if data.startswith(codecs.BOM_UTF8):
        return data[len(codecs.BOM_UTF8) :].decode("utf-8", errors="replace")
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    encoding = "utf-8"
    if (declared := _ENCODING.match(data[:_MAX_DECLARATION])) is not None:
        try:
            name = codecs.lookup(declared.group(1).decode("ascii")).name
        except LookupError:
            name = "utf-8"
        if _TEXT_CODECS.fullmatch(name):
            encoding = name
    try:
        return data.decode(encoding, errors="replace")
    except (LookupError, UnicodeError):
        return data.decode("utf-8", errors="replace")


def _ids_from_urls(text: str) -> dict[str, str]:
    lowered = text.lower()
    found: dict[str, str] = {}
    for key, prefix, pattern in _URL_IDS:
        position = lowered.find(prefix)
        hits = 0
        while position >= 0 and hits < _MAX_LINK_HITS:
            window = lowered[position : position + len(prefix) + _MAX_LINK_PATH + 64]
            if (match := pattern.match(window)) is not None:
                found[key] = match.group(1)
                break
            hits += 1
            position = lowered.find(prefix, position + 1)
    return clean_external_ids(found)


def _parse_roots(text: str) -> list[ET.Element]:
    body = _DECLARATION.sub("", text, count=1)
    # Multi-episode files hold several root elements, and link lines may follow
    # the XML: a wrapper element makes every variant one document.
    end = body.rfind(">")
    if end < 0:
        return []
    try:
        wrapper = ET.fromstring(f"<nfo>{body[: end + 1]}</nfo>")  # noqa: S314
    except ET.ParseError:
        return []
    return [child for child in wrapper if child.tag.lower() in _ROOTS]


def _raw(element: ET.Element, tag: str) -> str | None:
    child = element.find(tag)
    return child.text if child is not None else None


def _text(element: ET.Element, tag: str, limit: int = _MAX_SHORT_TEXT) -> str | None:
    return _clean_text(_raw(element, tag), limit)


def _clean_text(
    value: str | None, limit: int = _MAX_SHORT_TEXT, *, multiline: bool = False
) -> str | None:
    if value is None:
        return None
    value = strip_unsafe(value)
    if multiline:
        lines = [" ".join(line.split()) for line in value.strip().splitlines()]
        cleaned = "\n".join(lines).strip()
    else:
        cleaned = " ".join(value.split())
    return cleaned[:limit] or None


def _int(value: str | None, *, maximum: int) -> int | None:
    if value is None:
        return None
    text = value.strip()
    if not text.isascii() or not text.isdigit() or len(text) > 6:
        return None
    number = int(text)
    return number if number <= maximum else None


def _date(value: str | None) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def _list(element: ET.Element, tag: str) -> tuple[str, ...]:
    values: dict[str, None] = {}
    for index, child in enumerate(element.iterfind(tag)):
        if index >= _MAX_LIST_ELEMENTS:
            break
        collapsed = " ".join((child.text or "")[:_MAX_LIST_TEXT].split())
        for part in collapsed.split(_LIST_SEPARATOR):
            cleaned = _clean_text(part)
            if cleaned is not None:
                values.setdefault(cleaned)
            if len(values) >= MAX_LIST_ITEMS:
                return tuple(values)
    return tuple(values)


def _external_ids(element: ET.Element, kind: NfoKind) -> dict[str, str]:
    found: dict[str, str] = {}
    unique = sorted(
        islice(element.iterfind("uniqueid"), _MAX_UNIQUE_IDS),
        key=lambda child: child.get("default") != "true",
    )
    for child in unique:
        key = _UNIQUEID_TYPES.get((child.get("type") or "").strip().lower())
        if key is not None and child.text:
            found.setdefault(key, child.text.strip())
    for tag, key in _LEGACY_ID_TAGS.items():
        value = _text(element, tag)
        if value is not None:
            found.setdefault(key, value)
    legacy = _text(element, "id")
    if legacy is not None:
        if _IMDB_ID.fullmatch(legacy):
            found.setdefault("imdb", legacy)
        elif kind == "show" and legacy.isdigit():
            found.setdefault("tvdb", legacy)
    return clean_external_ids(found)


def _season_number(element: ET.Element) -> int | None:
    for tag in ("season", "seasonnumber"):
        number = _int(_text(element, tag), maximum=10_000)
        if number is not None:
            return number
    return None


def _people(element: ET.Element) -> tuple[NfoPerson, ...]:
    people: list[NfoPerson] = []
    for actor in islice(element.iterfind("actor"), MAX_PEOPLE):
        name = _text(actor, "name")
        if name is None:
            continue
        people.append(
            NfoPerson(
                name=name,
                role=_text(actor, "role"),
                order=_int(_text(actor, "order"), maximum=10_000),
            )
        )
    return tuple(people)


def _certification(element: ET.Element, country: str | None) -> tuple[str | None, int | None]:
    raw = _text(element, "mpaa") or _text(element, "certification")
    if raw is None:
        return None, None
    entries = [entry for entry in raw.split(_LIST_SEPARATOR) if entry.strip()]
    wanted = (country or "").upper()
    ages: list[int] = []
    for entry in entries:
        age = age_from_certification(entry)
        if age is None:
            continue
        if wanted and entry.strip().upper().startswith(f"{wanted}:"):
            return raw, age
        ages.append(age)
    return raw, max(ages) if ages else None


def _from_roots(roots: list[ET.Element], url_ids: dict[str, str], country: str | None) -> NfoData:
    first = roots[0]
    kind = _ROOTS[first.tag.lower()]
    episodes: list[int] = []
    if kind == "episode":
        for root in roots[:_MAX_EPISODES]:
            number = _int(_text(root, "episode"), maximum=100_000)
            if number is not None and number not in episodes:
                episodes.append(number)
    certification, age_rating = _certification(first, country)
    released = _date(_text(first, "premiered")) or _date(_text(first, "releasedate"))
    aired = _date(_text(first, "aired"))
    year = _int(_text(first, "year"), maximum=9999)
    if year is None and (released or aired) is not None:
        year = (released or aired or date.min).year
    overview = _clean_text(
        _raw(first, "plot") or _raw(first, "outline"), _MAX_LONG_TEXT, multiline=True
    )
    ids = {**url_ids, **_external_ids(first, kind)}
    locked = (_text(first, "lockdata") or "").lower() == "true"
    return NfoData(
        kind=kind,
        title=_text(first, "title"),
        original_title=_text(first, "originaltitle"),
        sort_title=_text(first, "sorttitle"),
        year=year,
        release_date=released,
        overview=overview,
        tagline=_text(first, "tagline"),
        runtime_minutes=_int(_text(first, "runtime"), maximum=10_000),
        genres=_list(first, "genre"),
        studios=_list(first, "studio"),
        certification=certification,
        age_rating=age_rating,
        show_title=_text(first, "showtitle"),
        season_number=_season_number(first),
        episode_numbers=tuple(episodes),
        air_date=aired,
        directors=_list(first, "director"),
        cast=_people(first),
        external_ids=ids,
        locked=locked,
    )
