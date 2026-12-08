# Joining language versions of one broadcast

MediathekView often lists a film twice: the German version and an original
version, for example `Skyfall` and `Skyfall (Englisch)` on 3sat, or
`Tatort: … (Originalversion)` on ARD. Both have the same picture and
different sound. Someone who downloads both into a library wants one library
entry whose audio language can be switched in the player, not two entries.

The downloader joins such a pair into one MP4 file: the video once, German
audio first and default, the other language second. It copies streams and
never re-encodes. The design started from a manual run on one installation
(18 pairs, all with bit-identical video) and from the Media Engine's rules for
FFmpeg and MP4. Security reviewed it (review `S-language-versions-design`,
conditions C1 to C7 below).

Code: `framehall.sources.downloads.versions` (which titles form a pair),
`framehall.sources.downloads.join` (the join) and the file helpers in
`framehall.sources.downloads.workdir`. The FFmpeg command and the stream hash
come from the Media Engine (`build_audio_merge_command`, `stream_hash`).

## 1. Switching it on

`FRAMEHALL_SOURCES_JOIN_LANGUAGE_VERSIONS` (default `false`, C7). With
`true`, the downloader joins pairs as described here. Downloads that finished
while it was `false` are not joined later.

## 2. When two downloads are a pair

All of the following must hold. Anything else stays two files.

1. **Provider:** both downloads are MediathekView downloads (`mediathekview`).
   No other provider lists language versions this way.
2. **State and place:** both are `succeeded`, with a `relative_path` and a
   recorded size, in the same destination (`destination_root` and
   `library_id`). The earlier one finished at most 7 days before the later
   one, and neither is joined or claimed (`joined_with_id` is empty).
3. **Owner and rights (C3):** both were requested by the same user
   (`created_by_user_id`; subscription downloads carry their owner) and have
   the same rights basis. A join never lets one user's download remove
   another user's file.
4. **Film list:** the downloader reads both entries from its local film-list
   index. It makes no network request. Both entries must:
   - have the same channel (not empty) and the same topic;
   - have titles that match after the language suffix of one of them is
     removed (case-insensitive, spaces collapsed);
   - have durations within 2 seconds of each other.

   Exactly one title has no suffix: that is the German version. The other ends
   in one of these suffixes: `(Englisch)`, `(englische Originalfassung)`,
   `(Originalversion)`, `(Originalfassung)`, `(OV)`. Audio description and
   sign-language versions are not language versions and are never joined;
   `(OmU)` and versions with burnt-in subtitles fail the picture check (rule 6).

   If an entry has left the index, the downloads are not joined.
5. **Files:** both files are still where the downloader placed them.
   - The downloader opens them, and every folder on the way, without
     following links.
   - Each must be a regular file of the downloader's own user, with one link,
     and the size recorded when it was placed.
   - A file that was moved, renamed, replaced, linked or changed is never
     touched. After FFprobe has read a file (by the name its descriptor has
     now), the name must still lead to the same file.
