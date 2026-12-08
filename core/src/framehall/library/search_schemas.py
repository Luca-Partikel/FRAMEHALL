"""Response bodies of ``GET /search`` and ``GET /people/{id}``."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field

from framehall.library.item_schemas import ItemSummary
from framehall.library.models import PersonRole

ReasonKind = Literal["same_title", "person", "genre", "keyword", "year", "spelling"]


class PersonResult(BaseModel):
    id: uuid.UUID
    name: str = Field(description="Plain text.")
    image: str | None = Field(description="Photo URL on this server, or null.")
    known_for: PersonRole = Field(description="The role with the most items in the library.")
    item_count: int = Field(description="Movies, shows and videos the profile may see.")
    items: list[ItemSummary] = Field(description="Up to 12 of them, newest first.")


class YearResult(BaseModel):
    from_: int = Field(alias="from", serialization_alias="from")
    to: int
    items: list[ItemSummary] = Field(description="Newest first.")

    model_config = {"populate_by_name": True}


class GenreResult(BaseModel):
    name: str = Field(description="The genre as the library spells it.")
    items: list[ItemSummary] = Field(description="Newest first.")


class LookedUp(BaseModel):
    title: str = Field(description="Plain text, from the provider.")
    year: int | None
    kind: Literal["movie", "show"]
    provider: str


class SuggestionReason(BaseModel):
    kind: ReasonKind = Field(description="Clients ignore kinds they do not know.")
    role: PersonRole | None = Field(default=None, description="For `person`.")
    name: str | None = Field(
        default=None,
        description="For `person` (the name), `genre` (in the server's metadata language) "
        "and `keyword`. Plain text.",
    )


class Suggestion(BaseModel):
    item: ItemSummary
    because: list[SuggestionReason] = Field(description="At most two, strongest first.")


class Suggestions(BaseModel):
    looked_up: LookedUp | None = Field(
        description="The title the provider found for the query; null when suggestions "
        "are by spelling."
    )
    items: list[Suggestion]


class SearchResults(BaseModel):
    q: str
    items: list[ItemSummary] = Field(
        description="Movies, shows and videos by title, best first; episodes whose title "
        "matches exactly follow their show."
    )
    people: list[PersonResult]
    year: YearResult | None = Field(description="When the query is a year or a decade.")
    genre: GenreResult | None = Field(description="When the query names a genre.")
    suggestions: Suggestions | None = Field(description="When fewer than 3 items match, else null.")


class PersonItem(BaseModel):
    item: ItemSummary
    roles: list[PersonRole]
    character: str | None = Field(description="Cast only. Plain text.")


class PersonPage(BaseModel):
    id: uuid.UUID
    name: str = Field(description="Plain text.")
    image: str | None
    known_for: PersonRole
    items: list[PersonItem] = Field(description="Every item the profile may see, newest first.")
