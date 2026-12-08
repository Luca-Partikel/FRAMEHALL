# MediathekView provider

Status: **implemented and tested, 2026-12-08.** Code:
`core/src/framehall/sources/providers/mediathekview/`; tests:
`core/tests/sources/test_mediathekview_*.py`. Interface:
[PROVIDER_INTERFACE.md](PROVIDER_INTERFACE.md); legal background:
[PROVIDERS.md](PROVIDERS.md) sections 4 to 7 and 10.

The provider makes the programmes of the public broadcasters (ARD with its
regional broadcasters, ZDF, ARTE, 3sat, KiKA, PHOENIX, ORF, SRF, DW and
others) searchable and subscribable in FRAMEHALL. It uses the data of the
MediathekView project: the film list its crawler (MServer) publishes, or the
MediathekViewWeb search service. It never scrapes the Mediatheken itself.

## 1. Data sources

| Backend | Setting | What happens |
| --- | --- | --- |
| Film list (default) | `backend: filmlist`, `filmlist_url` | The server downloads the film list (default `https://liste.mediathekview.de/Filmliste-akt.xz`, or the list URL of an own MServer), imports it into a local index and answers searches itself. Search terms never leave the server. |
| MediathekViewWeb | `backend: mediathekviewweb`, `mediathekviewweb_url` | Searches go to the MediathekViewWeb API (`GET /api/query`, default `https://mediathekviewweb.de`, or an own instance). Nothing is downloaded up front; found items are kept in a small cache so they can be opened again. |

An own MServer or MediathekViewWeb in the local network needs
`allow_local_network` and the network listed in the server's network rules
(PROVIDER_INTERFACE.md section 4); other ports go in `extra_ports`.

**Film list format** (from the MServer source `WriteFilmlistJson` and
`DatenFilm`): one JSON object with repeated keys, `"Filmliste"` twice (list
metadata with the creation time in UTC, then the column names) and `"X"` once
per entry. Entry columns: Sender, Thema, Titel, Datum, Zeit, Dauer,
Größe [MB], Beschreibung, Url, Website, Url Untertitel, Url RTMP, Url Klein,
Url RTMP Klein, Url HD, Url RTMP HD, DatumL (Unix time), Url History, Geo,
neu. An empty Sender or Thema repeats the previous value; Url Klein and
Url HD are `<n>|<suffix>`, the first `n` characters of Url followed by the
suffix. Geo is `DE`, `AT`, `CH`, `EU` or combinations such as `DE-AT-CH`;
empty means no restriction. The list is xz-compressed and regenerated about
hourly.

## 2. Import and index

- The import streams the list: download, xz decompression, JSON parsing and
  indexing work chunk by chunk in worker threads, so memory use stays small.
- Limits: compressed size `max_filmlist_size_mib` (default 512), decompressed
  size 16 times that, `max_filmlist_entries` (default 3 million), 256 KiB per
  entry. A list that breaks a limit or is truncated is refused and the
  previous index stays in place.
- Entries with a URL that is not a plain `http`/`https` link (for example
  `javascript:` or credentials) are skipped; text is reduced to printable
  characters and length-limited.
- The index is an SQLite file in the provider's state directory
  (`<state_directory>/mediathekview/filmlist.sqlite3`, standard library
  only). A refresh builds a new file and swaps it in atomically. Text search
  uses FTS5 on title and topic (word prefixes, accents ignored). It is a
  cache of public data, so it is not kept in PostgreSQL.
- `channels` limits the import to some channels. `refresh()` imports when
  the last import is older than `refresh_interval_hours` (default 6); the
  monitoring job (WP-S6) calls it.
- Size: a synthetic list of 300,000 entries imported in about 20 s into a
  214 MB index on the development container; searches took 15 to 160 ms.
  The real list has several hundred thousand entries, so plan for up to
  about 1 GB of disk in the state directory.

## 3. Search, items and subscriptions

- Capability `search` (new, see PROVIDER_INTERFACE.md): `search(query,
  cursor=)` returns a page of items, newest first by default; `get_item(id)`
  returns one item again. A `SearchQuery` has free text (title and topic),
  exact channel and series (topic), duration limits and whether announced
  future items are included. A subscription is a saved query (WP-S6).
