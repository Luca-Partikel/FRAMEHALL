"""Hand-written provider responses in the providers' documented shapes."""

from __future__ import annotations

from typing import Any

# Made-up credentials in the documented formats, assembled at run time so
# secret scanners do not see key-shaped literals. Not real keys.
TMDB_KEY = "ab" * 16
TMDB_TOKEN = ".".join(("eyJ" + "a" * 24, "eyJ" + "b" * 24, "c" * 24))

TMDB_SEARCH_MOVIE: dict[str, Any] = {
    "page": 1,
    "results": [
        {
            "id": 27205,
            "title": "Inception",
            "original_title": "Inception",
            "release_date": "2010-07-15",
            "overview": "Cobb ...",
            "popularity": 83.2,
            "poster_path": "/oYuLEt3zVCKq57qu2F8dT7NIa6f.jpg",
        },
        {"id": 64956, "title": "Inception: The Cobol Job", "release_date": "2010-12-07"},
        {"id": "bad", "title": "Broken"},
        {"id": 5, "title": None},
        "not an object",
    ],
}

TMDB_MOVIE: dict[str, Any] = {
    "id": 27205,
    "title": "Inception",
    "original_title": "Inception",
    "original_language": "en",
    "overview": "",
    "tagline": "",
    "release_date": "2010-07-15",
    "runtime": 148,
    "status": "Released",
    "imdb_id": "tt1375666",
    "vote_average": 8.369,
    "vote_count": 37000,
    "genres": [{"id": 28, "name": "Action"}, {"id": 878, "name": "Science Fiction"}],
    "keywords": {
        "keywords": [
            {"id": 1, "name": "dream"},
            {"id": 2, "name": "heist"},
            {"id": 3, "name": "x" * 101},
            {"id": 4, "name": "dream"},
            "junk",
        ]
    },
    "production_companies": [{"name": "Legendary Pictures"}, {"name": "Syncopy"}],
    "production_countries": [{"iso_3166_1": "US"}, {"iso_3166_1": "GB"}, {"iso_3166_1": "x"}],
    "belongs_to_collection": None,
    "release_dates": {
        "results": [
            {
                "iso_3166_1": "DE",
                "release_dates": [
                    {"certification": "", "type": 4},
                    {"certification": "12", "type": 3},
                ],
            },
            {"iso_3166_1": "US", "release_dates": [{"certification": "PG-13", "type": 3}]},
        ]
    },
    "external_ids": {"imdb_id": "tt1375666"},
    "credits": {
        "cast": [
            {
                "id": 6193,
                "name": "Leonardo DiCaprio",
                "character": "Dom Cobb",
                "order": 0,
                "profile_path": "/wo2hJpn04vbtmh0B9utCFdsQhxM.jpg",
            },
            {"id": 27578, "name": "Elliot Page", "character": "Ariadne", "order": 1},
        ],
        "crew": [
            {"id": 525, "name": "Christopher Nolan", "job": "Director"},
            {"id": 525, "name": "Christopher Nolan", "job": "Screenplay"},
            {"id": 9, "name": "Some Grip", "job": "Grip"},
        ],
    },
    "images": {
        "posters": [
            {
                "file_path": "/de.jpg",
                "iso_639_1": "de",
                "vote_average": 5.2,
                "width": 1000,
                "height": 1500,
            },
            {"file_path": "/en.jpg", "iso_639_1": "en", "vote_average": 5.6},
            {"file_path": "javascript:alert(1)", "iso_639_1": "en"},
            {"file_path": "/logo.svg"},
        ],
        "backdrops": [{"file_path": "/bd.jpg", "iso_639_1": None, "vote_average": 5.4}],
        "logos": [{"file_path": "/logo.png", "iso_639_1": "en"}],
    },
}

TMDB_MOVIE_EN: dict[str, Any] = {
    "id": 27205,
    "overview": "Cobb, a skilled thief who commits corporate espionage ...",
    "tagline": "Your mind is the scene of the crime.",
}

TMDB_SHOW: dict[str, Any] = {
    "id": 1396,
    "name": "Breaking Bad",
    "original_name": "Breaking Bad",
    "original_language": "en",
    "overview": "Ein Chemielehrer ...",
    "first_air_date": "2008-01-20",
    "last_air_date": "2013-09-29",
    "status": "Ended",
    "episode_run_time": [45, 47],
    "genres": [{"id": 18, "name": "Drama"}, {"name": "Krimi"}, {"id": 10765, "name": "x"}],
    "keywords": {"results": [{"name": "drug dealer"}, {"name": "meth"}]},
    "networks": [{"name": "AMC"}],
    "origin_country": ["US"],
    "created_by": [{"id": 66633, "name": "Vince Gilligan"}],
    "vote_average": 8.9,
    "vote_count": 15000,
    "content_ratings": {
        "results": [{"iso_3166_1": "DE", "rating": "16"}, {"iso_3166_1": "US", "rating": "TV-MA"}]
    },
    "external_ids": {"imdb_id": "tt0903747", "tvdb_id": 81189},
    "credits": {
        "cast": [{"id": 17419, "name": "Bryan Cranston", "character": "Walter White", "order": 0}]
    },
    "images": {"posters": [{"file_path": "/bb.jpg", "iso_639_1": "de"}]},
    "seasons": [
        {"season_number": 0, "name": "Specials", "episode_count": 9, "air_date": "2009-02-17"},
        {"season_number": 1, "name": "Staffel 1", "episode_count": 7, "poster_path": "/s1.jpg"},
        {"name": "no number"},
    ],
}

