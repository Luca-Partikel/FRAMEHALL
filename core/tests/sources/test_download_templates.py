"""File name templates, including hostile templates and titles (WP-S5)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import PurePosixPath

import pytest

from framehall.sources.downloads import DEFAULT_TEMPLATE, FilenameTemplate, TemplateValues
from framehall.sources.downloads.templates import MAX_STEM_BYTES
from framehall.sources.errors import FilenameTemplateError
from framehall.sources.models import ItemKind, RemoteItem

PUBLISHED = datetime(2026, 3, 7, 20, 15, tzinfo=UTC)
VALUES = TemplateValues(
    id="dQw4w9WgXcQ",
    title="Night Drive",
    provider="youtube",
    channel="Some Channel",
    series="Road Trips",
    published_at=PUBLISHED,
    index=7,
)


def render(template: str, values: TemplateValues = VALUES) -> str:
    return str(FilenameTemplate.parse(template).render(values))


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        (DEFAULT_TEMPLATE, "Night Drive [dQw4w9WgXcQ]"),
        ("{channel}/{title}", "Some Channel/Night Drive"),
        ("{series}/{date} {title}", "Road Trips/2026-03-07 Night Drive"),
        ("{date:%Y}/{date:%m-%d %H.%M} {title}", "2026/03-07 20.15 Night Drive"),
        ("{year}/{index:03} {title}", "2026/007 Night Drive"),
        ("{title:.5} {{{id}}}", "Night {dQw4w9WgXcQ}"),
        ("{provider}/{channel}/{series}/{title}", "youtube/Some Channel/Road Trips/Night Drive"),
    ],
)
def test_render(template: str, expected: str) -> None:
    assert render(template) == expected


def test_missing_values_leave_no_empty_directories_or_separators() -> None:
    sparse = TemplateValues(id="abc123", title="Clip")
    assert render("{channel}/{series} - {title}", sparse) == "Clip"
    assert render("{date} - {title} ({channel})", sparse) == "Clip ()"
    assert render("{channel}/{series}", sparse) == "abc123"


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("AC/DC live", "AC_DC live"),
        ("..\\..\\etc\\passwd", "etc_passwd"),
        ("../../../etc/passwd", "etc_passwd"),
        ("/etc/passwd", "etc_passwd"),
        (".hidden", "hidden"),
        ("CON", "_CON"),
        ("a:b*c?d", "a_b_c_d"),
        ("tab\tnew\nline", "tab new line"),
        ("bell\x07", "bell_"),
        ("evil‮gnp.exe", "evilgnp.exe"),
        ("..", "abc123"),
        ("   ", "abc123"),
    ],
)
def test_hostile_titles_stay_one_safe_name(title: str, expected: str) -> None:
    rendered = FilenameTemplate.parse("{title}").render(TemplateValues(id="abc123", title=title))
    assert rendered == PurePosixPath(expected)
    assert len(rendered.parts) == 1


def test_long_titles_fit_the_byte_limit() -> None:
    values = TemplateValues(id="x1", title="ä" * 400)
    stem = FilenameTemplate.parse("{title} [{id}]").render(values)
    assert len(str(stem).encode()) <= MAX_STEM_BYTES
    directories = FilenameTemplate.parse("{title}/{id}").render(values)
    assert all(len(part.encode()) <= 255 for part in directories.parts)


def test_from_item() -> None:
    item = RemoteItem(
        provider_id="mediathekview",
        external_id="mv-42",
        kind=ItemKind.VIDEO,
        title="Tagesschau",
        url="https://example.com/t.mp4",
        channel="ARD",
        series="Nachrichten",
        published_at=PUBLISHED,
    )
    values = TemplateValues.from_item(item, index=3)
    assert render("{channel}/{series}/{index:02} {title} [{id}]", values) == (
        "ARD/Nachrichten/03 Tagesschau [mv-42]"
    )
    with pytest.raises(ValueError, match="id"):
        TemplateValues(id="")


@pytest.mark.parametrize(
    ("template", "reason"),
    [
        ("", "invalid_length"),
        ("{title}" * 40, "invalid_length"),
        ("/{title}", "absolute_path"),
        ("{title.__class__}", "invalid_field"),
        ("{title[0]}", "invalid_field"),
        ("{title!r}", "invalid_field"),
        ("{}", "invalid_field"),
        ("{TITLE}", "invalid_field"),
        ("{password}", "unknown_field"),
        ("{title", "unclosed_field"),
        ("{ti{tle}", "unclosed_field"),
        ("title}", "unmatched_brace"),
        ("{title:>20}", "invalid_spec"),
        ("{title:.0}", "invalid_spec"),
        ("{title:.500}", "invalid_spec"),
        ("{date:%s}", "invalid_spec"),
        ("{date:%Y/%m}", "invalid_spec"),
        ("{date:%%}", "invalid_spec"),
        ("{index:10}", "invalid_spec"),
        ("{index:07}", "invalid_spec"),
        ("a/b/c/d/{title}", "too_many_directories"),
        ("../{title}", "empty_or_relative_directory"),
        ("./{title}", "empty_or_relative_directory"),
        ("a//{title}", "empty_or_relative_directory"),
        ("{title}/", "empty_or_relative_directory"),
        ("{title}/fixed name", "name_without_field"),
        ("a\\{title}", "invalid_character"),
        ("a\x00{title}", "invalid_character"),
        ("a\n{title}", "invalid_character"),
    ],
)
def test_invalid_templates_are_refused(template: str, reason: str) -> None:
    with pytest.raises(FilenameTemplateError) as caught:
        FilenameTemplate.parse(template)
    assert caught.value.reason == reason
    assert caught.value.code == "invalid_filename_template"
    assert template not in caught.value.message or not template


def test_three_directories_are_allowed() -> None:
    assert render("a/b/c/{title}") == "a/b/c/Night Drive"


def test_literal_dots_in_a_directory_are_made_harmless() -> None:
    assert render("..{channel}/{title}") == "Some Channel/Night Drive"
