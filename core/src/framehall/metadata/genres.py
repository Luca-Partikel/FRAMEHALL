"""Genres under one key whatever the language or source.

Providers and ``.nfo`` files name genres in the server's metadata language
(TMDB: "Krimi" in German, "Crime" in English), TVmaze in English, and people
write their own ("Sci-Fi", "Doku"). FRAMEHALL compares and searches genres by
a stable key (``crime``, ``science_fiction``) and shows the name in the
viewer's language with :func:`genre_name`.

TMDB's combined TV genres ("Action & Adventure", "Sci-Fi & Fantasy", "War &
Politics") give both keys. Unknown names give no key; the original text is
kept for display by the caller.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from typing import Final

# key: (English, German, French)
_NAMES: Final[dict[str, tuple[str, str, str]]] = {
    "action": ("Action", "Action", "Action"),
    "adventure": ("Adventure", "Abenteuer", "Aventure"),
    "animation": ("Animation", "Animation", "Animation"),
    "anime": ("Anime", "Anime", "Anime"),
    "biography": ("Biography", "Biografie", "Biographie"),
    "comedy": ("Comedy", "Komödie", "Comédie"),
    "crime": ("Crime", "Krimi", "Policier"),
    "documentary": ("Documentary", "Dokumentarfilm", "Documentaire"),
    "drama": ("Drama", "Drama", "Drame"),
    "family": ("Family", "Familie", "Familial"),
    "fantasy": ("Fantasy", "Fantasy", "Fantastique"),
    "history": ("History", "Historie", "Histoire"),
    "horror": ("Horror", "Horror", "Horreur"),
    "kids": ("Kids", "Kinder", "Enfants"),
    "music": ("Music", "Musik", "Musique"),
    "musical": ("Musical", "Musical", "Comédie musicale"),
    "mystery": ("Mystery", "Mystery", "Mystère"),
    "news": ("News", "Nachrichten", "Actualités"),
    "politics": ("Politics", "Politik", "Politique"),
    "reality": ("Reality", "Reality-TV", "Téléréalité"),
    "romance": ("Romance", "Liebesfilm", "Romance"),
    "science_fiction": ("Science Fiction", "Science Fiction", "Science-Fiction"),
    "soap": ("Soap", "Seifenoper", "Feuilleton"),
    "sport": ("Sport", "Sport", "Sport"),
    "talk": ("Talk", "Talkshow", "Talk-show"),
    "thriller": ("Thriller", "Thriller", "Thriller"),
    "tv_movie": ("TV Movie", "TV-Film", "Téléfilm"),
    "war": ("War", "Kriegsfilm", "Guerre"),
    "western": ("Western", "Western", "Western"),
}
_LANGUAGES: Final = ("en", "de", "fr")

GENRE_KEYS: Final = frozenset(_NAMES)

# More spellings (compared after _fold), including TVmaze's genre names.
_ALIASES: Final[dict[str, tuple[str, ...]]] = {
    "action and adventure": ("action", "adventure"),
    "action adventure": ("action", "adventure"),
    "sci fi and fantasy": ("science_fiction", "fantasy"),
    "sci fi fantasy": ("science_fiction", "fantasy"),
    "war and politics": ("war", "politics"),
    "krieg und politik": ("war", "politics"),
    "sci fi": ("science_fiction",),
    "scifi": ("science_fiction",),
    "science fiction": ("science_fiction",),
    "sf": ("science_fiction",),
    "kriminalfilm": ("crime",),
    "krimi": ("crime",),
    "espionage": ("thriller",),
    "spionage": ("thriller",),
    "legal": ("drama",),
    "medical": ("drama",),
    "supernatural": ("fantasy",),
    "anime": ("anime", "animation"),
    "nature": ("documentary",),
    "travel": ("documentary",),
    "children": ("kids",),
    "kinderfilm": ("kids", "family"),
    "familienfilm": ("family",),
    "zeichentrick": ("animation",),
    "trickfilm": ("animation",),
    "dokumentation": ("documentary",),
    "doku": ("documentary",),
    "documentaire": ("documentary",),
    "historienfilm": ("history",),
    "historisch": ("history",),
    "historical": ("history",),
    "biopic": ("biography",),
    "biographie": ("biography",),
    "romantik": ("romance",),
    "romantic": ("romance",),
    "liebe": ("romance",),
    "romantische komodie": ("romance", "comedy"),
    "romantic comedy": ("romance", "comedy"),
    "sports": ("sport",),
    "war film": ("war",),
    "krieg": ("war",),
    "musikfilm": ("music",),
    "tv film": ("tv_movie",),
    "fernsehfilm": ("tv_movie",),
    "film tv": ("tv_movie",),
    "reality tv": ("reality",),
    "talk show": ("talk",),
    "seifenoper": ("soap",),
    "nachrichten": ("news",),
    "aventure": ("adventure",),
    "policier": ("crime",),
    "drame": ("drama",),
    "comedie": ("comedy",),
    "horreur": ("horror",),
    "guerre": ("war",),
    "familial": ("family",),
    "fantastique": ("fantasy",),
    "histoire": ("history",),
    "musique": ("music",),
    "mystere": ("mystery",),
    "telefilm": ("tv_movie",),
}

# TMDB genre ids (movie and TV lists); the same id means the same genre in
# every language.
TMDB_GENRES: Final[dict[int, tuple[str, ...]]] = {
    12: ("adventure",),
    14: ("fantasy",),
    16: ("animation",),
    18: ("drama",),
    27: ("horror",),
    28: ("action",),
    35: ("comedy",),
    36: ("history",),
    37: ("western",),
    53: ("thriller",),
    80: ("crime",),
    99: ("documentary",),
    878: ("science_fiction",),
    9648: ("mystery",),
    10402: ("music",),
    10749: ("romance",),
    10751: ("family",),
    10752: ("war",),
    10759: ("action", "adventure"),
    10762: ("kids",),
    10763: ("news",),
    10764: ("reality",),
    10765: ("science_fiction", "fantasy"),
    10766: ("soap",),
    10767: ("talk",),
    10768: ("war", "politics"),
    10770: ("tv_movie",),
}

_NON_WORD: Final = re.compile(r"[\W_]+")
_MAX_NAME: Final = 100


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text[:_MAX_NAME])
    stripped = "".join(char for char in decomposed if not unicodedata.combining(char))
    lowered = stripped.casefold().replace("&", " and ")
    return " ".join(word for word in _NON_WORD.split(lowered) if word)


def _build_lookup() -> dict[str, tuple[str, ...]]:
    lookup: dict[str, tuple[str, ...]] = {}
    for key, names in _NAMES.items():
        lookup[_fold(key.replace("_", " "))] = (key,)
        for name in names:
            lookup.setdefault(_fold(name), (key,))
    for alias, keys in _ALIASES.items():
        lookup[_fold(alias)] = keys
    return lookup


_LOOKUP: Final = _build_lookup()


def genre_keys(name: str) -> tuple[str, ...]:
    """The keys a genre name stands for; ``()`` when it is not known."""
    return _LOOKUP.get(_fold(name), ())


def genre_keys_of(names: Iterable[str]) -> tuple[str, ...]:
    """Keys of several names, each once, in order."""
    found: dict[str, None] = {}
    for name in names:
        for key in genre_keys(name):
            found.setdefault(key)
    return tuple(found)


def genre_name(key: str, language: str = "en") -> str:
    """The display name of ``key`` in ``language`` (ISO 639-1; English otherwise)."""
    names = _NAMES.get(key)
    if names is None:
        msg = f"unknown genre key: {key!r}"
        raise ValueError(msg)
    code = language[:2].lower()
    return names[_LANGUAGES.index(code)] if code in _LANGUAGES else names[0]