6. **Picture and sound:** `analyze_file` must find in both files the same video
   codec, size and frame rate, start times within 0.05 s, durations within
   0.5 s and exactly one audio stream each. Then:
   - the first video streams must have the same SHA-256 hash over their
     packets (FFmpeg's hash muxer, stream copy). This is the strict gate: an
     English broadcast with a different lead-in at the same length would shift
     every line of dialogue;
   - the two audio streams must have different hashes: German sound sold as
     the original version is no second language.

## 3. Language tags

- The German version's audio is tagged `deu`.
- The other version's audio is tagged `eng` when its title says `(Englisch)`
  or `(englische Originalfassung)`: the title wins, because 3sat tags English
  sound as German.
- Otherwise it keeps its own tag (normalised to ISO 639-2/T) unless that is
  German or says nothing (`und`, `mul`, `mis`, `zxx`); then it is `und`. An
  ARD `(Originalversion)` can be French or Italian, and a wrong tag is worse
  than none.
- Streams get no titles: the players name tracks by language.

## 4. The join

The downloader joins, in the download job of whichever download of the pair
finishes second, right after its file was placed as usual. It already probes
every download and has the import root read-write; the transcoder keeps its
read-only media mount, and the API never starts FFmpeg.

1. **Claim (C4).** Under a transaction-level advisory lock on the pair
   (`LANGUAGE_PAIR_LOCK` and a hash of destination, channel, topic and base
   title, PostgreSQL's two-key form) the job locks its own row,
   looks for the partner (section 2, rules 1 to 4), sets `joined_with_id` on
   both rows to each other and commits. The first download of a pair takes the
   same lock when it finishes, so two downloads that finish at the same moment
   cannot miss each other, and only one job joins a pair. No lock or
   transaction is held while FFmpeg runs.
2. **Open.** The job opens both files (rule 5) and its own work directory,
   which is private (0700) and on the same file system.
3. **Space (C5).** The free-space check asks for the size of both files
   together, and FFmpeg's size limit (`-fs`) is the same sum.
4. **Check** both files (rule 6).
5. **Write (C6).** FFmpeg reads both files through the descriptors opened in
   step 2 and writes the joined file through the descriptor of a new file
   that the job creates in its work directory (`create_joined_file`:
   `O_CREAT | O_EXCL | O_NOFOLLOW`, mode 0600); FFmpeg gets them as
   `/proc/self/fd/<n>` (`pass_fds`) and never opens a file by a name. The command (`build_audio_merge_command`) copies exactly the first
   video stream of the German file and the two audio streams, sets
   `-disposition:a:0 default` and `-disposition:a:1 0` (with FFmpeg 6.1 all
   audio tracks form one alternate group and only the default track is
   enabled), drops titles, tags and chapters (`-map_metadata -1`), and moves
   the index to the front.
6. **Verify.** `analyze_file` must find one video and two audio streams, the
   planned languages, German as the only default and the German duration
   within 0.5 s; the name must still lead to the file created in step 5, a
   regular file of the downloader's user with one link.
7. **Publish (C1).** One `renameat2(RENAME_EXCHANGE)` swaps the joined file
   and the German file: the German name never stands empty. If the file that
   was swapped out is not the German file checked in step 2, it is swapped
   back and nothing is joined. Where the file system cannot exchange names
   (`EINVAL`, `ENOSYS`, `EOPNOTSUPP`, `EXDEV`) nothing is joined; there is no
   fallback. The German original, now in the work directory, is removed there.
8. **Record.** The original version's row gets the German file's
   `relative_path` (only while it still points at the German row), and the
   library is scanned (`request_scan`). The scanner finds the German item's
   file changed in place: progress, matches and artwork stay; the original
   version's item disappears with its file.
9. **Remove the original (C2).** No name in a library folder is ever
   unlinked. The original version's file is moved into the work directory
   (`RENAME_NOREPLACE`), compared there with what step 2 checked (device,
   inode, size, one link, the downloader's user) and removed only there. A file
   that is not the one checked goes back without replacing anything: under its
   name, or ` (2)` and so on if that was taken meanwhile. A file that was
   renamed meanwhile stays where it is.

Steps 2 to 7 refuse with a reason (`source_language_join_refused`, for
example `video_differs`, `same_audio`, `insufficient_space`, `file_changed`,
`german_changed`, `exchange_unsupported`): both originals stay untouched, the
output is removed and the claim is released. A refused join never fails the
download.

### Interrupted joins

- A worker that stops during steps 2 to 6 leaves both originals in place. The
  claim stays, so no other job starts the same join meanwhile. Claims whose
  rows do not share a file count as stale 6 hours after the later download
  finished; the next MediathekView download that finishes in the same
  destination releases them. The pair then stays two files: nothing starts
  its join again.
- A worker that stops between steps 7 and 8 leaves the joined file under the
  German name and the original version's file next to it. The claim is
  released like above; the German name now holds a file the German download
  did not place, so that pair is never joined again. Nothing is lost.
- A worker that stops after step 8 leaves the original version's file next to
  the joined one. The rows record the join; the file stays until someone
  deletes it.
- After an unexpected error the download's work directory stays: it may hold
  the joined file being written or the German original that was swapped out.
  It is logged as `source_language_join_failed`.

## 5. API

Downloads in the API have `joined_with_id`: the partner download when the two
were joined into one file (both then have the same `relative_path`), else
`null`. The downloader writes the column (PJ-1), so Core shows a partner only
when both rows point at each other and belong to the same user. Deleting one
download of a pair sets the other's `joined_with_id` to `null`; the joined
file stays.

## 6. Alternative: join before anything enters the library

The first finisher would keep its file in its work directory and wait, as
`retry_scheduled` with the reason `waiting_for_partner`, until the partner had
finished or failed. Then no library file would ever be replaced.

It is not chosen, because:

- it needs a waiting state in the download state machine and in Studio;
- it has to decide what happens when the partner fails, is cancelled or never
  starts;
- it lets one job change another download's work directory while that
  download's job can start a new attempt.

The swap in section 4 is limited to files the downloader placed itself,
unchanged since then, after a verified join, and keeps the German name filled
at every moment.

## 7. Not included

- **Subtitles:** the download job does not fetch subtitle files yet. When it
  does, the German version's subtitles go next to the joined file as a sidecar
  (`<name>.de.vtt`).
- **More than two versions:** a third language, or an audio-description track
  as a third audio stream, is not joined.
- **Library files in general:** files that FRAMEHALL did not download, and
  downloads more than 7 days apart, are never joined.
- **Cleaning up work directories** that an unexpected error left behind
  (section 4) is up to the administrator.
