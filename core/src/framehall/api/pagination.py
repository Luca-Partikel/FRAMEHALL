"""Cursor pagination (ADR-0007): ``{"items": [...], "next_cursor": ...}``.

Cursors are opaque to clients. Internally they carry the id of the last item
of a page; UUIDv7 ids are time ordered, so paging by id is paging by creation
time.
"""

from __future__ import annotations

import base64
import binascii
import uuid
from typing import Annotated

from fastapi import Query
from pydantic import BaseModel

from framehall.api.errors import AppError

DEFAULT_LIMIT = 50
MAX_LIMIT = 200

LimitParam = Annotated[
    int, Query(ge=1, le=MAX_LIMIT, description=f"Page size (default {DEFAULT_LIMIT}).")
]
CursorParam = Annotated[
    str | None,
    Query(max_length=64, description="The `next_cursor` of the previous page."),
]


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None


def encode_cursor(last_id: uuid.UUID) -> str:
    return base64.urlsafe_b64encode(last_id.bytes).rstrip(b"=").decode("ascii")


def decode_cursor(cursor: str | None) -> uuid.UUID | None:
    """The id stored in ``cursor``; a malformed cursor is a 400 problem."""
    if cursor is None:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        return uuid.UUID(bytes=raw)
    except (binascii.Error, ValueError) as exc:
        raise AppError(400, "invalid_cursor", "The cursor is not valid.") from exc
