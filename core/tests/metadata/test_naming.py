from __future__ import annotations

from datetime import date
from pathlib import PurePosixPath
from typing import Any

import pytest

from framehall.metadata import (
    LibraryKind,
    ParsedMedia,
    parse_media_path,
    title_fallbacks,
    title_without_labels,
)

EN_DASH = chr(0x2013)


def parse(path: str, kind: LibraryKind) -> ParsedMedia | None:
    return parse_media_path(PurePosixPath(path), kind)


def fields(parsed: ParsedMedia | None) -> dict[str, Any]:
    assert parsed is not None
    return {
        name: getattr(parsed, name)
        for name in parsed.__dataclass_fields__
        if getattr(parsed, name) not in (None, (), {})
    }


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("Inception (2010)/Inception (2010).mkv", {"title": "Inception", "year": 2010}),
        ("Inception (2010).mkv", {"title": "Inception", "year": 2010}),
        ("Inception [2010].mp4", {"title": "Inception", "year": 2010}),
        ("Inception.2010.1080p.BluRay.x264-GROUP.mkv", {"title": "Inception", "year": 2010}),
        ("Inception_2010_720p.mkv", {"title": "Inception", "year": 2010}),
        ("Inception 2010 German DL 1080p.mkv", {"title": "Inception", "year": 2010}),
        # A year inside the title: the last year before the release tags counts.
        ("Blade.Runner.2049.2017.2160p.UHD.mkv", {"title": "Blade Runner 2049", "year": 2017}),
        ("2001.A.Space.Odyssey.1968.1080p.mkv", {"title": "2001 A Space Odyssey", "year": 1968}),
        (
            "1917 (2019)/1917 (2019) - 2160p.mkv",
            {"title": "1917", "year": 2019, "edition": "2160p"},
        ),
        ("Blade.Runner.2049.1080p.mkv", {"title": "Blade Runner 2049"}),
        ("S.W.A.T.2003.720p.mkv", {"title": "S.W.A.T.", "year": 2003}),
        ("Mr. Nobody (2009).mkv", {"title": "Mr. Nobody", "year": 2009}),
        (
            "Mission Impossible - Fallout (2018).mkv",
            {"title": "Mission Impossible - Fallout", "year": 2018},
        ),
        # Editions and parts
        (
            "Der Untergang (2004)/Der Untergang (2004) - Extended.mkv",
            {"title": "Der Untergang", "year": 2004, "edition": "Extended"},
        ),
        (
            "Movie (2010) {edition-Director's Cut}.mkv",
            {"title": "Movie", "year": 2010, "edition": "Director's Cut"},
        ),
        (
            "Aliens.1986.Directors.Cut.1080p.BluRay.mkv",
            {"title": "Aliens", "year": 1986, "edition": "Directors Cut"},
        ),
        (
            "Kill Bill (2003)/Kill Bill (2003) - cd1.avi",
            {"title": "Kill Bill", "year": 2003, "part": 1},
        ),
        ("Kill Bill (2003) part2.avi", {"title": "Kill Bill", "year": 2003, "part": 2}),
        # Folder names win when they agree with the file or the file says less.
        ("Amélie (2001)/Amelie.2001.1080p.BluRay.mkv", {"title": "Amélie", "year": 2001}),
        ("Inception (2010)/movie.mkv", {"title": "Inception", "year": 2010}),
        ("Inception (2010)/inception.1080p.mkv", {"title": "Inception", "year": 2010}),
        ("Collection/Alien (1979)/Alien (1979).mkv", {"title": "Alien", "year": 1979}),
        # The file wins when it names another year than the folder.
        ("Remakes/Dune (2021).mkv", {"title": "Dune", "year": 2021}),
        ("Dune (1984)/Dune (2021).mkv", {"title": "Dune", "year": 2021}),
        # Provider id hints
        (
            "The Matrix (1999) [imdbid-tt0133093]/The Matrix (1999).mkv",
            {"title": "The Matrix", "year": 1999, "external_ids": {"imdb": "tt0133093"}},
        ),
        (
            "Inception (2010) {tmdb-27205}/movie.mkv",
            {"title": "Inception", "year": 2010, "external_ids": {"tmdb": "27205"}},
        ),
        (
            "Alien (1979) [tmdbid-348] [imdbid-tt0078748].mkv",
            {"title": "Alien", "year": 1979, "external_ids": {"tmdb": "348", "imdb": "tt0078748"}},
        ),
        ("Bad Ids (2001) [imdbid-12] {tmdb-0x1}.mkv", {"title": "Bad Ids", "year": 2001}),
        ("Upper Case (2001).MKV", {"title": "Upper Case", "year": 2001}),
    ],
)
def test_movies(path: str, expected: dict[str, Any]) -> None:
    assert fields(parse(path, "movies")) == {"kind": "movie", **expected}


