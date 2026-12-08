"""Subtitle files next to a video (sidecar subtitles).

``Title (2010).mkv`` can have ``Title (2010).de.srt``,
``Title (2010).en.sdh.srt``, ``Title (2010).German.forced.ass`` or
``Title (2010).srt`` beside it. :func:`parse_sidecar_subtitle` says whether a
file name is such a subtitle for a given video and what its name says:
language, forced, hearing impaired (SDH), default and a free-text label.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from framehall.media import language_tag, normalize_language

# Extension → FFmpeg codec name, as the media analysis reports embedded tracks.
# ``.sub`` is left out: it is MicroDVD text or the data half of a VobSub pair
# (read through its ``.idx``), and the name alone cannot tell which.
SUBTITLE_FORMATS: Final = {
    "srt": "subrip",
    "vtt": "webvtt",
    "ass": "ass",
    "ssa": "ass",
    "smi": "sami",
    "sup": "hdmv_pgs_subtitle",
    "idx": "dvd_subtitle",
}
TEXT_FORMATS: Final = frozenset({"subrip", "webvtt", "ass", "sami"})

_FORCED: Final = frozenset({"forced", "foreign"})
_SDH: Final = frozenset({"sdh", "cc", "hoh", "hi"})
_DEFAULT: Final = frozenset({"default"})
# Three-letter codes without an ISO 639-1 code that subtitle files use.
_EXTRA_CODES: Final = frozenset({"fil", "yue", "gsw", "nds"})
_LANGUAGE_NAMES: Final = {
    "arabic": "ara", "brazilian": "por", "chinese": "zho", "czech": "ces", "danish": "dan",
    "dansk": "dan", "deutsch": "deu", "dutch": "nld", "englisch": "eng", "english": "eng",
    "espanol": "spa", "español": "spa", "finnish": "fin", "francais": "fra", "français": "fra",
    "french": "fra", "german": "deu", "greek": "ell", "hebrew": "heb", "hindi": "hin",
    "hungarian": "hun", "italian": "ita", "italiano": "ita", "japanese": "jpn",
    "korean": "kor", "magyar": "hun", "nederlands": "nld", "norsk": "nor",
    "norwegian": "nor", "polish": "pol", "polski": "pol", "portuguese": "por",
    "portugues": "por", "russian": "rus", "spanish": "spa", "suomi": "fin",
    "svenska": "swe", "swedish": "swe", "turkish": "tur", "turkce": "tur",
    "türkçe": "tur", "ukrainian": "ukr",
}  # fmt: skip
MAX_NAME_LENGTH: Final = 255


@dataclass(frozen=True, slots=True)
class SidecarSubtitle:
    """What a sidecar subtitle's name says.

    ``language`` is an ISO 639-2/T code (``deu``), like the languages of
    embedded tracks. ``format`` is the FFmpeg codec name (``subrip``,
    ``webvtt``, ``ass``, ``hdmv_pgs_subtitle``). ``label`` keeps words the
    name carries that are neither language nor flag (``Commentary``).
    """

    language: str | None
    forced: bool
    sdh: bool
    default: bool
    format: str
    label: str | None

    @property
    def is_text(self) -> bool:
        return self.format in TEXT_FORMATS


def _language(token: str) -> str | None:
    lowered = token.lower()
    if lowered in _LANGUAGE_NAMES:
        return _LANGUAGE_NAMES[lowered]
    code = normalize_language(lowered)
    if code is None:
        return None
    tag = language_tag(code)
    return code if (tag is not None and len(tag) == 2) or code in _EXTRA_CODES else None


def parse_sidecar_subtitle(name: str, video_stem: str) -> SidecarSubtitle | None:
    """The subtitle ``name`` describes for the video named ``video_stem``.

    ``None`` when ``name`` is not a subtitle of that video: another stem,
    another extension, or a name that is too long. ``video_stem`` is the
    video's file name without its extension. The stem must match exactly;
    extensions and flags are case-insensitive. ``hi`` means hearing impaired
    next to a language (``en.hi``) and Hindi on its own (``hi``).
    """
    if not video_stem or len(name) > MAX_NAME_LENGTH or not name.startswith(video_stem + "."):
        return None
    tokens = name[len(video_stem) + 1 :].split(".")
    subtitle_format = SUBTITLE_FORMATS.get(tokens[-1].lower())
    if subtitle_format is None:
        return None
    middle = [token for token in tokens[:-1] if token]

    language: str | None = None
    forced = sdh = default = False
    label: list[str] = []
    hindi_candidate = False
    for token in middle:
        lowered = token.lower()
        if lowered in _FORCED:
            forced = True
        elif lowered == "hi":
            hindi_candidate = True
        elif lowered in _SDH:
            sdh = True
        elif lowered in _DEFAULT:
            default = True
        elif lowered.isdigit():
            continue
        elif language is None and (code := _language(token)) is not None:
            language = code
        else:
            label.append(token)
    if hindi_candidate:
        if language is None:
            language = "hin"
        else:
            sdh = True
    return SidecarSubtitle(
        language=language,
        forced=forced,
        sdh=sdh,
        default=default,
        format=subtitle_format,
        label=" ".join(label) or None,
    )
