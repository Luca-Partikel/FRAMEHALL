from __future__ import annotations

import pytest

from framehall.metadata import SidecarSubtitle, parse_sidecar_subtitle

STEM = "Inception (2010)"


def sub(
    language: str | None,
    *,
    forced: bool = False,
    sdh: bool = False,
    default: bool = False,
    fmt: str = "subrip",
    label: str | None = None,
) -> SidecarSubtitle:
    return SidecarSubtitle(language, forced, sdh, default, fmt, label)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Inception (2010).srt", sub(None)),
        ("Inception (2010).de.srt", sub("deu")),
        ("Inception (2010).ger.srt", sub("deu")),
        ("Inception (2010).deu.srt", sub("deu")),
        ("Inception (2010).German.srt", sub("deu")),
        ("Inception (2010).Deutsch.forced.srt", sub("deu", forced=True)),
        ("Inception (2010).de.forced.srt", sub("deu", forced=True)),
        ("Inception (2010).en.sdh.srt", sub("eng", sdh=True)),
        ("Inception (2010).eng.cc.SRT", sub("eng", sdh=True)),
        ("Inception (2010).en.hi.srt", sub("eng", sdh=True)),
        ("Inception (2010).hi.srt", sub("hin")),
        ("Inception (2010).pt-BR.vtt", sub("por", fmt="webvtt")),
        ("Inception (2010).fr.default.ass", sub("fra", default=True, fmt="ass")),
        ("Inception (2010).ja.ssa", sub("jpn", fmt="ass")),
        ("Inception (2010).en.sup", sub("eng", fmt="hdmv_pgs_subtitle")),
        ("Inception (2010).en.idx", sub("eng", fmt="dvd_subtitle")),
        ("Inception (2010).2.en.srt", sub("eng")),
        ("Inception (2010).en.Commentary.srt", sub("eng", label="Commentary")),
        ("Inception (2010).en.de.srt", sub("eng", label="de")),
        ("Inception (2010).abc.srt", sub(None, label="abc")),
        ("Inception (2010).fil.srt", sub("fil")),
    ],
)
def test_sidecar_names(name: str, expected: SidecarSubtitle) -> None:
    assert parse_sidecar_subtitle(name, STEM) == expected


@pytest.mark.parametrize(
    "name",
    [
        "Inception (2010).mkv",
        "Inception (2010).en.sub",
        "Inception (2010).nfo",
        "Inception (2011).en.srt",
        "inception (2010).en.srt",
        "Inception (2010)-en.srt",
        "Inception (2010)" + ".x" * 200 + ".srt",
        "Other.srt",
    ],
)
def test_not_sidecars(name: str) -> None:
    assert parse_sidecar_subtitle(name, STEM) is None


def test_empty_stem_matches_nothing() -> None:
    assert parse_sidecar_subtitle(".srt", "") is None


def test_text_formats() -> None:
    text = parse_sidecar_subtitle("Inception (2010).en.srt", STEM)
    picture = parse_sidecar_subtitle("Inception (2010).en.sup", STEM)
    assert text is not None
    assert text.is_text
    assert picture is not None
    assert not picture.is_text