@pytest.mark.parametrize(
    "path",
    [
        "Inception (2010)/Inception (2010).nfo",
        "Inception (2010)/poster.jpg",
        "Inception (2010)/Inception (2010).de.srt",
        "Inception (2010)/Trailers/Inception.mkv",
        "Inception (2010)/Featurettes/Making of.mkv",
        "Inception (2010)/Behind The Scenes/x.mkv",
        "Inception (2010)/Inception (2010)-trailer.mkv",
        "Inception (2010)/Dream-featurette.mkv",
        "Inception (2010)/inception.sample.mkv",
        "Inception (2010)/sample-inception.mkv",
        "Inception (2010)/Sample/inception.mkv",
        "Inception (2010)/trailer.mp4",
        "Inception (2010)/theme.mp3",
        "Inception (2010)/VIDEO_TS/VTS_01_1.VOB",
        "Inception (2010)/BDMV/STREAM/00000.m2ts",
        "@eaDir/Inception.mkv/SYNOFILE_THUMB_XL.mkv",
        "#recycle/Inception (2010).mkv",
        ".Trash-1000/Inception (2010).mkv",
        "._Inception (2010).mkv",
        ".hidden.mkv",
        "noextension",
    ],
)
def test_not_movie_items(path: str) -> None:
    assert parse(path, "movies") is None


