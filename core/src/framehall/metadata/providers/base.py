"""The interface every metadata provider implements."""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from typing import ClassVar, Final

from framehall.metadata.ids import ExternalIdKey
from framehall.metadata.models import Attribution, Candidate, Details, MediaType, SeasonInfo

MAX_QUERY_LENGTH: Final = 200
_LANGUAGE_TAG: Final = re.compile(r"[a-z]{2}(?:-[A-Z]{2})?")


def check_language(language: str) -> str:
    """``de`` or ``de-DE``; anything else is refused before it reaches a URL."""
    if not _LANGUAGE_TAG.fullmatch(language):
        msg = f"invalid language tag: {language!r}"
        raise ValueError(msg)
    return language


def search_text(title: str) -> str:
    """The title as a provider query: single-line and length-limited."""
    return " ".join(title.split())[:MAX_QUERY_LENGTH]


class MetadataProvider(ABC):
    """A source of titles, descriptions, people, artwork and ratings.

    Implementations translate their responses into :mod:`framehall.metadata.models`
    and raise only :class:`framehall.metadata.providers.MetadataProviderError`
    subclasses. ``language`` arguments are ``de`` or ``de-DE`` style tags.
    """

    name: ClassVar[str]
    display_name: ClassVar[str]
    attribution: ClassVar[Attribution]
    media_types: ClassVar[frozenset[MediaType]]

    def supports(self, media_type: MediaType) -> bool:
        return media_type in self.media_types

    @abstractmethod
    async def search(
        self, media_type: MediaType, title: str, year: int | None, *, language: str
    ) -> list[Candidate]:
        """Candidates for a title, best first as the provider ranks them."""

    @abstractmethod
    async def details(self, media_type: MediaType, provider_id: str, *, language: str) -> Details:
        """Everything about one entry; raises ``ProviderNotFoundError`` when it is gone."""

    @abstractmethod
    async def season(self, show_id: str, season_number: int, *, language: str) -> SeasonInfo:
        """One season of a show with its episodes."""

    @abstractmethod
    async def find(self, media_type: MediaType, key: ExternalIdKey, value: str) -> list[Candidate]:
        """Entries known under another provider's id (``imdb``, ``tvdb``); may be empty."""
