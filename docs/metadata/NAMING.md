# Naming media files for FRAMEHALL

FRAMEHALL recognises movies, episodes and music from their folder and file
names, the same layouts other media servers document, so an existing library
works without renaming. Names are only the starting point: `.nfo` files,
embedded tags and the metadata providers fill in the rest. The parser is
`framehall.metadata.parse_media_path` (`core/src/framehall/metadata/naming.py`);
the library scan calls it with each file's path relative to its library root.

## Movies

```
Movies/Inception (2010)/Inception (2010).mkv
Movies/Inception (2010)/Inception (2010) - Director's Cut.mkv   version label
Movies/Inception (2010) {edition-Extended}.mkv                   version label
Movies/Kill Bill (2003)/Kill Bill (2003) - cd1.avi               split movie, part 1
Movies/Inception.2010.1080p.BluRay.x264-GROUP.mkv                release name
Movies/The Matrix (1999) [imdbid-tt0133093]/The Matrix (1999).mkv
```

- The year in round or square brackets is the release year. In release names
  (`Title.Year.Tags`) the last year before the release tags counts, so
  `Blade.Runner.2049.2017.2160p.mkv` is *Blade Runner 2049* from 2017.
- Text after ` - ` behind the year, or `{edition-...}`, is the version label
  (`Extended`, `Director's Cut`, `2160p`). Several files of one movie become
  versions of one item.
- `cd1`, `part2`, `disc1` at the end mark a movie split over several files.
- A file without a year in a folder `Title (Year)` takes the folder's title
  and year; so does a generic name such as `movie.mkv`. When file and folder
  name the same year, the folder's title wins (it is usually the tidy one).
- Provider id hints in a file or folder name are used for matching:
  `[imdbid-tt0133093]`, `[tmdbid-603]`, `{tmdb-603}`, `[tvdbid-81189]`.

### Downloads from broadcaster libraries

Files saved from TV broadcasters' online libraries (for example with
MediathekView) often carry a language or accessibility label and a series
name:

```
James Bond 007 - Skyfall (Englisch).mp4
Das Boot (OmU) (1981).mkv
Tatort - Borowski und der Wiedergänger - Hörfassung.mp4
Der Bergdoktor - S01E02 - Zwischen den Welten (Audiodeskription).mp4
```

- A label at the end, in brackets or after ` - `, is dropped from movie,
  episode and video titles when every word in it is a language or
  accessibility word and at least one names a language version or an
  accessible version: `(Englisch)`, `(Originalversion)`, `(OV)`, `(OmU)`,
  `(mit Untertiteln)`, `(Englisch mit deutschen Untertiteln)`,
  `(Audiodeskription)`, `(Klare Sprache)`, `- Hörfassung`. Up to four labels
  in a row are dropped. Titles such as *Englisch für Anfänger* or
  *Original* and labels such as `(Director's Cut)` stay. Music titles keep
  their labels.
- `Series - Title` keeps the whole name as the title. When a provider search
  for it finds no clear match, the part after the first ` - ` and the last
  part are searched as well (`Skyfall` for `James Bond 007 - Skyfall`), so
  titles such as *Mission: Impossible - Fallout* still match as a whole.
  When the name has no year, a film found only through such a part is
  offered for confirmation instead of applied: an episode of a series often
  shares its title with an unrelated film, and a match brings that film's age
  rating. Titles from an `.nfo` file are searched only as they are.
- Items scanned before this rule keep their old title until their file
  changes or the library is scanned in full. Fetching a library's metadata
  again still matches them: a title that finds nothing is searched once more
  without its labels, then with the part after the series name.

## Shows

```
Shows/Breaking Bad (2008)/Season 01/Breaking Bad - S01E02 - Cat's in the Bag.mkv
Shows/Breaking Bad (2008)/Season 01/Breaking Bad - S01E01-E03.mkv   episodes 1 to 3
Shows/Breaking Bad (2008)/Season 01/Breaking Bad - S01E01E02.mkv    episodes 1 and 2
Shows/Breaking Bad (2008)/Season 1/1x02 - Title.mkv
Shows/Breaking Bad (2008)/Specials/Breaking Bad - S00E01.mkv        season 0
Shows/Die Sendung mit der Maus/Die Sendung mit der Maus - 2024-03-15.mkv   by air date
Shows/Anime/Anime - 012.mkv                                          absolute number
```

- Season folders: `Season 1`, `Season 01`, `S01`, `Staffel 1`, `Saison 1`,
  `Temporada 1`, `Stagione 1`, `Seizoen 1`, `Series 1`; `Specials` is season 0.
- Episode numbers: `S01E02`, `1x02`, multi-episode `S01E01E02`, `S01E01-E03`,
  `S01E01-02`, `2x03x04`; inside a season folder also `E07`, `Episode 7`,
  `Folge 7` or a leading `07 - Title`. The number in the file name wins over
  the season folder.