TMDB_SEASON: dict[str, Any] = {
    "name": "Staffel 1",
    "overview": "",
    "air_date": "2008-01-20",
    "poster_path": "/s1.jpg",
    "episodes": [
        {
            "id": 62085,
            "episode_number": 1,
            "season_number": 1,
            "name": "Der Einstieg",
            "overview": "Walter White ...",
            "air_date": "2008-01-20",
            "runtime": 58,
            "still_path": "/ydlY3iPfeOAvu8gVqrxPoMvzNCn.jpg",
            "vote_average": 8.3,
            "vote_count": 200,
        },
        {
            "id": 62086,
            "episode_number": 2,
            "name": "Die Katze ist im Sack",
            "air_date": "2008-01-27",
        },
        {"name": "no number"},
    ],
}

TMDB_FIND: dict[str, Any] = {
    "movie_results": [{"id": 603, "title": "The Matrix", "release_date": "1999-03-30"}],
    "tv_results": [],
}

TVMAZE_SHOW: dict[str, Any] = {
    "id": 169,
    "name": "Breaking Bad",
    "language": "English",
    "genres": ["Drama", "Crime", "Thriller", 5],
    "status": "Ended",
    "runtime": 60,
    "averageRuntime": 60,
    "premiered": "2008-01-20",
    "ended": "2013-09-29",
    "rating": {"average": 9.2},
    "weight": 98,
    "network": {"name": "AMC", "country": {"code": "US"}},
    "webChannel": None,
    "externals": {"tvrage": 18164, "thetvdb": 81189, "imdb": "tt0903747"},
    "image": {
        "medium": "https://static.tvmaze.com/uploads/images/medium_portrait/0/2400.jpg",
        "original": "https://static.tvmaze.com/uploads/images/original_untouched/0/2400.jpg",
    },
    "summary": (
        "<p><b>Breaking Bad</b> follows protagonist Walter White &amp; his partner.</p>"
        "<p>Second.</p>"
    ),
    "_embedded": {
        "cast": [
            {
                "person": {
                    "id": 14245,
                    "name": "Bryan Cranston",
                    "image": {
                        "medium": "https://static.tvmaze.com/uploads/images/medium_portrait/1/4.jpg"
                    },
                },
                "character": {"name": "Walter White"},
            },
            {"person": {"name": None}},
        ]
    },
}

TVMAZE_SEASONS: list[dict[str, Any]] = [
    {
        "id": 1,
        "number": 1,
        "name": "",
        "episodeOrder": 7,
        "premiereDate": "2008-01-20",
        "image": None,
    },
    {
        "id": 2,
        "number": 2,
        "episodeOrder": 13,
        "image": {"original": "https://evil.example.org/x.jpg"},
    },
]

TVMAZE_IMAGES: list[dict[str, Any]] = [
    {
        "type": "poster",
        "main": True,
        "resolutions": {
            "original": {
                "url": "https://static.tvmaze.com/uploads/images/original_untouched/0/2400.jpg",
                "width": 680,
                "height": 1000,
            }
        },
    },
    {
        "type": "background",
        "main": False,
        "resolutions": {
            "original": {
                "url": "https://static.tvmaze.com/uploads/images/original_untouched/1/3.jpg"
            }
        },
    },
    {"type": "banner", "resolutions": {"original": {"url": "https://static.tvmaze.com/b.jpg"}}},
]

TVMAZE_EPISODES: list[dict[str, Any]] = [
    {
        "id": 12192,
        "name": "Pilot",
        "season": 1,
        "number": 1,
        "airdate": "2008-01-20",
        "runtime": 60,
        "rating": {"average": 8.2},
        "image": {
            "original": "https://static.tvmaze.com/uploads/images/original_untouched/1/1.jpg"
        },
        "summary": "<p>Walter's life changes.</p>",
    },
    {"id": 12193, "name": "Cat's in the Bag...", "season": 1, "number": 2, "airdate": "2008-01-27"},
    {"id": 99, "name": "Special", "season": 1, "number": None, "airdate": "2008-02-01"},
    {"id": 12200, "name": "Seven Thirty-Seven", "season": 2, "number": 1, "airdate": ""},
]

TVMAZE_SEARCH: list[dict[str, Any]] = [
    {"score": 0.9, "show": TVMAZE_SHOW},
    {"score": 0.5, "show": {"id": 7, "name": "Breaking Bad: The Other", "premiered": "2020-01-01"}},
]
