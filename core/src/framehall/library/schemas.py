"""Request and response bodies of the library endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, field_validator

from framehall.library.models import (
    LIBRARY_NAME_MAX_LENGTH,
    MAX_PATH_LENGTH,
    Library,
    LibraryKind,
    RootProblemKind,
    ScanState,
)
from framehall.profiles.models import LANGUAGE_MAX_LENGTH, LANGUAGE_PATTERN

MAX_ROOTS_PER_LIBRARY = 32

LibraryName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=LIBRARY_NAME_MAX_LENGTH),
]
RootPath = Annotated[str, StringConstraints(min_length=1, max_length=MAX_PATH_LENGTH)]
_LANGUAGE = Field(
    default=None,
    max_length=LANGUAGE_MAX_LENGTH,
    pattern=LANGUAGE_PATTERN,
    description="Preferred metadata language (BCP 47, for example `de`); null for the default.",
)
_ROOTS = Field(
    min_length=1,
    max_length=MAX_ROOTS_PER_LIBRARY,
    description=(
        "Absolute folder paths inside the server's media folders (`FRAMEHALL_MEDIA_ROOTS`). "
        "Stored resolved; no two roots of any libraries may overlap."
    ),
)


def _no_control_characters(value: str) -> str:
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in value):
        msg = "must not contain control characters"
        raise ValueError(msg)
    return value


class ScanOut(BaseModel):
    state: ScanState
    job_id: uuid.UUID | None
    started_at: datetime | None
    finished_at: datetime | None
    error: str | None = Field(description="Error code of the last failed scan.")


class RootProblem(BaseModel):
    path: str = Field(description="The library root, as in `roots`.")
    problem: RootProblemKind = Field(
        description="What the last scan of the root found. `empty`: the folder is there "
        "but holds no media files, while the library still has entries from it (often a "
        "share that is not mounted); the entries are kept. `unavailable`: the folder is "
        "missing, not a folder, a link or outside the media folders; the entries are kept."
    )
    items: int = Field(
        description="Movies, episodes, tracks and videos with a file in this root: what "
        "removing the root's entries would take."
    )


class LibraryOut(BaseModel):
    id: uuid.UUID
    name: str
    kind: LibraryKind
    language: str | None
    item_count: int = Field(
        description="Movies, shows, artists or videos the active profile may see."
    )
    scan: ScanOut
    roots: list[str] | None = Field(
        description="Server folders; only for holders of `libraries.manage`, otherwise null."
    )
    root_problems: list[RootProblem] | None = Field(
        description="Roots the last scan could not use, sorted by path; empty when every "
        "root was fine or before the first scan. Only for holders of `libraries.manage`, "
        "otherwise null.",
    )
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(
        cls,
        library: Library,
        *,
        item_count: int,
        roots: list[str] | None,
        root_problems: list[RootProblem] | None,
    ) -> LibraryOut:
        return cls(
            id=library.id,
            name=library.name,
            kind=library.kind,
            language=library.language,
            item_count=item_count,
            scan=ScanOut(
                state=library.scan_state,
                job_id=library.scan_job_id,
                started_at=library.scan_started_at,
                finished_at=library.scan_finished_at,
                error=library.scan_error,
            ),
            roots=roots,
            root_problems=root_problems,
            created_at=library.created_at,
            updated_at=library.updated_at,
        )


class LibraryCreate(BaseModel):
    model_config = {"extra": "forbid"}

    name: LibraryName
    kind: LibraryKind
    language: str | None = _LANGUAGE
    roots: list[RootPath] = _ROOTS

    _check_name = field_validator("name")(_no_control_characters)


class LibraryUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    name: LibraryName | None = None
    language: str | None = _LANGUAGE
    roots: list[RootPath] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_ROOTS_PER_LIBRARY,
        description="Replaces the roots. Items of removed roots are removed; files are never "
        "touched. Added roots start a scan.",
    )

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str | None) -> str | None:
        return None if value is None else _no_control_characters(value)


class EmptyRootsRemoval(BaseModel):
    model_config = {"extra": "forbid"}

    roots: list[RootPath] = Field(
        min_length=1,
        max_length=MAX_ROOTS_PER_LIBRARY,
        description="Roots of the library, as in `roots`, whose entries go if the scan "
        "finds the root empty.",
    )


class ScanAccepted(BaseModel):
    job_id: uuid.UUID


class FolderOut(BaseModel):
    name: str
    path: str


class FolderPageOut(BaseModel):
    path: str | None = Field(description="The listed folder; null when listing the media roots.")
    parent: str | None = Field(description="Its parent, or null at a media root.")
    folders: list[FolderOut]
    next_cursor: str | None
