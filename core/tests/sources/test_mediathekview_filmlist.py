"""MediathekView film list reader: format details, malformed input and limits."""

from __future__ import annotations

import json
import lzma
from collections.abc import Sequence
from datetime import UTC, datetime

import pytest

from framehall.sources.providers.mediathekview.filmlist import (
    FilmEntry,
    FilmlistDecoder,
    FilmlistError,
    FilmlistParser,
    entry_id,
    expand_url,
    parse_duration,
    parse_geo,
)
from tests.sources.mediathekview_data import SAMPLE, T0, filmlist_text, filmlist_xz, row


def read(
    data: bytes,
    *,
    step: int = 65536,
    max_bytes: int = 10**8,
    channels: Sequence[str] = (),
    max_entries: int = 3_000_000,
) -> tuple[list[FilmEntry], FilmlistParser]:
    decoder = FilmlistDecoder(max_bytes=max_bytes)
    parser = FilmlistParser(channels=channels, max_entries=max_entries)
    entries: list[FilmEntry] = []
    for start in range(0, len(data), step):
        entries += parser.feed(decoder.decode(data[start : start + step]))
    entries += parser.feed(decoder.finish())
    entries += parser.close()
    return entries, parser


@pytest.mark.parametrize("step", [1, 7, 64, 65536])
def test_reads_the_same_entries_in_any_chunk_size(step: int) -> None:
    entries, parser = read(filmlist_xz(SAMPLE), step=step)
    assert [entry.title for entry in entries] == [item[2] for item in SAMPLE]
    assert parser.skipped == 0
    assert parser.header is not None
    assert parser.header.created_at == datetime(2026, 12, 8, 1, 0, tzinfo=UTC)
    assert parser.header.list_id == "abc123"


def test_fields_are_decoded() -> None:
    entries, _ = read(filmlist_xz(SAMPLE))
    first, second = entries[0], entries[1]
    assert first.channel == "ARD"
    assert first.topic == "Tatort"
    assert first.published_at == datetime.fromtimestamp(T0, UTC)
    assert first.duration_seconds == 88 * 60 + 30
    assert first.size_bytes == 1700 * 1024 * 1024
    assert first.url_low == "https://media.example.org/tatort/folge1_640x360.mp4"
    assert first.url_hd == "https://media.example.org/tatort/folge1_1920x1080.mp4"
    assert first.url_subtitle == "https://media.example.org/tatort/folge1.xml"
    assert first.url_website == "https://www.ardmediathek.de/video/tatort/folge1"
    assert first.geo == frozenset({"DE", "AT", "CH"})
    assert first.description == "Erste Zeile\nZweite Zeile"
    # Empty channel and topic repeat the previous entry's values.
    assert (second.channel, second.topic) == ("ARD", "Tatort")
    assert second.url_low is None
    assert second.geo == frozenset()


def test_plain_json_lists_are_accepted() -> None:
    entries, _ = read(filmlist_text(SAMPLE).encode())
    assert len(entries) == len(SAMPLE)


def test_concatenated_xz_streams() -> None:
    text = filmlist_text(SAMPLE).encode()
    data = lzma.compress(text[:100]) + lzma.compress(text[100:])
    entries, _ = read(data, step=33)
    assert len(entries) == len(SAMPLE)


def test_channel_filter_keeps_inheritance() -> None:
    entries, _ = read(filmlist_xz(SAMPLE), channels=["ard", "3sat"])
    assert [entry.channel for entry in entries] == ["ARD", "ARD", "3Sat", "ARD"]


def test_unsafe_and_incomplete_entries_are_skipped() -> None:
    rows = [
        row("ARD", "A", "script", "javascript:alert(1)"),
        row("ARD", "A", "data", "data:video/mp4;base64,AAAA"),
        row("ARD", "A", "credentials", "https://user:pw@media.example.org/a.mp4"),
        row("ARD", "A", "", "https://media.example.org/no-title.mp4"),
        ["ARD", "A", "too short"],
        "not a list",
        row("ARD", "A", "ok", "https://media.example.org/ok.mp4", website="javascript:x"),
    ]
    entries, parser = read(filmlist_xz(rows))
    assert [entry.title for entry in entries] == ["ok"]
    assert entries[0].url_website is None
    assert parser.skipped == 6


