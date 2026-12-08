"""File name templates for downloads.

An administrator chooses how downloaded files are named, for example
``{channel}/{date:%Y-%m} {title} [{id}]``. The syntax is FRAMEHALL's own,
not Python's ``str.format``, so a template cannot reach attributes or items
of the values (``{title.__class__}``):

- ``{field}`` or ``{field:spec}``; ``{{`` and ``}}`` are literal braces.
- Text fields ``title``, ``id``, ``provider``, ``channel``, ``series``;
  spec ``.N`` keeps at most ``N`` characters (1 to 200).
- ``date`` (the publication date); spec is a date pattern from ``%Y``,
  ``%y``, ``%m``, ``%d``, ``%H``, ``%M`` and the characters ``-``, ``_``,
  ``.`` and space. Default ``%Y-%m-%d``.
- Numbers ``year`` and ``index`` (position in a playlist); spec ``0N`` pads
  to ``N`` digits (1 to 6).
- ``/`` in the template (never in a value) starts a subdirectory; at most
  three directories. The template gives the name without its extension;
  the provider adds the extension.

Every value has ``/`` and ``\\`` replaced, and every rendered directory and
file name goes through ``safe_filename``, so no template and no remote
title can produce an absolute path, ``..``, hidden files, control
characters or names that Windows shares refuse. A missing value renders
empty; an empty directory is left out and an empty file name becomes the
item id.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import PurePosixPath
from typing import Final

from framehall.sources.errors import FilenameTemplateError
from framehall.sources.models import RemoteItem
from framehall.sources.paths import MAX_NAME_BYTES, check_relative_path, safe_filename

DEFAULT_TEMPLATE: Final = "{title} [{id}]"
MAX_TEMPLATE_LENGTH: Final = 255
MAX_DIRECTORIES: Final = 3
MAX_STEM_BYTES: Final = 200
"""Leaves room for the extension and the ``.part`` suffix within 255 bytes."""

_FIELD_BODY: Final = re.compile(r"([a-z]+)(?::(.*))?", re.ASCII | re.DOTALL)
_TEXT_SPEC: Final = re.compile(r"\.([1-9][0-9]{0,2})", re.ASCII)
_NUMBER_SPEC: Final = re.compile(r"0([1-6])", re.ASCII)
_DATE_SPEC: Final = re.compile(r"(?:%[YymdHM]|[-_. ])+", re.ASCII)
_WHITESPACE: Final = re.compile(r"\s+")
_EDGE_CHARACTERS: Final = " -_.,"
_MAX_TEXT_CHARS: Final = 200


class _Kind(Enum):
    TEXT = "text"
    DATE = "date"
    NUMBER = "number"


_FIELDS: Final = {
    "title": _Kind.TEXT,
    "id": _Kind.TEXT,
    "provider": _Kind.TEXT,
    "channel": _Kind.TEXT,
    "series": _Kind.TEXT,
    "date": _Kind.DATE,
    "year": _Kind.NUMBER,
    "index": _Kind.NUMBER,
}


@dataclass(frozen=True, slots=True)
class TemplateValues:
    """The values a template can use. ``id`` is never empty."""

    id: str
    title: str = ""
    provider: str = ""
    channel: str | None = None
    series: str | None = None
    published_at: datetime | None = None
    index: int | None = None

    def __post_init__(self) -> None:
        if not self.id:
            msg = "id must not be empty"
            raise ValueError(msg)

    @classmethod
    def from_item(cls, item: RemoteItem, *, index: int | None = None) -> TemplateValues:
        return cls(
            id=item.external_id,
            title=item.title,
            provider=item.provider_id,
            channel=item.channel,
            series=item.series,
            published_at=item.published_at,
            index=index,
        )


@dataclass(frozen=True, slots=True)
class _Field:
    name: str
    kind: _Kind
    max_chars: int | None = None
    date_format: str = "%Y-%m-%d"
    width: int = 0

    def render(self, values: TemplateValues) -> str:
        if self.kind is _Kind.DATE:
            published = values.published_at
            return published.strftime(self.date_format) if published is not None else ""
        if self.kind is _Kind.NUMBER:
            number = values.index if self.name == "index" else _year(values)
            if number is None or number < 0:
                return ""
            return str(number).zfill(self.width)
        text = getattr(values, self.name) or ""
        text = _WHITESPACE.sub(" ", str(text).replace("/", "_").replace("\\", "_"))
        return text[: self.max_chars] if self.max_chars is not None else text


def _year(values: TemplateValues) -> int | None:
    return values.published_at.year if values.published_at is not None else None


type _Part = str | _Field


def _error(reason: str, position: int) -> FilenameTemplateError:
    return FilenameTemplateError(reason, position)


def _parse_field(body: str, position: int) -> _Field:
    match = _FIELD_BODY.fullmatch(body)
    if match is None:
        raise _error("invalid_field", position)
    name, spec = match.group(1), match.group(2)
    kind = _FIELDS.get(name)
    if kind is None:
        raise _error("unknown_field", position)
    if spec is None:
        return _Field(name, kind)
    if kind is _Kind.TEXT:
        text = _TEXT_SPEC.fullmatch(spec)
        if text is None or int(text.group(1)) > _MAX_TEXT_CHARS:
            raise _error("invalid_spec", position)
        return _Field(name, kind, max_chars=int(text.group(1)))
    if kind is _Kind.DATE:
        if _DATE_SPEC.fullmatch(spec) is None:
            raise _error("invalid_spec", position)
        return _Field(name, kind, date_format=spec)
    number = _NUMBER_SPEC.fullmatch(spec)
    if number is None:
        raise _error("invalid_spec", position)
    return _Field(name, kind, width=int(number.group(1)))


def _tokenize(text: str) -> list[list[_Part]]:
    components: list[list[_Part]] = [[]]
    literal: list[str] = []

    def flush() -> None:
        if literal:
            components[-1].append("".join(literal))
            literal.clear()

    position = 0
    while position < len(text):
        char = text[position]
        following = text[position + 1] if position + 1 < len(text) else ""
        if char == "{" and following == "{":
            literal.append("{")
            position += 2
        elif char == "}" and following == "}":
            literal.append("}")
            position += 2
        elif char == "{":
            end = text.find("}", position + 1)
            if end < 0 or "{" in text[position + 1 : end]:
                raise _error("unclosed_field", position)
            flush()
            components[-1].append(_parse_field(text[position + 1 : end], position))
            position = end + 1
        elif char == "}":
            raise _error("unmatched_brace", position)
        elif char == "/":
            flush()
            components.append([])
            position += 1
        elif char == "\\" or not char.isprintable():
            raise _error("invalid_character", position)
        else:
            literal.append(char)
            position += 1
    flush()
    return components


@dataclass(frozen=True, slots=True)
class FilenameTemplate:
    """A parsed, checked template. Build it with ``parse``."""

    text: str
    _components: tuple[tuple[_Part, ...], ...]

    @classmethod
    def parse(cls, text: str = DEFAULT_TEMPLATE) -> FilenameTemplate:
        if not text or len(text) > MAX_TEMPLATE_LENGTH:
            raise _error("invalid_length", 0)
        if text.startswith("/"):
            raise _error("absolute_path", 0)
        components = _tokenize(text)
        if len(components) > MAX_DIRECTORIES + 1:
            raise _error("too_many_directories", 0)
        offset = 0
        for parts in components:
            literal = "".join(part for part in parts if isinstance(part, str))
            if not parts or (len(parts) == 1 and literal.strip() in {".", ".."}):
                raise _error("empty_or_relative_directory", offset)
            offset += sum(len(part) if isinstance(part, str) else 1 for part in parts) + 1
        if not any(isinstance(part, _Field) for part in components[-1]):
            # A fixed name would give every download the same file name.
            raise _error("name_without_field", len(text) - 1)
        return cls(text, tuple(tuple(parts) for parts in components))

    def render(self, values: TemplateValues) -> PurePosixPath:
        """The relative path (directories and file name without extension)."""
        names: list[str] = []
        *directories, name_parts = self._components
        for parts in directories:
            directory = _clean(_join(parts, values), MAX_NAME_BYTES)
            if directory:
                names.append(directory)
        stem = _clean(_join(name_parts, values), MAX_STEM_BYTES)
        names.append(stem or _clean(values.id, MAX_STEM_BYTES) or "download")
        path = PurePosixPath(*names)
        check_relative_path(str(path))
        return path


def _join(parts: tuple[_Part, ...], values: TemplateValues) -> str:
    return "".join(part if isinstance(part, str) else part.render(values) for part in parts)


def _clean(text: str, max_bytes: int) -> str:
    text = _WHITESPACE.sub(" ", text).strip(_EDGE_CHARACTERS)
    return safe_filename(text, fallback="", max_bytes=max_bytes, has_extension=False)
