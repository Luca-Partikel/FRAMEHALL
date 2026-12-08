"""Titles in the library that resemble one it does not have.

When a search finds nothing, the server looks the query up at a metadata
provider (:func:`framehall.metadata.providers.lookup_title`) and asks this
module which library items are like the title it found: same director or
creator, same writers or actors, same genres or keywords, a similar year.

Everything here is pure: Backend builds a :class:`TitleProfile` for each
visible movie and show from its tables and passes them to :func:`suggest`.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Final, Literal

from framehall.metadata.genres import GENRE_KEYS, genre_keys_of, genre_name
from framehall.metadata.models import Details, MediaType

type Role = Literal["director", "creator", "writer", "cast"]
type ReasonKind = Literal["same_title", "person", "genre", "keyword", "year"]

ROLE_WEIGHTS: Final[dict[Role, float]] = {
    "director": 5.0,
    "creator": 5.0,
    "writer": 3.0,
    "cast": 2.0,
}
GENRE_WEIGHT: Final = 1.0
KEYWORD_WEIGHT: Final = 0.5
YEAR_WEIGHT: Final = 0.5
SAME_TITLE_WEIGHT: Final = 100.0
MAX_CAST_MATCHES: Final = 3
MAX_KEYWORD_MATCHES: Final = 4
YEAR_DISTANCE: Final = 5
MIN_SCORE: Final = 2.0
MAX_SUGGESTIONS: Final = 12
MAX_REASONS: Final = 2
TARGET_CAST: Final = 10

_JOB_ROLES: Final[dict[str, Role]] = {
    "actor": "cast",
    "director": "director",
    "creator": "creator",
    "screenplay": "writer",
    "writer": "writer",
    "novel": "writer",
    "story": "writer",
}
_NON_WORD: Final = re.compile(r"[\W_]+")


def role_of_job(job: str | None) -> Role | None:
    """The role a provider job title stands for (``Screenplay`` is ``writer``)."""
    return _JOB_ROLES.get((job or "").strip().casefold())


def name_key(name: str) -> str:
    """Comparable form of a person's name: no accents, case or punctuation."""
    decomposed = unicodedata.normalize("NFKD", name[:200])
    stripped = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(word for word in _NON_WORD.split(stripped.casefold()) if word)


@dataclass(frozen=True, slots=True)
class ProfilePerson:
    role: Role
    name: str
    tmdb_id: str | None = None
    key: str = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "key", name_key(self.name))


@dataclass(frozen=True, slots=True)
class TitleProfile:
    """What similarity looks at. ``genres`` are keys from ``framehall.metadata.genres``."""

    media_type: MediaType
    title: str
    year: int | None = None
    genres: frozenset[str] = frozenset()
    people: tuple[ProfilePerson, ...] = ()
    keywords: frozenset[str] = frozenset()
    tmdb_id: str | None = None

    def __post_init__(self) -> None:
        unknown = self.genres - GENRE_KEYS
        if unknown:
            msg = f"unknown genre keys: {sorted(unknown)}"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class Reason:
    """Why an item was suggested. ``name`` is the person's name or the keyword;
    ``genre`` is a genre key (shown with :meth:`label`)."""

    kind: ReasonKind
    weight: float
    role: Role | None = None
    name: str | None = None
    genre: str | None = None

    def label(self, language: str = "en") -> str | None:
        """The name to show: a person, a genre in ``language``, or a keyword."""
        if self.genre is not None:
            return genre_name(self.genre, language)
        return self.name


@dataclass(frozen=True, slots=True)
class Similarity:
    score: float
    reasons: tuple[Reason, ...] = ()


@dataclass(frozen=True, slots=True)
class Suggestion[K]:
    key: K
    profile: TitleProfile
    score: float
    because: tuple[Reason, ...] = field(default=())


def profile_from_details(details: Details, *, max_cast: int = TARGET_CAST) -> TitleProfile:
    """The profile of a provider's title: its top ``max_cast`` actors and its crew."""
    people: list[ProfilePerson] = []
    cast = 0
    for person in details.people:
        role = role_of_job(person.job)
        if role is None:
            continue
        if role == "cast":
            if cast >= max_cast:
                continue
            cast += 1
        people.append(ProfilePerson(role, person.name, person.provider_id))
    genres = details.genre_keys or genre_keys_of(details.genres)
    return TitleProfile(
        media_type=details.media_type,
        title=details.title,
        year=details.year,
        genres=frozenset(genres),
        people=tuple(people),
        keywords=frozenset(keyword.casefold() for keyword in details.keywords),
        tmdb_id=details.external_ids.get("tmdb"),
    )