- Item ids are stable across list updates: a hash of channel, topic, title
  and the programme page URL.
- Items carry channel, series, duration, size, broadcast time and the
  programme page as their link. `list_formats` names the qualities
  (`low`, `normal`, `hd`), `list_subtitles` the subtitle file (TTML or WebVTT).
- Geo restrictions: with `server_country` set, an item restricted to other
  regions is reported as geo-blocked. MediathekViewWeb results carry no geo
  information.

## 4. Downloads (private copies)

Owner decision of 2026-12-08: programmes of **ARD (including the regional
broadcasters), ZDF, ARTE and 3sat** may be downloaded through this provider
as private copies, **only after the installation's administrator confirms**
that the copies are for private use. Geo-blocking and DRM are never
bypassed.

- The confirmation is part of the provider settings:
  `private_copy_confirmed_by` and `private_copy_confirmed_at` (both
  required, time with time zone) and `server_country`, which is mandatory
  once confirmed. Until then the download decision is
  `private_copy_not_confirmed`.
- Other channels of the list (KiKA, PHOENIX, funk, DW, ORF, SRF, ...) stay
  link only (`not_permitted_by_operator`) until the owner extends the
  decision (PROVIDERS.md Q6).
- The decision order of PROVIDER_INTERFACE.md section 3 applies: DRM,
  geo-blocking, unavailability and availability windows come first, so the
  confirmation never unlocks them. `download()` checks the decision itself
  as well, so a caller cannot skip it.
- Transfers use the shared transfer code (resume with validator, size
  limit, no overwrite, safe file names; PROVIDER_INTERFACE.md section 7).
  The default file name is `<topic> - <title>.<ext>`; the quality falls back
  from HD to normal to low.
- Items offered only as streaming playlists (HLS, `.m3u8`) cannot be
  downloaded yet (`not_media`).

## 5. Attribution and the MediathekView project

MediathekView is a volunteer project. Its team wrote in its forum on
2025-04-03 that using the film list in another project is fine, that they
would appreciate a link or note on where the data comes from (as with
OpenStreetMap), that donations towards traffic costs are welcome, and that
questions go to info@mediathekview.de. [M1] Therefore:

- The provider declares the attribution "Film list: MediathekView
  (https://mediathekview.de)"; clients show it wherever its data appears
  (`ProviderStatus.attribution`).
- The default refresh interval is 6 hours, not hourly, to keep traffic on
  the project's servers low.
- MServer (GPL-3.0) is not bundled; an own instance is supported only
  through its list URL.

## 6. Limitations

- Only full lists are imported; MediathekView's diff lists are not used yet.
- No HLS downloads yet; this needs the media engine or yt-dlp (WP-S3).
- The refresh job, subscriptions and the download queue come with WP-S5 and
  WP-S6; the settings and the confirmation form with the API and Studio
  (WP-S9).
- The registry does not pass a state directory or protected paths yet; Core
  wires them from its settings (`<data_dir>/sources`) when the Source
  Manager starts in the application (WP-S9).

## 7. Sources

- [M1] MediathekView forum, "FilmListen-Archiv - Lizenz, Nutzung?", answer
  of the administrator on 2025-04-03: <https://forum.mediathekview.de/topic/6199/filmlisten-archiv-lizenz-nutzung/2>
- [M2] MediathekView forum, "Aktuelle Verteiler- und Filmlisten Server"
  (official list address liste.mediathekview.de): <https://forum.mediathekview.de/topic/3508/aktuelle-verteiler-und-filmlisten-server>
- [M3] MediathekView forum, list generated about hourly (2017-12-08): <https://forum.mediathekview.de/post/5348>
- [M4] MServer source code (GPL-3.0), `WriteFilmlistJson.java`, `DatenFilm.java`, `GeoLocations.java`: <https://github.com/mediathekview/MServer>
- [M5] MediathekViewWeb source code (GPL-3.0), `FilmlisteParser.ts`, `SearchEngine.ts`, `app.ts` (`/api/query`): <https://github.com/mediathekview/mediathekviewweb>

All retrieved 2026-12-08. No MediathekView or MediathekViewWeb code is copied
into FRAMEHALL; the format was implemented from the description above.
