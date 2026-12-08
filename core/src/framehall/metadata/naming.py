"""What a file is, judged by its path inside a library.

The library scan passes every file's path *relative to its library root*
together with the library kind; :func:`parse_media_path` says whether the
file is a media item (movie, episode, track, personal video) and what its
name tells about it: titles, years, editions, season and episode numbers,
air dates, artists, albums, tracks and provider id hints. The scan uses that
to group files into items, and the matcher uses it to query providers.

The rules follow the layouts other media servers document, so existing
libraries work unchanged (``docs/metadata/NAMING.md``)::

    Movies/Title (Year)/Title (Year) - Edition.ext
    Movies/Title.Year.1080p.BluRay.x264-GROUP.ext
    Shows/Show (Year)/Season 01/Show - S01E02 - Title.ext   (also 1x02, S01E01-E02)
    Shows/Show/Show - 2024-03-15 - Title.ext                (daily shows)
    Music/Artist/Album (Year)/01 - Title.ext                (CD1/, Disc 2/ subfolders)

This module never touches the file system: the caller has already checked
the path against the library roots (Security LR-1 to LR-4) and passes only
names, so parsing cannot open, follow or stat anything.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import PurePosixPath
from typing import Final, Literal

from framehall.metadata.ids import clean_external_ids

type LibraryKind = Literal["movies", "shows", "music", "videos"]
type ParsedKind = Literal["movie", "episode", "track", "video"]

VIDEO_EXTENSIONS: Final = frozenset(
    {
        "3gp", "asf", "avi", "divx", "f4v", "flv", "m2t", "m2ts", "m4v", "mk3d", "mkv",
        "mov", "mp4", "mpeg", "mpg", "mts", "mxf", "ogm", "ogv", "rm", "rmvb", "ts",
        "webm", "wmv", "wtv",
    }
)  # fmt: skip
AUDIO_EXTENSIONS: Final = frozenset(
    {
        "aac", "aif", "aifc", "aiff", "alac", "ape", "caf", "dsf", "flac", "m4a", "m4b",
        "mka", "mp2", "mp3", "mpc", "oga", "ogg", "opus", "tak", "tta", "wav", "wma", "wv",
    }
)  # fmt: skip

MAX_PATH_LENGTH: Final = 4096
MAX_EPISODES_PER_FILE: Final = 20
_MIN_YEAR: Final = 1880

# Folders that never hold library items: NAS and OS housekeeping, disc
# structures (not supported yet) and sample folders.
_SYSTEM_DIRS: Final = frozenset(
    {
        "@eadir", "@recycle", "#recycle", "#snapshot", "$recycle.bin", "lost+found",
        "system volume information", "video_ts", "audio_ts", "bdmv", "certificate",
        "sample", "samples",
    }
)  # fmt: skip
# Bonus material folders inside a movie or show folder (Plex and Jellyfin names).
_EXTRAS_DIRS: Final = frozenset(
    {
        "behind the scenes", "deleted scenes", "extra", "extras", "featurettes",
        "interviews", "other", "scenes", "shorts", "trailers", "backdrops",
        "theme-music", "theme-videos", "clips",
    }
)  # fmt: skip
_EXTRAS_SUFFIX: Final = re.compile(
    r"-(?:behindthescenes|deleted|featurette|interview|scene|short|trailer|other|extra|clip)$",
    re.IGNORECASE,
)
_SAMPLE: Final = re.compile(r"(?:^|[._-])sample(?:$|[._-])", re.IGNORECASE)
_NON_ITEM_STEMS: Final = frozenset({"sample", "trailer", "theme", "backdrop"})

# Tokens of scene-style names that end a title: resolutions, sources,
# codecs, audio formats, HDR flags, release flags and language tags.
_STOP_WORDS: Final = frozenset(
    {
        "480p", "480i", "576p", "576i", "720p", "1080p", "1080i", "2160p", "4320p", "4k", "8k",
        "uhd", "hd", "sd", "fhd", "bluray", "blu-ray", "bdrip", "brrip", "bdremux", "remux",
        "webrip", "web-dl", "webdl", "web", "hdtv", "pdtv", "dvdrip", "dvdscr", "dvd", "dvd9",
        "dvd5", "hdrip", "hddvd", "tvrip", "vhsrip", "x264", "x265", "h264", "h265", "h.264",
        "h.265", "hevc", "avc", "xvid", "divx", "av1", "vp9", "mpeg2", "10bit", "8bit", "dts",
        "dts-hd", "dtshd", "ac3", "eac3", "aac", "aac2.0", "dd5.1", "dd+", "ddp", "ddp5.1",
        "ddp2.0", "truehd", "atmos", "flac", "mp3", "hdr", "hdr10", "hdr10+", "hdr10plus",
        "dv", "dovi", "sdr", "proper", "repack", "rerip", "internal", "limited", "multi",
        "dual", "dl", "german", "deutsch", "english", "french", "dubbed", "subbed", "ac3d",
        "ld", "md", "nf", "amzn", "dsnp", "hmax", "atvp", "itunes", "cam", "ts-scr",
        "telesync", "complete", "nfofix", "readnfo",
    }
)  # fmt: skip
_EDITION_WORDS: Final = frozenset(
    {
        "extended", "uncut", "unrated", "remastered", "theatrical", "imax", "criterion",
        "directors", "director's", "dc", "final", "ultimate", "special", "collectors",
        "anniversary", "restored", "redux",
    }
)  # fmt: skip
_GENERIC_STEMS: Final = frozenset({"movie", "film", "video", "main", "feature", "title"})
# Language and version labels that broadcaster downloads (MediathekView) and
# others put after the title: "Skyfall (Englisch)", "(OmU)", "- Hörfassung".
# A trailing group is a label when all its words are in _TAG_WORDS and one of
# them is in _TAG_STRONG (accents removed, lower case).
_TAG_STRONG: Final = frozenset(
    {
        "englisch", "english", "deutsch", "german", "franzosisch", "french", "italienisch",
        "spanisch", "deutsche", "deutschen", "englische", "englischen", "original",
        "originalversion", "originalfassung", "originalton", "ov", "omu", "omeu", "ome",
        "untertitel", "untertiteln", "ut", "audiodeskription", "ad", "horfassung",
        "gebardensprache", "dgs", "vost", "vostfr", "vf", "vo", "synchronfassung",
        "subtitles", "subtitled", "sprache",
    }
)  # fmt: skip
_TAG_WORDS: Final = _TAG_STRONG | frozenset(
    {"mit", "ohne", "und", "in", "fassung", "version", "klare", "leichte", "with", "and"}
)
_MAX_TAG_WORDS: Final = 6
_MAX_TAG_LENGTH: Final = 200
_TAG_WORD_SPLIT: Final = re.compile(r"[\W_]+")
_TITLE_SEPARATORS: Final = (" - ", " \u2013 ")

_ID_HINT: Final = re.compile(
    r"[\[{](imdb|imdbid|tmdb|tmdbid|tvdb|tvdbid)[-=]([a-z0-9]{1,16})[\]}]", re.IGNORECASE
)
_EDITION_HINT: Final = re.compile(r"\{edition-([^{}]{1,80})\}", re.IGNORECASE)
_PART: Final = re.compile(r"[\s._-]+(?:cd|dvd|part|pt|disc|disk)[\s._-]*(\d{1,2})$", re.IGNORECASE)
_YEAR_IN_BRACKETS: Final = re.compile(r"^(.*)[\(\[]((?:18|19|20)\d\d)[\)\]](.*)$")
_YEAR_TOKEN: Final = re.compile(r"(?:18|19|20)\d\d")
_BRACKETED: Final = re.compile(r"\[[^\]]*\]|\{[^}]*\}")
_EMPTY_PARENS: Final = re.compile(r"\(\s*\)")
_SPACES: Final = re.compile(r"\s+")
_SCENE_SPLIT: Final = re.compile(r"[\s._]+")
_SINGLE_LETTER: Final = re.compile(r"[A-Za-z]")
_TRAILING_ACRONYM: Final = re.compile(r"(?:^|[\s.])(?:[A-Za-z]\.){2,}$")

_SEASON_DIR: Final = re.compile(
    r"^(?:season|staffel|saison|temporada|stagione|seizoen|series|s)[\s._-]*(\d{1,4})"
    r"(?:$|[\s._-]|\s*\()",
    re.IGNORECASE,
)
_SPECIALS_DIRS: Final = frozenset({"specials", "special", "season 0", "staffel 0", "extras"})
_SXXEYY: Final = re.compile(r"(?<![a-z0-9])s(\d{1,4})[\s._-]?e(\d{1,4})(?!\d)", re.IGNORECASE)
_MORE_E: Final = re.compile(r"(?:[\s._]?-[\s._]?|[\s._]?)(?:s\d{1,4})?e(\d{1,4})(?!\d)", re.I)
_MORE_DASH: Final = re.compile(r"-(\d{1,4})(?![\dp])", re.IGNORECASE)
_NXNN: Final = re.compile(r"(?<![a-z0-9])(\d{1,2})x(\d{1,3})(?!\d)", re.IGNORECASE)
_MORE_X: Final = re.compile(r"(?:-\d{1,2})?x(\d{1,3})(?!\d)", re.IGNORECASE)
_ISO_DATE: Final = re.compile(r"(?<!\d)((?:19|20)\d\d)[.\-_ ](\d\d)[.\-_ ](\d\d)(?!\d)")
_EU_DATE: Final = re.compile(r"(?<!\d)(\d\d)[.\-](\d\d)[.\-]((?:19|20)\d\d)(?!\d)")
_EPISODE_WORD: Final = re.compile(
    r"(?:^|[\s._-])(?:episode|folge|ep|e)[\s._]?(\d{1,4})(?!\d)", re.IGNORECASE
)
_ABSOLUTE: Final = re.compile(r"\s-\s(\d{1,4})(?:v\d)?(?=$|\s|\[|\()")
_LEADING_NUMBER: Final = re.compile(r"^(\d{1,3})(?:$|[\s._-]+)")
_SEASON_IN_NAME: Final = re.compile(r"(?<![a-z0-9])s(\d{1,2})(?![\de0-9])", re.IGNORECASE)

_DISC_DIR: Final = re.compile(r"^(?:cd|disc|disk)[\s._-]*(\d{1,2})$", re.IGNORECASE)
_TRACK: Final = re.compile(r"^(?:(\d{1,2})[-.](\d{1,3})|(\d{1,3}))(?:\.|\s*-\s*|[\s_]+)(.+)$")
_ALBUM_YEAR_FIRST: Final = re.compile(r"^[\(\[]?((?:18|19|20)\d\d)[\)\]]?\s*[-.]?\s+(.+)$")


@dataclass(frozen=True, slots=True)
class ParsedMedia:
    """What a file's path says about it. Fields that do not apply are ``None``.

    - ``title``: movie title, episode title, track title or video title.
    - ``edition``: the version label (``Director's Cut``, ``2160p``).
    - ``part``: for movies split over several files (``cd1``, ``part2``).
    - ``episode_numbers``: one number, or several for a multi-episode file;
      empty when a file in a shows library carries no episode number.
    - ``external_ids``: provider ids found in the path (``[imdbid-tt0111161]``,
      ``{tmdb-603}``), with keys from :mod:`framehall.metadata.ids`.
    """

    kind: ParsedKind
    title: str | None = None
    year: int | None = None
    edition: str | None = None
    part: int | None = None
    show_title: str | None = None
    show_year: int | None = None
    season_number: int | None = None
    episode_numbers: tuple[int, ...] = ()
    air_date: date | None = None
    artist: str | None = None
    album: str | None = None
    album_year: int | None = None
    disc_number: int | None = None
    track_number: int | None = None
    external_ids: dict[str, str] = field(default_factory=dict, hash=False)


def parse_media_path(relative: PurePosixPath, kind: LibraryKind) -> ParsedMedia | None:
    """Parse a file path relative to its library root.

    Returns ``None`` when the file is not a library item: wrong extension for
    the library kind, hidden files, NAS housekeeping folders, samples,
    trailers and other extras, theme songs, and disc structures (VIDEO_TS,
    BDMV), which are not supported yet. Raises ``ValueError`` for absolute
    paths or paths with ``..``: the caller must pass a checked relative path.
    """
    parts = _checked_parts(relative)
    *dirs, name = parts
    stem, extension = _split_extension(name)
    if not stem or any(part.startswith(".") for part in parts):
        return None
    if any(part.lower() in _SYSTEM_DIRS for part in dirs):
        return None
    if kind == "music":
        return _parse_track(dirs, stem) if extension in AUDIO_EXTENSIONS else None
    if extension not in VIDEO_EXTENSIONS:
        return None
    if _is_extra(dirs, stem):
        return None
    match kind:
        case "movies":
            return _parse_movie(dirs, stem)
        case "shows":
            return _parse_episode(dirs, stem)
        case "videos":
            return _parse_video(stem)
    msg = f"unknown library kind: {kind}"  # pragma: no cover - Literal is exhaustive
    raise ValueError(msg)


def _checked_parts(relative: PurePosixPath) -> tuple[str, ...]:
    text = str(relative)
    if relative.is_absolute() or not relative.parts:
        msg = "media path must be relative to its library root"
        raise ValueError(msg)
    if ".." in relative.parts or "\x00" in text or len(text) > MAX_PATH_LENGTH:
        msg = "media path contains '..', a NUL character or is too long"
        raise ValueError(msg)
    return tuple(part for part in relative.parts if part != ".")


def _split_extension(name: str) -> tuple[str, str]:
    stem, dot, extension = name.rpartition(".")
    if not dot:
        return name, ""
    return stem, extension.lower()


def _is_extra(dirs: list[str], stem: str) -> bool:
    if any(part.lower() in _EXTRAS_DIRS for part in dirs[1:]):
        return True
    lowered = stem.lower()
    return (
        lowered in _NON_ITEM_STEMS
        or _EXTRAS_SUFFIX.search(stem) is not None
        or _SAMPLE.search(stem) is not None
    )


def _current_year() -> int:
    return datetime.now(UTC).year


def _valid_year(text: str) -> int | None:
    year = int(text)
    return year if _MIN_YEAR <= year <= _current_year() + 5 else None


def _valid_date(year: str, month: str, day: str) -> date | None:
    try:
        value = date(int(year), int(month), int(day))
    except ValueError:
        return None
    return value if _MIN_YEAR <= value.year <= _current_year() + 5 else None


# --- titles -----------------------------------------------------------------


def _clean(text: str) -> str | None:
    """Readable title text: scene separators to spaces, trimmed, or ``None``."""
    text = _EMPTY_PARENS.sub("", text)
    if " " not in text.strip() and re.search(r"[._]", text):
        text = _join_scene_tokens([t for t in _SCENE_SPLIT.split(text) if t])
    else:
        text = text.replace("_", " ")
    text = _SPACES.sub(" ", text).strip(" -_,;:")
    if not _TRAILING_ACRONYM.search(text):
        text = text.rstrip(". ")
    return text or None


def _join_scene_tokens(tokens: list[str]) -> str:
    """Join scene tokens with spaces, keeping acronyms such as ``S.W.A.T.``."""
    words: list[str] = []
    acronym: list[str] = []
    for token in tokens:
        if _SINGLE_LETTER.fullmatch(token):
            acronym.append(token)
            continue
        if acronym:
            words.append(_acronym(acronym))
            acronym = []
        words.append(token)
    if acronym:
        words.append(_acronym(acronym))
    return " ".join(words)


def _acronym(letters: list[str]) -> str:
    return letters[0] if len(letters) == 1 else ".".join(letters) + "."


def _is_stop_word(token: str) -> bool:
    lowered = token.lower()
    if lowered in _STOP_WORDS:
        return True
    # Release group suffixes such as "x264-GROUP" or "WEB-DL-GROUP".
    head = lowered.split("-", 1)[0]
    return head in _STOP_WORDS and "-" in lowered


def _is_version_tag(text: str) -> bool:
    if len(text) > _MAX_TAG_LENGTH:
        return False
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    folded = "".join(char for char in decomposed if not unicodedata.combining(char))
    words = [word for word in _TAG_WORD_SPLIT.split(folded) if word]
    return (
        0 < len(words) <= _MAX_TAG_WORDS
        and all(word in _TAG_WORDS for word in words)
        and any(word in _TAG_STRONG for word in words)
    )


def _strip_version_tags(text: str) -> str:
    """``text`` without trailing language or version labels (``(Englisch)``,
    ``[OmU]``, ``- Audiodeskription``); never leaves it empty."""
    for _ in range(4):
        shorter = _without_last_tag(text)
        if shorter is None:
            break
        text = shorter
    return text


def _without_last_tag(text: str) -> str | None:
    stripped = text.rstrip(" ._")
    if stripped.endswith((")", "]")):
        start = stripped.rfind("(" if stripped.endswith(")") else "[")
        if start > 0 and _is_version_tag(stripped[start + 1 : -1]):
            head = stripped[:start].rstrip(" ._-")
            if head:
                return head
    for separator in _TITLE_SEPARATORS:
        head, found, tail = stripped.rpartition(separator)
        if found and head.strip(" ._-") and _is_version_tag(tail):
            return head.rstrip(" ._-")
    return None


def title_without_labels(title: str) -> str:
    """``title`` without trailing language or accessibility labels:
    ``Skyfall`` for ``Skyfall (Englisch)``; never empty."""
    return _strip_version_tags(title)


def title_fallbacks(title: str) -> tuple[str, ...]:
    """Titles to try, in order, when ``title`` finds no match as a whole.

    A title stored before language labels were dropped first loses them
    (``Skyfall (Englisch)`` gives ``Skyfall``). A ``Series - Title`` name then
    gives what follows the series: ``James Bond 007 - Skyfall`` gives
    ``Skyfall``; ``A - B - C`` gives ``B - C`` and ``C``. Parts without a
    letter, shorter than two characters or made only of edition words
    (``Extended``) are left out.
    """
    cleaned = _strip_version_tags(title)
    candidates = [cleaned] if cleaned != title else []
    normalised = cleaned.replace(_TITLE_SEPARATORS[1], _TITLE_SEPARATORS[0])
    parts = [part.strip() for part in normalised.split(_TITLE_SEPARATORS[0])]
    if len(parts) >= 2 and parts[0]:
        candidates += [_TITLE_SEPARATORS[0].join(parts[1:]), parts[-1]]
    found: list[str] = []
    for candidate in candidates:
        words = candidate.lower().split()
        if (
            len(candidate) >= 2
            and any(char.isalpha() for char in candidate)
            and not all(word in _EDITION_WORDS for word in words)
            and candidate != title
            and candidate not in found
        ):
            found.append(candidate)
    return tuple(found)


def _take_ids(text: str) -> tuple[str, dict[str, str]]:
    found: dict[str, str] = {}
    for match in _ID_HINT.finditer(text):
        key = match.group(1).lower().removesuffix("id")
        found.setdefault(key, match.group(2))
    return _ID_HINT.sub(" ", text), clean_external_ids(found)


@dataclass(frozen=True, slots=True)
class _Name:
    title: str | None
    year: int | None = None
    edition: str | None = None
    part: int | None = None
    external_ids: dict[str, str] = field(default_factory=dict, hash=False)


def _parse_name(text: str, *, tags: bool = True) -> _Name:
    """Title, year, edition, part and id hints from a movie-like name.

    With ``tags``, trailing language and version labels are dropped, before
    and after the year (``Skyfall (Englisch)``, ``Skyfall (OV) (2012)``).
    """
    if not tags:
        return _parse_plain_name(text)
    name = _parse_plain_name(_strip_version_tags(text))
    if name.title is None:
        return name
    title = _strip_version_tags(name.title)
    return name if title == name.title else replace(name, title=title)


def _parse_plain_name(text: str) -> _Name:
    text, ids = _take_ids(text)
    edition: str | None = None
    if (hint := _EDITION_HINT.search(text)) is not None:
        edition = _clean(hint.group(1))
        text = _EDITION_HINT.sub(" ", text)
    part: int | None = None
    if (part_match := _PART.search(text)) is not None:
        part = int(part_match.group(1)) or None
        text = text[: part_match.start()]

    bracketed = _YEAR_IN_BRACKETS.match(text)
    if bracketed is not None and _valid_year(bracketed.group(2)) is not None:
        title = _clean(_BRACKETED.sub(" ", bracketed.group(1)))
        if title is not None:
            rest = _BRACKETED.sub(" ", bracketed.group(3)).strip()
            if edition is None and rest.startswith("-"):
                edition = _clean(rest.lstrip("- "))
            return _Name(title, int(bracketed.group(2)), edition, part, ids)

    return _parse_scene_name(_BRACKETED.sub(" ", text), edition, part, ids)


def _parse_scene_name(
    text: str, edition: str | None, part: int | None, ids: dict[str, str]
) -> _Name:
    tokens = [token for token in _SCENE_SPLIT.split(text) if token]
    year_index: int | None = None
    end = len(tokens)
    for index, token in enumerate(tokens):
        if _is_stop_word(token) and index > 0:
            end = index
            break
        if index > 0 and _YEAR_TOKEN.fullmatch(token) and _valid_year(token) is not None:
            year_index = index
    if year_index is None:
        return _Name(_clean(_join_scene_tokens(tokens[:end]) or text), None, edition, part, ids)
    if edition is None:
        tail = tokens[year_index + 1 : end]
        if tail and any(token.lower() in _EDITION_WORDS for token in tail):
            edition = " ".join(tail)
    title = _clean(_join_scene_tokens(tokens[:year_index]))
    return _Name(title, int(tokens[year_index]), edition, part, ids)


# --- movies -----------------------------------------------------------------


def _parse_movie(dirs: list[str], stem: str) -> ParsedMedia:
    from_file = _parse_name(stem)
    chosen = from_file
    ids = dict(from_file.external_ids)
    if dirs:
        from_folder = _parse_name(dirs[-1])
        ids = {**from_folder.external_ids, **from_file.external_ids}
        generic = from_file.title is None or from_file.title.lower() in _GENERIC_STEMS
        if from_folder.title is not None and (
            (from_file.year is None and (from_folder.year is not None or generic))
            or (from_file.year is not None and from_folder.year == from_file.year)
        ):
            chosen = _Name(
                from_folder.title,
                from_folder.year,
                from_file.edition or from_folder.edition,
                from_file.part,
            )
    return ParsedMedia(
        kind="movie",
        title=chosen.title,
        year=chosen.year,
        edition=chosen.edition,
        part=chosen.part,
        external_ids=ids,
    )


# --- episodes ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Episode:
    start: int
    end: int
    season: int | None
    numbers: tuple[int, ...]
    air_date: date | None = None


def _expand(first: int, more: list[tuple[str, int]]) -> tuple[int, ...]:
    """Episode numbers from ``E01E02`` (list) or ``E01-E03`` (range)."""
    numbers = [first]
    for separator, number in more:
        last = numbers[-1]
        if separator == "-" and last < number <= last + MAX_EPISODES_PER_FILE:
            numbers.extend(range(last + 1, number + 1))
        elif number not in numbers:
            numbers.append(number)
    return tuple(numbers[:MAX_EPISODES_PER_FILE])


def _find_episode(stem: str) -> _Episode | None:
    if (match := _SXXEYY.search(stem)) is not None:
        more: list[tuple[str, int]] = []
        position = match.end()
        while True:
            follow = _MORE_E.match(stem, position) or _MORE_DASH.match(stem, position)
            if follow is None:
                break
            more.append(("-" if "-" in follow.group(0) else "", int(follow.group(1))))
            position = follow.end()
        numbers = _expand(int(match.group(2)), more)
        return _Episode(match.start(), position, int(match.group(1)), numbers)
    if (match := _NXNN.search(stem)) is not None:
        more = []
        position = match.end()
        while (follow := _MORE_X.match(stem, position)) is not None:
            more.append(("-" if follow.group(0).startswith("-") else "", int(follow.group(1))))
            position = follow.end()
        numbers = _expand(int(match.group(2)), more)
        return _Episode(match.start(), position, int(match.group(1)), numbers)
    for pattern, order in ((_ISO_DATE, (1, 2, 3)), (_EU_DATE, (3, 2, 1))):
        if (match := pattern.search(stem)) is not None:
            aired = _valid_date(*(match.group(index) for index in order))
            if aired is not None:
                return _Episode(match.start(), match.end(), None, (), aired)
    if (match := _EPISODE_WORD.search(stem)) is not None:
        whole = match.group(0)
        start = match.start() + len(whole) - len(whole.lstrip(" ._-"))
        return _Episode(start, match.end(), None, (int(match.group(1)),))
    if (match := _ABSOLUTE.search(stem)) is not None:
        return _Episode(match.start(), match.end(), None, (int(match.group(1)),))
    return None


def season_folder_number(name: str) -> int | None:
    """The season a folder name stands for (``Season 01``, ``Staffel 2``,
    ``S03``; ``Specials`` is 0), or ``None`` for any other folder."""
    if name.lower() in _SPECIALS_DIRS:
        return 0
    match = _SEASON_DIR.match(name)
    return int(match.group(1)) if match is not None else None


def _episode_title(text: str) -> str | None:
    text = _BRACKETED.sub(" ", text).strip(" -._")
    if not text:
        return None
    tokens = [token for token in _SCENE_SPLIT.split(text) if token]
    if " " not in text and any(_is_stop_word(token) for token in tokens):
        end = next(i for i, token in enumerate(tokens) if _is_stop_word(token))
        return _clean(" ".join(tokens[:end]))
    if " " in text:
        words = text.split(" ")
        stops = [i for i, word in enumerate(words) if _is_stop_word(word.strip("[]()"))]
        if stops:
            text = " ".join(words[: stops[0]])
    return _clean(text)


def _parse_episode(dirs: list[str], stem: str) -> ParsedMedia:
    season_index: int | None = None
    season_from_folder: int | None = None
    for index in range(len(dirs) - 1, -1, -1):
        season = season_folder_number(dirs[index])
        if season is not None:
            season_index, season_from_folder = index, season
            break
    if season_index is not None:
        show_dir = dirs[season_index - 1] if season_index > 0 else None
    else:
        show_dir = dirs[-1] if dirs else None

    found = _find_episode(stem)
    prefix = stem[: found.start] if found is not None else ""
    leading = _LEADING_NUMBER.match(stem) if found is None and season_index is not None else None
    if leading is not None and not _YEAR_TOKEN.fullmatch(leading.group(1)):
        found = _Episode(0, leading.end(), None, (int(leading.group(1)),))

    show = _show_name(show_dir, prefix)
    file_ids = _take_ids(stem)[1]
    title = _episode_title(stem[found.end :]) if found is not None else _clean(stem)
    if title is not None:
        title = _strip_version_tags(title)
    season = found.season if found is not None else None
    if season is None:
        season = season_from_folder
    return ParsedMedia(
        kind="episode",
        title=title,
        show_title=show.title,
        show_year=show.year,
        season_number=season,
        episode_numbers=found.numbers if found is not None else (),
        air_date=found.air_date if found is not None else None,
        external_ids={**show.external_ids, **file_ids},
    )


def _show_name(show_dir: str | None, prefix: str) -> _Name:
    """Show title and year from the show folder, else from the file name."""
    if show_dir is not None and _SXXEYY.search(show_dir) is None:
        folder = show_dir
        if (pack := _SEASON_IN_NAME.search(folder)) is not None:
            # A season pack folder ("Show.Name.S01.1080p.WEB"): its prefix names the show.
            folder = folder[: pack.start()]
        name = _parse_name(folder)
        if name.title is not None:
            return _Name(name.title, name.year, external_ids=name.external_ids)
    name = _parse_name(prefix) if prefix.strip(" -._") else _Name(None)
    return _Name(name.title, name.year, external_ids=name.external_ids)


# --- music and personal videos ----------------------------------------------


def _album_name(text: str) -> tuple[str | None, int | None]:
    if (year_first := _ALBUM_YEAR_FIRST.match(text)) is not None:
        year = _valid_year(year_first.group(1))
        if year is not None:
            return _clean(year_first.group(2)), year
    name = _parse_name(text, tags=False)
    return name.title, name.year


def _parse_track(dirs: list[str], stem: str) -> ParsedMedia:
    disc: int | None = None
    folders = list(dirs)
    if folders and (disc_match := _DISC_DIR.match(folders[-1])) is not None:
        disc = int(disc_match.group(1)) or None
        folders.pop()
    artist: str | None = None
    album: str | None = None
    album_year: int | None = None
    if len(folders) >= 2:
        artist = _clean(folders[-2])
        album, album_year = _album_name(folders[-1])
    elif folders:
        artist = _clean(folders[0])

    track: int | None = None
    title: str | None = stem
    if (match := _TRACK.match(stem)) is not None:
        if match.group(1) is not None:
            disc = disc or int(match.group(1)) or None
            track = int(match.group(2)) or None
        else:
            track = int(match.group(3)) or None
        title = match.group(4)
    if title is not None and " - " in title:
        head, _, tail = title.partition(" - ")
        if artist is None or head.strip().casefold() == artist.casefold():
            artist = artist or _clean(head)
            title = tail
    return ParsedMedia(
        kind="track",
        title=_clean(title) if title else None,
        artist=artist,
        album=album,
        album_year=album_year,
        disc_number=disc,
        track_number=track,
    )


def _parse_video(stem: str) -> ParsedMedia:
    aired: date | None = None
    if (match := _ISO_DATE.match(stem)) is not None:
        aired = _valid_date(match.group(1), match.group(2), match.group(3))
    title = _clean(_strip_version_tags(stem.replace("_", " ")))
    return ParsedMedia(
        kind="video", title=title, year=aired.year if aired else None, air_date=aired
    )