def test_text_is_cleaned_and_limited() -> None:
    rows = [
        row(
            "ARD",
            "Thema\x00‮",
            "Titel\twith\x1bcontrols" + "x" * 1000,
            "https://media.example.org/a.mp4",
            description="Zeile\x07 eins\n\n\nZeile   zwei",
        )
    ]
    entries, _ = read(filmlist_xz(rows))
    entry = entries[0]
    assert entry.topic == "Thema"
    assert entry.title.startswith("Titel with controls")
    assert len(entry.title) == 500
    assert entry.description == "Zeile eins\nZeile zwei"


def test_unknown_keys_and_extra_columns_are_ignored() -> None:
    longer = [*row("ARD", "A", "long", "https://media.example.org/a.mp4"), "new column"]
    text = filmlist_text([longer], extra=',"Future":{"x":1}')
    entries, _ = read(text.encode())
    assert [entry.title for entry in entries] == ["long"]


@pytest.mark.parametrize(
    "data",
    [
        filmlist_text(SAMPLE)[:-40].encode(),  # cut inside an entry
        filmlist_text(SAMPLE)[:-1].encode(),  # closing brace missing
        filmlist_xz(SAMPLE)[:-30],  # compressed stream cut
        b'["not an object"]',
        b'{"Filmliste": [], "X" [1]}',
        b'{"X":["a"]} trailing',
        b"\xfd7zXZ\x00garbage-garbage",
        b"",
        # Security review M-1: errors from the JSON decoder itself.
        b'{"Filmliste": [], "X": ' + b"[" * 50_000 + b"]" * 50_000 + b"}",
        b'{"Filmliste": [], "X": [' + b"9" * 5_000 + b"]}",
        # Nesting beyond the film list's own limit, on every Python version.
        b'{"Filmliste": [], "X": [[[[["a"]]]]]}',
    ],
)
def test_malformed_lists_are_refused(data: bytes) -> None:
    with pytest.raises(FilmlistError):
        read(data, step=50)


def test_a_list_without_header_is_refused() -> None:
    with pytest.raises(FilmlistError, match="no header"):
        read(
            b'{"X":'
            + json.dumps(row("ARD", "A", "t", "https://m.example.org/a.mp4")).encode()
            + b"}"
        )


def test_limits() -> None:
    with pytest.raises(FilmlistError, match="size limit"):
        read(filmlist_xz(SAMPLE * 50), max_bytes=10_000)
    with pytest.raises(FilmlistError, match="too many entries"):
        read(filmlist_xz(SAMPLE), max_entries=3)
    huge = [row("ARD", "A", "big", "https://media.example.org/a.mp4", description="x" * 300_000)]
    with pytest.raises(FilmlistError, match="too large"):
        read(filmlist_xz(huge), step=4096)


def test_compression_bomb_is_stopped_early() -> None:
    bomb = lzma.compress(b"{" + b" " * 50_000_000)
    decoder = FilmlistDecoder(max_bytes=1_000_000)
    with pytest.raises(FilmlistError, match="size limit"):
        decoder.decode(bomb)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("33|klein.mp4", "https://media.example.org/tatort/klein.mp4"),
        ("0|https://other.example.org/x.mp4", "https://other.example.org/x.mp4"),
        ("https://media.example.org/full.mp4", "https://media.example.org/full.mp4"),
        ("999|x.mp4", None),
        ("x|y.mp4", None),
        ("0|javascript:alert(1)", None),
        ("8|@evil.example/x", None),  # would put credentials-like text into the host
    ],
)
def test_expand_url(value: str, expected: str | None) -> None:
    base = "https://media.example.org/tatort/folge1_1280x720.mp4"
    assert expand_url(base, value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [("01:28:30", 5310), ("00:00:59", 59), ("100:00:00", 360000), ("", None), ("1:2", None)],
)
def test_parse_duration(value: str, expected: int | None) -> None:
    assert parse_duration(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("", set()),
        ("WELT", set()),
        ("DE", {"DE"}),
        ("DE-AT-CH", {"DE", "AT", "CH"}),
        ("DE-AT-CH-EU", {"DE", "AT", "CH", "EU"}),
        ("de_fr", {"DE", "FR"}),
        ("dach", {"DE", "AT", "CH"}),
    ],
)
def test_parse_geo(value: str, expected: set[str]) -> None:
    assert parse_geo(value) == expected


def test_entry_ids_are_stable_and_ignore_case() -> None:
    first = entry_id("ARD", "Tatort", "Folge 1", "https://x.example/1")
    assert first == entry_id("ard", "TATORT", "folge 1", "https://x.example/1")
    assert first != entry_id("ARD", "Tatort", "Folge 1", "https://x.example/2")
    assert len(first) == 32