def test_top_level_folders_named_like_extras_are_items() -> None:
    parsed = parse("Shorts (2009)/Shorts (2009).mkv", "movies")
    assert parsed is not None
    assert parsed.title == "Shorts"


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (
            "Breaking Bad (2008)/Season 01/Breaking Bad - S01E02 - Cat's in the Bag.mkv",
            {
                "title": "Cat's in the Bag",
                "show_title": "Breaking Bad",
                "show_year": 2008,
                "season_number": 1,
                "episode_numbers": (2,),
            },
        ),
        (
            "Breaking Bad/Season 1/1x02 - Title.mkv",
            {
                "title": "Title",
                "show_title": "Breaking Bad",
                "season_number": 1,
                "episode_numbers": (2,),
            },
        ),
        (
            "Show/Show.S03E10.Episode.Name.720p.HDTV.x264-GRP.mkv",
            {
                "title": "Episode Name",
                "show_title": "Show",
                "season_number": 3,
                "episode_numbers": (10,),
            },
        ),
        (
            "Show/Show S03E10 Episode Name 1080p WEB-DL.mkv",
            {
                "title": "Episode Name",
                "show_title": "Show",
                "season_number": 3,
                "episode_numbers": (10,),
            },
        ),
        # Multi-episode files: lists and ranges
        (
            "Show/Show.S01E01E02.720p.mkv",
            {"show_title": "Show", "season_number": 1, "episode_numbers": (1, 2)},
        ),
        (
            "Show/Season 01/Show - S01E01-E03 - Triple.mkv",
            {
                "title": "Triple",
                "show_title": "Show",
                "season_number": 1,
                "episode_numbers": (1, 2, 3),
            },
        ),
        (
            "Show/Season 01/Show - S01E01-02.mkv",
            {"show_title": "Show", "season_number": 1, "episode_numbers": (1, 2)},
        ),
        (
            "Show/Season 01/Show - S01E05-S01E06.mkv",
            {"show_title": "Show", "season_number": 1, "episode_numbers": (5, 6)},
        ),
        (
            "Show/Season 2/2x03x04 - Two.mkv",
            {"title": "Two", "show_title": "Show", "season_number": 2, "episode_numbers": (3, 4)},
        ),
        # Season folders in several languages, specials
        (
            "Show/Specials/Show - S00E01.mkv",
            {"show_title": "Show", "season_number": 0, "episode_numbers": (1,)},
        ),
        (
            "Show/Staffel 2/Folge 5 - Titel.mkv",
            {"title": "Titel", "show_title": "Show", "season_number": 2, "episode_numbers": (5,)},
        ),
        (
            "Show/Season 2/05 - Titel.mkv",
            {"title": "Titel", "show_title": "Show", "season_number": 2, "episode_numbers": (5,)},
        ),
        (
            "Show/S03/E07.mkv",
            {"show_title": "Show", "season_number": 3, "episode_numbers": (7,)},
        ),
        # The file name wins over the folder.
        (
            "Show/Season 1/Show - S02E01.mkv",
            {"show_title": "Show", "season_number": 2, "episode_numbers": (1,)},
        ),
        # Daily shows
        (
            "Die Sendung mit der Maus/Die Sendung mit der Maus - 2024-03-15 - Thema.mkv",
            {
                "title": "Thema",
                "show_title": "Die Sendung mit der Maus",
                "air_date": date(2024, 3, 15),
            },
        ),
        (
            "Tagesschau/Tagesschau 15.03.2024.mp4",
            {"show_title": "Tagesschau", "air_date": date(2024, 3, 15)},
        ),
        (
            "Late Show/Late.Show.2024.02.30.mkv",
            {"title": "Late Show 2024 02 30", "show_title": "Late Show"},
        ),
        # Absolute numbering
        (
            "Anime Show/Anime Show - 012 [1080p].mkv",
            {"show_title": "Anime Show", "episode_numbers": (12,)},
        ),
        # Season pack folders and files at the library root
        (
            "Breaking.Bad.S01.1080p.BluRay/Breaking.Bad.S01E03.1080p.BluRay.mkv",
            {"show_title": "Breaking Bad", "season_number": 1, "episode_numbers": (3,)},
        ),
        (
            "Show.S02E05.mkv",
            {"show_title": "Show", "season_number": 2, "episode_numbers": (5,)},
        ),
        (
            "Doctor Who (2005)/Season 1/Doctor.Who.2005.S01E01.Rose.720p.mkv",
            {
                "title": "Rose",
                "show_title": "Doctor Who",
                "show_year": 2005,
                "season_number": 1,
                "episode_numbers": (1,),
            },
        ),
        (
            "The Office (US) [tvdbid-73244]/Season 1/The Office (US) - S01E01.mkv",
            {
                "show_title": "The Office (US)",
                "season_number": 1,
                "episode_numbers": (1,),
                "external_ids": {"tvdb": "73244"},
            },
        ),
        # No episode number: still an episode, the scan decides.
        (
            "Show/Season 1/random name.mkv",
            {"title": "random name", "show_title": "Show", "season_number": 1},
        ),
    ],
)
def test_episodes(path: str, expected: dict[str, Any]) -> None:
    assert fields(parse(path, "shows")) == {"kind": "episode", **expected}


def test_resolutions_are_not_episode_numbers() -> None:
    parsed = parse("Show/Show 1920x1080.mkv", "shows")
    assert parsed is not None
    assert parsed.episode_numbers == ()


