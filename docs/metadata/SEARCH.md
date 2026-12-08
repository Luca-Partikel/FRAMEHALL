# Search helpers and suggestions for titles that are not in the library

Search lets people look for titles, actors, directors, years and genres. When
someone looks for a film or series the server does not have, it suggests similar
titles from the library. Backend's search endpoint does the querying. This page
describes the pure helpers in `framehall.metadata` it uses, and the provider
lookup in `framehall.metadata.providers`.

## Years and genres in a query

- `year_range(q)` reads `1999`, `1990-1995`, `1990s`, `1990er`, `90s`, `90er`,
  `90er Jahre` and `années 90`. It returns the first and last year, or `None`.
- `genre_keys(q)` maps a genre name in English, German or French, or a common
  spelling, to stable keys: `Krimi`, `Crime` and `Policier` are all `crime`, and
  `Sci-Fi & Fantasy` is `science_fiction` plus `fantasy`. `genre_name(key,
  language)` gives the display name.
- Provider details carry `genre_keys`. TMDB maps them by genre id, so they are
  the same whatever the metadata language. TVmaze and `.nfo` genres are mapped
  by name. Unknown names keep their text, but have no key.

## Looking up a title the library lacks

`lookup_title(q, providers, language=...)` asks the first configured provider
(TMDB, or TVmaze for shows only):

1. It searches movies and shows for the query. When the query ends in a year
   (`Dune 1984`), it also searches the title with that year.
2. It keeps results whose title or original title is at least 85 % similar to
   the query. Exact titles come first, then a matching year, then the
   provider's popularity. So `Dune` is the 2021 film, `Dune 1984` the older
   one, and `Blade Runner 2049` the 2017 sequel rather than the 1982 film.
3. It returns the details of the best result, including genres, keywords,
   cast and crew. Queries shorter than 3 letters, or with no close result,
   return `None`.

Only the query text goes to the provider, from the server's address; nothing
about the account, the profile or the library is sent. Backend caches lookups
per account and normalised query and limits how often one account can trigger
them.

## Scoring library items

`profile_from_details(details)` makes the looked-up title's `TitleProfile` from
its top 10 actors, its directors, creators and writers, its genre keys, its
keywords and its year. Backend builds a profile for every movie and show the
profile may see, and `suggest(target, candidates)` ranks them:

| Shared | Points |
| --- | --- |
| Director or creator | 5 |
| Writer | 3 |
| Actor (at most 3 count) | 2 each |
| Genre | 1 each |
| Keyword (at most 4 count) | 0.5 each |
| Year within 5 years | 0.5 |
| The same TMDB title under another name | 100 |

People match by TMDB person id, or by name without accents, case or
punctuation. A person with a different role counts at the lower weight. For
example, the target's director appearing as an actor counts 2.

At most 12 items scoring 2 or more are returned, best first. Ties go to the
closer year, then the title. Each item carries its two strongest reasons, such
as "Same director: Christopher Nolan" or "Genre: Science Fiction". A genre
reason holds a key, and `Reason.label(language)` names it.

Scoring 10,000 profiles takes about 0.1 s. Building them takes longer (about
1.5 s for 10,000 items with 40 people each). Backend should therefore
pre-select candidates in SQL, keeping items that share a person, genre or
keyword, or cache the profiles.
