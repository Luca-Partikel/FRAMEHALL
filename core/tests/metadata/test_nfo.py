from __future__ import annotations

import time
from collections.abc import Callable
from datetime import date

import pytest

from framehall.metadata import MAX_NFO_BYTES, NfoData, NfoPerson, read_nfo

MOVIE = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<movie>
  <title>Inception</title>
  <originaltitle>Inception</originaltitle>
  <sorttitle>Inception</sorttitle>
  <year>2010</year>
  <premiered>2010-07-15</premiered>
  <plot>A thief who steals corporate secrets
    through dream-sharing   technology.</plot>
  <outline>Short.</outline>
  <tagline>Your mind is the scene of the crime.</tagline>
  <runtime>148</runtime>
  <mpaa>US:PG-13 / DE:12</mpaa>
  <genre>Action</genre>
  <genre>Science Fiction / Thriller</genre>
  <genre>Action</genre>
  <studio>Warner Bros. Pictures</studio>
  <director>Christopher Nolan</director>
  <uniqueid type="imdb">tt1375666</uniqueid>
  <uniqueid type="tmdb" default="true">27205</uniqueid>
  <actor><name>Leonardo DiCaprio</name><role>Cobb</role><order>0</order></actor>
  <actor><name>Elliot Page</name><role>Ariadne</role><order>1</order></actor>
  <actor><role>Nobody</role></actor>
  <lockdata>true</lockdata>
</movie>
"""


def test_movie() -> None:
    assert read_nfo(MOVIE.encode()) == NfoData(
        kind="movie",
        title="Inception",
        original_title="Inception",
        sort_title="Inception",
        year=2010,
        release_date=date(2010, 7, 15),
        overview="A thief who steals corporate secrets\nthrough dream-sharing technology.",
        tagline="Your mind is the scene of the crime.",
        runtime_minutes=148,
        genres=("Action", "Science Fiction", "Thriller"),
        studios=("Warner Bros. Pictures",),
        certification="US:PG-13 / DE:12",
        age_rating=13,
        directors=("Christopher Nolan",),
        cast=(
            NfoPerson("Leonardo DiCaprio", "Cobb", 0),
            NfoPerson("Elliot Page", "Ariadne", 1),
        ),
        external_ids={"imdb": "tt1375666", "tmdb": "27205"},
        locked=True,
    )


def test_certification_of_the_wanted_country() -> None:
    parsed = read_nfo(MOVIE.encode(), country="de")
    assert parsed is not None
    assert parsed.age_rating == 12


def test_episode_with_several_roots_and_a_link() -> None:
    text = """<episodedetails>
  <title>Pilot</title><showtitle>Breaking Bad</showtitle>
  <season>1</season><episode>1</episode><aired>2008-01-20</aired>
  <uniqueid type="tvdb">349232</uniqueid>
</episodedetails>
<episodedetails>
  <title>Cat's in the Bag</title><season>1</season><episode>2</episode>
