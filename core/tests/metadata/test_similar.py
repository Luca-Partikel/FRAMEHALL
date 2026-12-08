from __future__ import annotations

import pytest

from framehall.metadata import (
    Details,
    MediaType,
    Person,
    ProfilePerson,
    Reason,
    TitleProfile,
    name_key,
    profile_from_details,
    role_of_job,
    score_similarity,
    suggest,
)

NOLAN = ProfilePerson("director", "Christopher Nolan", "525")
INCEPTION = TitleProfile(
    media_type=MediaType.MOVIE,
    title="Inception",
    year=2010,
    genres=frozenset({"action", "science_fiction", "thriller"}),
    people=(
        NOLAN,
        ProfilePerson("writer", "Christopher Nolan", "525"),
        ProfilePerson("cast", "Leonardo DiCaprio", "6193"),
        ProfilePerson("cast", "Joseph Gordon-Levitt", "24045"),
        ProfilePerson("cast", "Elliot Page", "27578"),
        ProfilePerson("cast", "Tom Hardy", "2524"),
        ProfilePerson("cast", "Ken Watanabe", "3899"),
    ),
    keywords=frozenset({"dream", "heist", "subconscious", "spinning top", "architect"}),
    tmdb_id="27205",
)


def movie(title: str, year: int | None, *people: ProfilePerson, **extra: object) -> TitleProfile:
    return TitleProfile(MediaType.MOVIE, title, year, people=people, **extra)  # type: ignore[arg-type]


def test_role_of_job_and_name_key() -> None:
    assert role_of_job("Screenplay") == "writer"
    assert role_of_job("Novel") == "writer"
    assert role_of_job("Actor") == "cast"
    assert role_of_job("Creator") == "creator"
    assert role_of_job("Producer") is None
    assert role_of_job(None) is None
    assert name_key("  Zoë  Saldaña ") == "zoe saldana"
    assert name_key("Joseph Gordon-Levitt") == "joseph gordon levitt"


def test_same_director_with_genres_and_year() -> None:
    interstellar = movie(
        "Interstellar",
        2014,
        ProfilePerson("director", "Christopher Nolan", "525"),
        ProfilePerson("cast", "Matthew McConaughey", "10297"),
        genres=frozenset({"adventure", "drama", "science_fiction"}),
        keywords=frozenset({"space", "time travel"}),
    )
    similarity = score_similarity(INCEPTION, interstellar)
    # director 5 + science fiction 1 + year within 5 years 0.5
    assert similarity.score == 6.5
    assert similarity.reasons == (
        Reason("person", 5.0, role="director", name="Christopher Nolan"),
        Reason("genre", 1.0, genre="science_fiction"),
        Reason("year", 0.5),
    )
    assert similarity.reasons[1].label("de") == "Science Fiction"
    assert similarity.reasons[0].label() == "Christopher Nolan"


def test_people_match_by_id_or_by_name() -> None:
    by_name_only = movie("Memento", 2000, ProfilePerson("director", "christopher  NOLAN"))
    other_id = movie("Namesake", 1990, ProfilePerson("director", "Someone Else", "525"))
    assert score_similarity(INCEPTION, by_name_only).score == 5.0
    assert score_similarity(INCEPTION, other_id).score == 5.0


def test_cast_counts_at_most_three() -> None:
    ensemble = movie(
        "Ensemble",
        None,
        *(person for person in INCEPTION.people if person.role == "cast"),
    )
    similarity = score_similarity(INCEPTION, ensemble)
    assert similarity.score == 6.0
    assert [reason.name for reason in similarity.reasons] == [
        "Elliot Page",
        "Joseph Gordon-Levitt",
        "Ken Watanabe",
    ]


def test_a_person_in_another_role_counts_with_the_lower_weight() -> None:
    nolan_acts = movie("Cameo", None, ProfilePerson("cast", "Christopher Nolan", "525"))
    similarity = score_similarity(INCEPTION, nolan_acts)
    assert similarity.score == 2.0
    show = TitleProfile(
        MediaType.SHOW, "Created", None, people=(ProfilePerson("creator", "Christopher Nolan"),)
    )
    assert score_similarity(INCEPTION, show).reasons[0] == Reason(
        "person", 5.0, role="director", name="Christopher Nolan"
    )