@dataclass(slots=True)
class _Target:
    name: str
    roles: set[Role]


class _TargetIndex:
    """The target's people by TMDB id and by name, built once per search."""

    def __init__(self, people: Iterable[ProfilePerson]) -> None:
        self.people: list[_Target] = []
        self.by_id: dict[str, int] = {}
        self.by_name: dict[str, int] = {}
        for person in people:
            if not person.key:
                continue
            index = self.by_id.get(person.tmdb_id) if person.tmdb_id else None
            if index is None:
                index = self.by_name.get(person.key)
            if index is None:
                index = len(self.people)
                self.people.append(_Target(person.name, set()))
            self.people[index].roles.add(person.role)
            if person.tmdb_id:
                self.by_id.setdefault(person.tmdb_id, index)
            self.by_name.setdefault(person.key, index)

    def reasons(self, other: TitleProfile) -> list[Reason]:
        found: dict[int, set[Role]] = {}
        for person in other.people:
            index = self.by_id.get(person.tmdb_id) if person.tmdb_id else None
            if index is None:
                index = self.by_name.get(person.key)
            if index is not None:
                found.setdefault(index, set()).add(person.role)
        reasons: list[Reason] = []
        for index, roles in found.items():
            wanted = self.people[index]
            weight, role = max(
                (_pair_weight(mine, theirs), mine) for mine in wanted.roles for theirs in roles
            )
            reasons.append(Reason("person", weight, role=role, name=wanted.name))
        reasons.sort(key=lambda reason: (-reason.weight, reason.name or ""))
        crew = [reason for reason in reasons if reason.weight > ROLE_WEIGHTS["cast"]]
        cast = [reason for reason in reasons if reason.weight <= ROLE_WEIGHTS["cast"]]
        return crew + cast[:MAX_CAST_MATCHES]


def _pair_weight(target_role: Role, other_role: Role) -> float:
    if target_role == other_role or {target_role, other_role} <= {"director", "creator"}:
        return ROLE_WEIGHTS[target_role]
    return min(ROLE_WEIGHTS[target_role], ROLE_WEIGHTS[other_role])


def score_similarity(target: TitleProfile, other: TitleProfile) -> Similarity:
    """How much ``other`` resembles ``target``, with the reasons, strongest first."""
    return _score(target, _TargetIndex(target.people), other)


def _score(target: TitleProfile, index: _TargetIndex, other: TitleProfile) -> Similarity:
    if (
        target.tmdb_id is not None
        and target.tmdb_id == other.tmdb_id
        and target.media_type == other.media_type
    ):
        return Similarity(SAME_TITLE_WEIGHT, (Reason("same_title", SAME_TITLE_WEIGHT),))
    reasons = index.reasons(other)
    reasons += [
        Reason("genre", GENRE_WEIGHT, genre=genre) for genre in sorted(target.genres & other.genres)
    ]
    reasons += [
        Reason("keyword", KEYWORD_WEIGHT, name=keyword)
        for keyword in sorted(target.keywords & other.keywords)[:MAX_KEYWORD_MATCHES]
    ]
    if (
        target.year is not None
        and other.year is not None
        and abs(target.year - other.year) <= YEAR_DISTANCE
    ):
        reasons.append(Reason("year", YEAR_WEIGHT))
    reasons.sort(key=lambda reason: -reason.weight)
    return Similarity(round(sum(reason.weight for reason in reasons), 2), tuple(reasons))


def suggest[K](
    target: TitleProfile,
    candidates: Iterable[tuple[K, TitleProfile]],
    *,
    limit: int = MAX_SUGGESTIONS,
    min_score: float = MIN_SCORE,
) -> list[Suggestion[K]]:
    """The ``limit`` best candidates scoring at least ``min_score``, best first.

    Each carries its :data:`MAX_REASONS` strongest reasons. Ties go to the
    closer year, then the title.
    """
    index = _TargetIndex(target.people)
    scored: list[tuple[float, int, str, Suggestion[K]]] = []
    for key, profile in candidates:
        similarity = _score(target, index, profile)
        if similarity.score < min_score:
            continue
        distance = (
            abs(target.year - profile.year)
            if target.year is not None and profile.year is not None
            else 10_000
        )
        suggestion = Suggestion(key, profile, similarity.score, similarity.reasons[:MAX_REASONS])
        scored.append((-similarity.score, distance, profile.title.casefold(), suggestion))
    scored.sort(key=lambda entry: entry[:3])
    return [entry[3] for entry in scored[:limit]]