</episodedetails>
https://www.themoviedb.org/tv/1396
"""
    parsed = read_nfo(text.encode())
    assert parsed is not None
    assert parsed.kind == "episode"
    assert parsed.title == "Pilot"
    assert parsed.show_title == "Breaking Bad"
    assert parsed.season_number == 1
    assert parsed.episode_numbers == (1, 2)
    assert parsed.air_date == date(2008, 1, 20)
    assert parsed.year == 2008
    assert parsed.external_ids == {"tmdb": "1396", "tvdb": "349232"}


def test_show_with_legacy_ids() -> None:
    text = "<tvshow><title>Dark</title><id>334824</id><imdbid>tt5753856</imdbid></tvshow>"
    parsed = read_nfo(text.encode())
    assert parsed is not None
    assert parsed.kind == "show"
    assert parsed.external_ids == {"tvdb": "334824", "imdb": "tt5753856"}


def test_legacy_imdb_id_on_movies() -> None:
    parsed = read_nfo(b"<movie><id>tt0133093</id><tmdbid>603</tmdbid></movie>")
    assert parsed is not None
    assert parsed.external_ids == {"imdb": "tt0133093", "tmdb": "603"}


def test_invalid_ids_are_dropped() -> None:
    text = (
        '<movie><uniqueid type="tmdb">603/../../x</uniqueid>'
        '<uniqueid type="imdb">tt1</uniqueid></movie>'
    )
    parsed = read_nfo(text.encode())
    assert parsed is not None
    assert parsed.external_ids == {}


@pytest.mark.parametrize(
    ("text", "ids"),
    [
        ("https://www.themoviedb.org/movie/27205-inception\n", {"tmdb": "27205"}),
        ("http://www.imdb.com/title/tt1375666/", {"imdb": "tt1375666"}),
        ("https://thetvdb.com/?tab=series&id=81189", {"tvdb": "81189"}),
        ("https://thetvdb.com/dereferrer/series/81189", {"tvdb": "81189"}),
    ],
)
def test_link_only_files(text: str, ids: dict[str, str]) -> None:
    assert read_nfo(text.encode()) == NfoData(external_ids=ids)


def test_latin_1_declaration() -> None:
    text = '<?xml version="1.0" encoding="ISO-8859-1"?><movie><title>Amélie</title></movie>'
    parsed = read_nfo(text.encode("latin-1"))
    assert parsed is not None
    assert parsed.title == "Amélie"


def test_utf8_bom_and_utf16() -> None:
    body = "<movie><title>Ünïcode</title></movie>"
    for data in (b"\xef\xbb\xbf" + body.encode(), body.encode("utf-16")):
        parsed = read_nfo(data)
        assert parsed is not None
        assert parsed.title == "Ünïcode"


def test_unknown_encoding_falls_back_to_utf8() -> None:
    parsed = read_nfo(b'<?xml version="1.0" encoding="no-such"?><movie><title>A</title></movie>')
    assert parsed is not None
    assert parsed.title == "A"


@pytest.mark.parametrize(
    "encoding", ["zlib", "rot13", "base64", "hex", "uu", "bz2", "undefined", "idna", "utf-7"]
)
def test_declared_non_text_encodings_fall_back_to_utf8(encoding: str) -> None:
    data = f'<?xml version="1.0" encoding="{encoding}"?><movie><title>Ü</title></movie>'
    parsed = read_nfo(data.encode())
    assert parsed is not None
    assert parsed.title == "Ü"


@pytest.mark.parametrize("encoding", ["windows-1252", "cp850", "koi8-r", "shift_jis", "utf-16-le"])
def test_declared_text_encodings_are_used(encoding: str) -> None:
    title = "Шрек" if encoding == "koi8-r" else "千と千尋" if encoding == "shift_jis" else "Café"
    declaration = f'<?xml version="1.0" encoding="{encoding}"?>'
    body = f"<movie><title>{title}</title></movie>"
    if encoding == "utf-16-le":
        data = (declaration + body).encode("utf-16-le")
        # Without a byte order mark the declaration is not found in UTF-16
        # bytes: the file is unusable rather than misread.
        assert read_nfo(data) is None
        return
    parsed = read_nfo(declaration.encode() + body.encode(encoding))
    assert parsed is not None
    assert parsed.title == title


def _at_cap(make: Callable[[int], str]) -> bytes:
    count = 1
    while len(make(count * 2).encode()) <= MAX_NFO_BYTES:
        count *= 2
    low, high = count, count * 2
    while low + 1 < high:
        middle = (low + high) // 2
        if len(make(middle).encode()) <= MAX_NFO_BYTES:
            low = middle
        else:
            high = middle
    data = make(low).encode()
    assert MAX_NFO_BYTES - 64 <= len(data) <= MAX_NFO_BYTES
    return data


@pytest.mark.parametrize(
    "make",
    [
        pytest.param(lambda n: "thetvdb.com/" * n, id="tvdb-prefix-run"),
        pytest.param(lambda n: "themoviedb.org/" * n, id="tmdb-prefix-run"),
        pytest.param(lambda n: "imdb.com/title/" * n, id="imdb-prefix-run"),
        pytest.param(lambda n: f"<movie><genre>a{' ' * n}b</genre></movie>", id="space-run"),
        pytest.param(lambda n: f"<movie><genre>{' / ' * n}</genre></movie>", id="separator-run"),
        pytest.param(
            lambda n: "<movie>" + "".join(f"<genre>g{i}</genre>" for i in range(n)) + "</movie>",
            id="many-genres",
        ),
        pytest.param(
            lambda n: "<movie>" + '<uniqueid type="tmdb">1</uniqueid>' * n + "</movie>",
            id="many-ids",
        ),
        pytest.param(
            lambda n: "".join(
                f"<episodedetails><episode>{i}</episode></episodedetails>" for i in range(n)
            ),
            id="many-episodes",
        ),
        pytest.param(
            lambda n: "<movie><title>" + "\u00e9" * n + "</title></movie>", id="long-title"
        ),
    ],
)
def test_hostile_files_at_the_cap_are_fast(make: Callable[[int], str]) -> None:
    data = _at_cap(make)
    started = time.perf_counter()
    read_nfo(data)
    assert time.perf_counter() - started < 1.0


def test_lists_stop_at_the_limits() -> None:
    genres = "".join(f"<genre>Genre {index % 40}</genre>" for index in range(5000))
    parsed = read_nfo(f"<movie>{genres}<genre>Late</genre></movie>".encode())
    assert parsed is not None
    assert parsed.genres == tuple(f"Genre {index}" for index in range(30))
    spaced = read_nfo(b"<movie><genre>  Drama \n /   Comedy  /Crime</genre></movie>")
    assert spaced is not None
    assert spaced.genres == ("Drama", "Comedy /Crime")


def test_links_after_many_empty_prefixes_are_ignored() -> None:
    noise = "thetvdb.com/x " * 30
    assert read_nfo(f"{noise}https://thetvdb.com/?tab=series&id=81189".encode()) is None
    near = "thetvdb.com/x " * 5
    assert read_nfo(f"{near}https://thetvdb.com/?tab=series&id=81189".encode()) == NfoData(
        external_ids={"tvdb": "81189"}
    )


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"   \n",
        b"<movie><title>broken",
        b"just some text",
        b"<html><body>not an nfo</body></html>",
        b"x" * (MAX_NFO_BYTES + 1),
    ],
)
def test_unusable_files(data: bytes) -> None:
    assert read_nfo(data) is None


def test_entity_declarations_are_never_parsed() -> None:
    bomb = b"""<?xml version="1.0"?>
