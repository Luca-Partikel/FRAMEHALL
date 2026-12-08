# Metadata providers: terms, attribution and privacy

Status: 2026-12-08. Terms change; check the linked pages before a release.
This page is not legal advice. Code: `core/src/framehall/metadata/providers/`.

## Summary

| Provider | Used for | Key | Licence / terms | Attribution FRAMEHALL must show | Default |
| --- | --- | --- | --- | --- | --- |
| TMDB | Movies and shows: titles, plots, people, artwork, certifications, ratings, ids | Administrator's own API key or read access token | Free for non-commercial use with attribution; commercial use needs a TMDB licence | TMDB logo and "This product uses the TMDB API but is not endorsed or certified by TMDB." in About/Credits | On once a key is entered |
| TVmaze | Shows (fallback and without a TMDB key) | None | Data CC BY-SA 4.0; credit with a link | "Show data from TVmaze, licensed under CC BY-SA 4.0." with a link to tvmaze.com | On |
| IMDb (datasets) | Ratings only, for ids already in the library | None | Personal and non-commercial use only; no republishing or building a database; IMDb may withdraw permission | "Information courtesy of IMDb (https://www.imdb.com). Used with permission." next to IMDb ratings | **Off**; administrator opt-in |
| IMDb (links) | Link from an item to its IMDb page | None | Linking to public pages | none | On |

Not used: TheTVDB (v4 API needs a paid licence; open source discounts on
request), OMDb (CC BY-NC 4.0, unclear source of its IMDb ratings), web
scraping of any site (IMDb forbids it explicitly).

## TMDB

- Terms: <https://www.themoviedb.org/api-terms-of-use>, FAQ
  <https://developer.themoviedb.org/docs/faq>. "Our API is free to use for
  non-commercial purposes as long as you attribute TMDB as the source of the
  data and/or images"; a project is commercial "if the primary purpose is to
  create revenue for the benefit of the owner".
- FRAMEHALL ships **no** TMDB key. Each server administrator creates a free
  TMDB account and enters an API key or, preferably, the API read access
  token (sent as a `Bearer` header instead of a URL parameter). Keys are
  server secrets: stored like other provider secrets, never logged, never
  sent to clients.
- Attribution: Studio and the apps show the TMDB logo (unmodified, from
  TMDB's logo page) and the notice text in their About/Credits screen
  (`TmdbProvider.attribution`).
- Rate limit: TMDB allows about 40 requests per second per IP; FRAMEHALL
  sends at most 20 per second and retries 429 answers after `Retry-After`.
- Logos: many of TMDB's best-voted logos are black type for light pages,
  and the apps show the title as text instead of a logo that would vanish on
  their dark screens. So the metadata job keeps TMDB's order (the server's
  language, no text, then others, best vote first) but stores the first logo
  that reads on dark (`framehall.metadata.logos`, the apps' test: mean luma
  of the visible pixels at least 0.45). It judges up to four 92-pixel PNG
  previews from TMDB's image host, read by a small bounded PNG reader in
  plain Python. After the first logo, only logos in the server's language,
  without text, in English or in the first logo's language are considered.
- A paid FRAMEHALL offering (hosting, a sold appliance) would need a
  commercial TMDB licence first.

## TVmaze

- Terms: <https://www.tvmaze.com/api>. Data licensed CC BY-SA 4.0; credit
  TVmaze with a link. At least 20 calls per 10 seconds per IP; FRAMEHALL
  sends at most 18. Images may be cached indefinitely.
- Summaries are HTML on TVmaze; FRAMEHALL keeps plain text only.
- Share-alike: metadata FRAMEHALL derives from TVmaze and passes on (for
  example in an export) stays under CC BY-SA 4.0 with the credit.

## IMDb ratings import (opt-in)

- IMDb has no free API. Its daily files are "for personal and
  non-commercial use" (<https://developer.imdb.com/non-commercial-datasets/>,
  <https://help.imdb.com/article/imdb/general-information/can-i-use-imdb-data-in-my-software/G5JTRESSHJBBHTGX>):
  data may not be "altered/republished/resold/repurposed to create any kind
  of online/offline database of movie information", the source must be
  acknowledged, and IMDb "reserves the right to withdraw permission to use
  the data at any time".
- Owner decision (2026-12-08): offer the import as an **opt-in**. It stays
  off until an administrator confirms that the server is used for personal,
  non-commercial purposes (`ImdbConsent`: who, when). FRAMEHALL then
  downloads `title.ratings.tsv.gz` at most once a day, streams it, and keeps
  only the ratings of IMDb ids that are already in the library. It never
  stores the file or any other IMDb data. Clients show the IMDb credit line
  next to every IMDb rating.
- Never enable it for a commercial offering. If IMDb withdraws the
  permission, the import is removed.

## Privacy: what leaves the server

- Search requests send the title (and year) of library items to TMDB or
  TVmaze; detail requests send provider ids. Requests come from the server's
  IP address with the user agent `FRAMEHALL/<version>`. No user, profile or
  watch data is ever sent.
- When a search on the server finds (almost) nothing, the text the user typed
  is sent to TMDB (or TVmaze) to find the title it names, so the server can
  suggest similar titles it has (`docs/metadata/SEARCH.md`). Only that text is
  sent, and only when the app asks for suggestions (`suggest=true`, on
  submit, never per keystroke); lookups are cached per account and query for
  a day and limited per account and server, and `FRAMEHALL_SEARCH_LOOKUPS=false` turns
  them off. Core makes these requests itself.
- When an administrator searches for the right entry of a movie or show
  (`GET /api/v1/items/{id}/match-search`), the title and year they typed are
  sent to TMDB (and TVmaze for shows), each time they search; limited per
  account and server. Core makes these requests itself.
- The IMDb import downloads one public file; nothing about the library is
  sent to IMDb.
- Intro and credits detection (`framehall.markers`) compares audio
  fingerprints of your own files on your own server. Nothing is sent to
  AcoustID or any other service.

## Network safety

All provider traffic uses the Source Manager's `SafeHttpClient`: HTTPS on
port 443 to the provider's own hosts only (`api.themoviedb.org`,
`image.tmdb.org`, `api.tvmaze.com`, `static.tvmaze.com`,
`datasets.imdbws.com`), public addresses only, every redirect re-checked,
response size and JSON nesting limited. Ids from file names and `.nfo` files
are validated before they appear in a URL.