def test_episode_ranges_are_capped() -> None:
    parsed = parse("Show/Show - S01E01-E99.mkv", "shows")
    assert parsed is not None
    assert parsed.episode_numbers == (1, 99)
    parsed = parse(
        "Show/Show - S01E01E02E03E04E05E06E07E08E09E10E11E12E13E14E15E16E17E18E19E20E21E22.mkv",
        "shows",
    )
    assert parsed is not None
    assert len(parsed.episode_numbers) == 20


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (
            "Artist/Album (2010)/01 - Title.flac",
            {
                "title": "Title",
                "artist": "Artist",
                "album": "Album",
                "album_year": 2010,
                "track_number": 1,
            },
        ),
        (
            "Artist/2010 - Album/02. Title.mp3",
            {
                "title": "Title",
                "artist": "Artist",
                "album": "Album",
                "album_year": 2010,
                "track_number": 2,
            },
        ),
        (
            "Artist/Album/CD2/03 Title.flac",
            {
                "title": "Title",
                "artist": "Artist",
                "album": "Album",
                "disc_number": 2,
                "track_number": 3,
            },
        ),
        (
            "Artist/Album/1-03 Title.flac",
            {
                "title": "Title",
                "artist": "Artist",
                "album": "Album",
                "disc_number": 1,
                "track_number": 3,
            },
        ),
        ("Artist/Artist - Title.mp3", {"title": "Title", "artist": "Artist"}),
        (
            "Artist/Album/01 Artist - Title.mp3",
            {"title": "Title", "artist": "Artist", "album": "Album", "track_number": 1},
        ),
        (
            "Artist/Album/01 - Other - Title.mp3",
            {"title": "Other - Title", "artist": "Artist", "album": "Album", "track_number": 1},
        ),
        ("Loose - Song.ogg", {"title": "Song", "artist": "Loose"}),
        (
            "Genre/Artist/Album/07 Song.m4a",
            {"title": "Song", "artist": "Artist", "album": "Album", "track_number": 7},
        ),
    ],
)
def test_tracks(path: str, expected: dict[str, Any]) -> None:
    assert fields(parse(path, "music")) == {"kind": "track", **expected}


@pytest.mark.parametrize(
    "path", ["Artist/Album/cover.jpg", "Artist/Album/movie.mkv", "@eaDir/a.mp3"]
)
def test_not_tracks(path: str) -> None:
    assert parse(path, "music") is None


def test_theme_songs_are_tracks_in_music_libraries() -> None:
    assert parse("Artist/Album/theme.mp3", "music") is not None


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (
            "2023-07-14 Urlaub Gardasee.mp4",
            {"title": "2023-07-14 Urlaub Gardasee", "year": 2023, "air_date": date(2023, 7, 14)},
        ),
        ("Familie/Geburtstag_Oma.mov", {"title": "Geburtstag Oma"}),
    ],
)
def test_personal_videos(path: str, expected: dict[str, Any]) -> None:
    assert fields(parse(path, "videos")) == {"kind": "video", **expected}


@pytest.mark.parametrize("path", ["/srv/media/a.mkv", "a/../b.mkv", "a\x00.mkv"])
def test_unchecked_paths_are_refused(path: str) -> None:
    with pytest.raises(ValueError, match="media path"):
        parse(path, "movies")


def test_overlong_paths_are_refused() -> None:
    with pytest.raises(ValueError, match="too long"):
        parse("a/" * 2100 + "b.mkv", "movies")


def test_years_far_in_the_future_are_not_years() -> None:
    parsed = parse("Space Odyssey 2999.mkv", "movies")
    assert parsed is not None
    assert parsed.year is None
    assert parsed.title == "Space Odyssey 2999"


def test_parsed_media_is_hashable() -> None:
    parsed = parse("Alien (1979) [tmdbid-348].mkv", "movies")
    assert parsed is not None
    assert hash(parsed) == hash(parse("Alien (1979) [tmdbid-348].mkv", "movies"))