<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;">]>
<movie><title>&lol2;</title></movie>
https://www.imdb.com/title/tt1375666/"""
    assert read_nfo(bomb) == NfoData(external_ids={"imdb": "tt1375666"})
    assert (
        read_nfo(b'<!DOCTYPE x SYSTEM "file:///etc/passwd"><movie><title>x</title></movie>') is None
    )


def test_values_are_limited() -> None:
    text = f"<movie><title>{'a' * 2000}</title>"
    genres = "".join(f"<genre>Genre {index}</genre>" for index in range(100))
    actors = "".join(f"<actor><name>Actor {index}</name></actor>" for index in range(300))
    parsed = read_nfo(
        (text + genres + actors + "<year>99999</year><runtime>-5</runtime></movie>").encode()
    )
    assert parsed is not None
    assert parsed.title is not None
    assert len(parsed.title) == 500
    assert len(parsed.genres) == 30
    assert len(parsed.cast) == 100
    assert parsed.year is None
    assert parsed.runtime_minutes is None


def test_outline_when_no_plot_and_locked_false() -> None:
    parsed = read_nfo(b"<movie><outline> Short. </outline><lockdata>false</lockdata></movie>")
    assert parsed is not None
    assert parsed.overview == "Short."
    assert parsed.locked is False


def test_music_video_and_season_roots() -> None:
    video = read_nfo(b"<musicvideo><title>Clip</title></musicvideo>")
    season = read_nfo(b"<season><seasonnumber>2</seasonnumber><title>Season 2</title></season>")
    assert video is not None
    assert video.kind == "video"
    assert season is not None
    assert season.kind == "season"
    assert season.season_number == 2