def test_keywords_count_at_most_four() -> None:
    same_keywords = movie("Keywords", None, keywords=INCEPTION.keywords)
    assert score_similarity(INCEPTION, same_keywords).score == 2.0


def test_the_same_title_under_another_name_comes_first() -> None:
    renamed = movie("Inception (German title)", 2010, tmdb_id="27205")
    similarity = score_similarity(INCEPTION, renamed)
    assert similarity.reasons == (Reason("same_title", 100.0),)
    show_with_same_id = TitleProfile(MediaType.SHOW, "Other", None, tmdb_id="27205")
    assert score_similarity(INCEPTION, show_with_same_id).score == 0


def test_suggest_orders_limits_and_explains() -> None:
    library = {
        "interstellar": movie(
            "Interstellar",
            2014,
            ProfilePerson("director", "Christopher Nolan"),
            genres=frozenset({"science_fiction"}),
        ),
        "tenet": movie(
            "Tenet",
            2020,
            ProfilePerson("director", "Christopher Nolan"),
            genres=frozenset({"action", "thriller", "science_fiction"}),
        ),
        "matrix": movie("The Matrix", 1999, genres=frozenset({"action", "science_fiction"})),
        "notting hill": movie("Notting Hill", 1999, genres=frozenset({"romance", "comedy"})),
        "thriller": movie("Some Thriller", 2011, genres=frozenset({"thriller"})),
    }
    found = suggest(INCEPTION, library.items())
    assert [suggestion.key for suggestion in found] == ["tenet", "interstellar", "matrix"]
    assert found[0].score == 8.0
    assert found[0].because == (
        Reason("person", 5.0, role="director", name="Christopher Nolan"),
        Reason("genre", 1.0, genre="action"),
    )
    assert [s.key for s in suggest(INCEPTION, library.items(), limit=1)] == ["tenet"]
    assert len(suggest(INCEPTION, library.items(), min_score=0.5)) == 4
    assert suggest(INCEPTION, []) == []


def test_ties_go_to_the_closer_year_then_the_title() -> None:
    genres = frozenset({"action", "thriller"})
    library = [
        ("b", movie("B", 1990, genres=genres)),
        ("a", movie("A", 1990, genres=genres)),
        ("near", movie("Near", 2009, genres=genres)),
        ("undated", movie("Undated", None, genres=genres)),
    ]
    assert [s.key for s in suggest(INCEPTION, library)] == ["near", "a", "b", "undated"]


def test_profiles_refuse_unknown_genre_keys() -> None:
    with pytest.raises(ValueError, match="unknown genre keys"):
        TitleProfile(MediaType.MOVIE, "X", genres=frozenset({"Krimi"}))


def test_profile_from_details() -> None:
    details = Details(
        provider="tmdb",
        provider_id="27205",
        media_type=MediaType.MOVIE,
        title="Inception",
        year=2010,
        genres=("Action", "Science Fiction"),
        keywords=("Dream", "Heist"),
        external_ids={"tmdb": "27205", "imdb": "tt1375666"},
        people=(
            *(
                Person(name=f"Actor {index}", job="Actor", provider_id=str(index))
                for index in range(12)
            ),
            Person(name="Christopher Nolan", job="Director", provider_id="525"),
            Person(name="Christopher Nolan", job="Screenplay", provider_id="525"),
            Person(name="Emma Thomas", job="Producer", provider_id="556"),
        ),
    )
    profile = profile_from_details(details)
    assert profile.genres == frozenset({"action", "science_fiction"})
    assert profile.keywords == frozenset({"dream", "heist"})
    assert profile.tmdb_id == "27205"
    roles = [(person.role, person.name) for person in profile.people]
    assert roles.count(("director", "Christopher Nolan")) == 1
    assert ("writer", "Christopher Nolan") in roles
    assert len([role for role, _ in roles if role == "cast"]) == 10
    assert all(name != "Emma Thomas" for _, name in roles)
    keyed = profile_from_details(details.model_copy(update={"genre_keys": ("drama",)}))
    assert keyed.genres == frozenset({"drama"})