@pytest.mark.parametrize(
    ("path", "kind", "expected"),
    [
        (
            "James Bond 007 - Skyfall (Englisch).mp4",
            "movies",
            {"title": "James Bond 007 - Skyfall"},
        ),
        (
            "Filme/James Bond 007 - Skyfall (Originalversion).mp4",
            "movies",
            {"title": "James Bond 007 - Skyfall"},
        ),
        ("Das Boot (OmU) (1981).mkv", "movies", {"title": "Das Boot", "year": 1981}),
        ("Das Boot (1981) (Audiodeskription).mkv", "movies", {"title": "Das Boot", "year": 1981}),
        ("Skyfall [OmU].mkv", "movies", {"title": "Skyfall"}),
        ("Skyfall (OV).mkv", "movies", {"title": "Skyfall"}),
        ("Skyfall (mit Untertiteln).mkv", "movies", {"title": "Skyfall"}),
        ("Skyfall (Englisch mit deutschen Untertiteln).mkv", "movies", {"title": "Skyfall"}),
        ("Skyfall (Klare Sprache) (Audiodeskription).mkv", "movies", {"title": "Skyfall"}),
        ("Skyfall - Hörfassung.mkv", "movies", {"title": "Skyfall"}),
        (f"Skyfall {EN_DASH} Englisch.mkv", "movies", {"title": "Skyfall"}),
        (
            "Tatort - Borowski und der Wiedergänger - Hörfassung.mp4",
            "movies",
            {"title": "Tatort - Borowski und der Wiedergänger"},
        ),
        # Labels that are part of a title, or not labels at all, stay.
        ("Skyfall (Directors Cut).mkv", "movies", {"title": "Skyfall (Directors Cut)"}),
        ("Original (2009).mkv", "movies", {"title": "Original", "year": 2009}),
        ("(OV).mkv", "movies", {"title": "(OV)"}),
        (
            "Englisch für Anfänger (2008).mkv",
            "movies",
            {"title": "Englisch für Anfänger", "year": 2008},
        ),
        ("Skyfall - Extended.mkv", "movies", {"title": "Skyfall - Extended"}),
        (
            "Der Bergdoktor/Staffel 1/"
            "Der Bergdoktor - S01E02 - Zwischen den Welten (Audiodeskription).mp4",
            "shows",
            {
                "kind": "episode",
                "title": "Zwischen den Welten",
                "show_title": "Der Bergdoktor",
                "season_number": 1,
                "episode_numbers": (2,),
            },
        ),
        (
            "2024-01-01 Urlaub (Englisch).mp4",
            "videos",
            {"kind": "video", "title": "2024-01-01 Urlaub"},
        ),
    ],
)
def test_broadcaster_download_names(path: str, kind: LibraryKind, expected: dict[str, Any]) -> None:
    parsed = parse(path, kind)
    assert parsed is not None
    for key, value in expected.items():
        assert getattr(parsed, key) == value, key


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("James Bond 007 - Skyfall", ("Skyfall",)),
        ("Mission Impossible - Fallout", ("Fallout",)),
        ("Tatort - Borowski und der Wiedergänger", ("Borowski und der Wiedergänger",)),
        ("Reihe - Untertitel - Der Film", ("Untertitel - Der Film", "Der Film")),
        (f"Reihe {EN_DASH} Der Film", ("Der Film",)),
        ("James Bond 007 - Skyfall (Englisch)", ("James Bond 007 - Skyfall", "Skyfall")),
        ("Skyfall (OV)", ("Skyfall",)),
        ("Skyfall", ()),
        ("Englisch für Anfänger", ()),
        ("Spider-Man", ()),
        ("Skyfall - Extended", ()),
        ("Film - 2", ()),
        ("Film - X", ()),
        (" - Skyfall", ()),
        ("", ()),
    ],
)
def test_title_fallbacks(title: str, expected: tuple[str, ...]) -> None:
    assert title_fallbacks(title) == expected


def test_music_keeps_version_labels() -> None:
    parsed = parse(
        "Artist/Album (Original Version) (2001)/01 - Song (Original Version).flac", "music"
    )
    assert parsed is not None
    assert (parsed.album, parsed.title) == ("Album (Original Version)", "Song (Original Version)")


def test_label_stripping_is_bounded() -> None:
    import time

    names = [
        "x" + " (Englisch)" * 300 + ".mkv",
        "x" + " - Englisch" * 300 + ".mkv",
        "a - " * 900 + "b.mkv",
        "(" * 2000 + "OV)" + ".mkv",
    ]
    for name in names:
        started = time.perf_counter()
        parsed = parse(name, "movies")
        assert time.perf_counter() - started < 0.1
        assert parsed is not None
    for title in ("a - " * 900 + "b (OV)", "x" + " - Englisch" * 300, "(" * 2000 + "OV)"):
        started = time.perf_counter()
        title_fallbacks(title)
        assert time.perf_counter() - started < 0.1
    assert (
        title_without_labels("Film (" + "Englisch " * 30 + ")") == "Film (" + "Englisch " * 30 + ")"
    )
    assert title_without_labels("Film (Englisch)") == "Film"
    long_labels = parse("x" + " (Englisch)" * 300 + ".mkv", "movies")
    assert long_labels is not None
    assert long_labels.title is not None
    assert long_labels.title.startswith("x (Englisch)")