- Daily shows: `2024-03-15`, `2024.03.15` or `15.03.2024` in the file name.
- The show is the folder above the season folder, otherwise the file's own
  folder, otherwise the name before the episode number. Season pack folders
  such as `Breaking.Bad.S01.1080p.BluRay` name the show by their prefix.
- A file in a shows library without any episode number is reported without
  numbers; the scan decides what to do with it.

## Music

```
Music/Artist/Album (2010)/01 - Title.flac
Music/Artist/2010 - Album/02. Title.mp3
Music/Artist/Album/CD2/03 Title.flac      disc 2
Music/Artist/Album/1-03 Title.flac        disc 1, track 3
```

Embedded tags (artist, album, track and disc numbers) are read by the media
analysis and take precedence; the path fills the gaps.

## Personal videos

Personal video libraries are never matched against providers. The file name
is the title; a leading date (`2023-07-14 Holiday.mp4`) becomes the date.

## Subtitles next to a video

```
Inception (2010).de.srt            German
Inception (2010).German.forced.srt forced German
Inception (2010).en.sdh.srt        English for the hearing impaired (also .cc, .hi)
Inception (2010).en.default.ass    default track
Inception (2010).en.Commentary.srt label "Commentary"
```

The name must start with the video's file name without extension. Accepted
formats: `.srt`, `.vtt`, `.ass`, `.ssa`, `.smi`, `.sup` (PGS) and `.idx`
(VobSub). `.sub` is not read because the name cannot tell MicroDVD text from
VobSub data. Languages are two- or three-letter codes or English and native
language names; `hi` alone means Hindi, after a language it means hearing
impaired.

## `.nfo` files

Kodi-style `.nfo` files next to a movie or episode, or `tvshow.nfo` in a show
folder, are read for title, original and sort title, year, release and air
dates, plot, tagline, runtime, genres, studios, certification, season and
episode numbers, directors, cast and provider ids (`<uniqueid type="tmdb">`).
A file that only contains a link to a TMDB, IMDb or TheTVDB page gives that
id. `<lockdata>true</lockdata>` keeps FRAMEHALL from replacing the metadata
with provider data. Files over 512 KiB and files with document type or
entity declarations are not parsed. The declared encoding is used when it is a
text encoding (UTF-8, UTF-16, Latin-1, Windows code pages and the common East
Asian ones); anything else is read as UTF-8. At most 30 genres, studios and
directors and 100 actors are kept, and multi-episode files give up to 50
episode numbers.

## Artwork next to the files

```
Movies/Inception (2010)/poster.jpg                  poster (also folder.jpg, cover.jpg)
Movies/Inception (2010)/fanart.jpg                  background (also backdrop.jpg)
Movies/Inception (2010)/clearlogo.png               logo (also logo.png)
Movies/Inception (2010)/Inception (2010)-poster.jpg poster, in any folder (also "Inception (2010).jpg")
Shows/Dark (2017)/poster.jpg                        show poster; fanart.jpg, clearlogo.png as above
Shows/Dark (2017)/season01-poster.jpg               season poster (season-specials-poster.jpg)
Shows/Dark (2017)/Season 02/folder.jpg              season poster (also poster.jpg, cover.jpg)
Shows/Dark (2017)/Season 01/Dark - S01E01-thumb.jpg episode still (also "Dark - S01E01.jpg")
Music/Band/Album/cover.jpg                          album cover (also folder.jpg, front.jpg)
```

Every scan picks these up, with or without a metadata provider, and they win
over a provider's images. Names like `poster.jpg` count only in a folder that
holds one movie, one show, one season or one album; names that start with the
video's file name count anywhere. `.jpg`, `.jpeg`, `.png` and `.webp` are
read (JPEG, PNG and WebP content, up to 20 MiB each). Delete the file and the
provider's image comes back after the next scan.

## Ignored files

Hidden files and folders (starting with `.`), NAS housekeeping folders
(`@eaDir`, `#recycle`, `$RECYCLE.BIN`, `lost+found`, `System Volume
Information`), `Sample` folders and sample files, and bonus material:
folders `Extras`, `Featurettes`, `Behind The Scenes`, `Deleted Scenes`,
`Interviews`, `Scenes`, `Shorts`, `Trailers`, `Other`, `Clips`, `Backdrops`,
`theme-music`, `theme-videos` inside a movie or show folder, files ending in
`-trailer`, `-featurette`, `-behindthescenes`, `-deleted`, `-interview`,
`-scene`, `-short`, `-other`, `-extra`, `-clip`, and files named `trailer`,
`sample`, `theme` or `backdrop`. DVD and Blu-ray folder structures
(`VIDEO_TS`, `BDMV`) are not supported yet.
