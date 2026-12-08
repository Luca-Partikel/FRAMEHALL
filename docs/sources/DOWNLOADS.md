# Download manager

Status: **domain logic (WP-S5) implemented and tested; downloads as jobs
with imports into libraries implemented and tested, 2026-12-08.** Code:
`core/src/framehall/sources/downloads/` (rules, service, work directories),
`core/src/framehall/sources/jobs.py` (job handlers), `tables.py`,
`settings.py`; tests: `core/tests/sources/test_download_*.py`. Jobs run on
the job framework ([ADR-0005](../adr/0005-job-system.md)). Providers and
their `fetch` method: [PROVIDER_INTERFACE.md](PROVIDER_INTERFACE.md). The
HTTP API: [API.md](API.md).

Sections 1 to 7 are pure logic without database access, I/O or clocks of
their own: callers pass the time, the free space and the random source, so
every rule is tested without waiting or touching a disk. Sections 8 to 12
describe how the jobs use them.

## 1. Downloads and their states

`Download` (`model.py`) is an immutable record: provider id, item id,
destination id (the storage the file goes to), priority, state, attempt and
failure counters, announced size, progress, the current attempt's deadline,
the next retry time and the last failure. Every action returns a new record
or raises `DownloadStateError` (`invalid_download_state`).

The states are the job states of ADR-0005, so the job framework can store
them one to one:

| Action | From | To |
| --- | --- | --- |
| `start` | `queued`, or `retry_scheduled` once due | `running` (attempt counted, deadline set) |
| `record_progress` | `running` | `running` |
| `succeed` | `running` | `succeeded` |
| `fail` | `running` | `retry_scheduled` (retryable, attempts left) or `failed` |
| `expire` | `running` past its deadline | `failed` (`download_aborted` / `time_limit`) |
| `interrupt` | `running` (worker restart, lost lease) | `queued`, or `failed` when no attempts are left |
| `pause` | `queued`, `running`, `retry_scheduled` | `paused` |
| `resume` | `paused` | `queued` |
| `cancel` | any state that is not final | `cancelled` |
| `retry_now` | `failed`, `cancelled`, `retry_scheduled` | `queued` |

- **Pause and cancel.** Pausing keeps the partial file so the next attempt
  resumes it (`transfer.py` resumes `.part` files; the YouTube provider
  resumes from its staging directory). Cancelling means the partial file is
  to be deleted; a cancelled download that is retried starts from zero.
- **What counts as a failure.** Only failed attempts count towards the
  retry limit. A paused attempt does not; an interrupted one does, so a
  download that crashes the worker every time cannot loop forever.
- **Manual retry** (`retry_now`) resets the failure count of a failed or
  cancelled download and moves a scheduled retry forward.
- **One per target.** `target` is the item at its provider and the
  destination. The database allows one unfinished download per target
  (`uq_source_downloads_active_target` on a SHA-256 of provider, item and
  destination, section 8); the scheduler also never runs two downloads of
  one target at once.
- **Abandoned partial files.** Every download has its own work directory
  (section 9), and providers write only inside it (YouTube's staging
  directory too). When a download is cancelled, the `sources.cleanup` job
  deletes that directory once the attempt has stopped (files and links
  only, never what a link points to).

## 2. Retries

`classify` (`retry.py`) turns the exception of a provider's `download`
into a `DownloadFailure`: the error's stable `code`, a detail `reason` and
whether it is worth retrying. Messages are never kept: they can contain
URLs or titles.

| Retried | Not retried |
| --- | --- |
| Connection failures, timeouts | Unsafe URLs (`url_rejected`), refused paths, existing files |
| HTTP 408, 425, 429, 500, 502, 503, 504 | Other HTTP statuses (`http_404`, `http_403`, ...) |
| A provider that is not ready yet | Files that are too large or not media |
| An attempt that was too slow (`too_slow`) | The time limit (`time_limit`) |
| Other I/O errors (`io_error`) | Unavailable items (geo-blocked, private, removed, ...) |
| An interrupted attempt | Missing permission (`download_not_permitted`) |
| | A full or read-only disk (`storage_full`, `storage_not_writable`) |
| | Unknown exceptions (`internal_error`, with the type name only) |

`RetryPolicy` waits `base_delay * multiplier ** (n - 1)` after the `n`-th
failure (default 30 s doubling up to 1 h), varied by up to `jitter` (10 %)
so many downloads from one server do not retry at once, and gives up after
`max_attempts` failures (default 5).

## 3. The queue

`plan` (`scheduler.py`) looks at all downloads and returns which to start
now; it changes nothing, so the job framework can start them in one
transaction.

- **Order:** higher priority first (`HIGH`, `NORMAL`, `LOW`), then the
  oldest. Paused, interrupted and retried downloads keep their place.
- **One per target:** a download whose item and destination are already
  being downloaded waits.
- **Limits** (`QueueLimits`): at most `max_running` downloads (default 3)
  and at most `max_running_per_provider` per provider (default 2, with
  overrides per provider id), so no platform gets many parallel connections
  from one server. Values 1 to 32.
- **Storage:** with the bytes that may still be written per destination,
  a download starts only if it fits after what running downloads there
  will still write. One that does not fit is reported as
  `waiting_for_storage`; smaller ones behind it may start. A download of
  unknown size needs some room above the reserve, and so does every other
  one: a retry that already wrote more than its announced size has "0
  bytes left" but is still growing. The transfer's total
  (`Content-Length`, from the progress reports) wins over the announced
  size once known.
- **Time limit** (`QueueLimits.time_limit`, default 6 h, 1 minute to 7
  days): `start` sets the attempt's deadline, and `plan` lists running
  downloads past it as `overdue` for the worker to stop and `expire`. They
  hold their slots until then.

## 4. Progress and the limits of one attempt

- `ProgressMeter` (`progress.py`) turns the providers' progress callback
  `(bytes on disk, expected total)` into reports with fraction, speed over
  a sliding window (default 10 s) and remaining time, at most one per
  second (the first report and completion are never held back). A file the
  provider starts again resets the speed.
- `AttemptGuard` stops an attempt (security review note N7): `check` in the
  progress callback raises `DownloadAbortedError` with `time_limit` when
  the attempt runs too long, and with `too_slow` when, after a grace period
  (default 120 s), its average rate stays below a minimum (default 4 KiB/s;
  bytes resumed from a partial file do not count). `remaining()` gives the
  seconds for an overall `asyncio.timeout` around the attempt, which also
  stops a server that sends nothing at all.

## 5. Storage checks

`read_storage` (`storage.py`) reads a destination's size and the space an
unprivileged process may still use (`statvfs`, `f_bavail`). `StoragePolicy`
keeps a reserve, the larger of `min_free_bytes` (default 2 GiB) and
`min_free_percent` (default 2 %) of the volume, because the library, the
database and the transcoder share the disk. `available` is what the
scheduler gets per destination; `check_space` answers the same question for
a single download, and never lets anything more be written once nothing is
left above the reserve.

## 6. File name templates

Administrators choose how downloaded files are named
(`FilenameTemplate`, `templates.py`); the default is `{title} [{id}]`.

| Field | Spec | Example |
| --- | --- | --- |
| `title`, `id`, `provider`, `channel`, `series` | `.N`: at most `N` characters (1 to 200) | `{title:.80}` |
| `date` (publication date) | date pattern from `%Y %y %m %d %H %M` and `- _ .` and space; default `%Y-%m-%d` | `{date:%Y-%m}` |
| `year`, `index` (position in a playlist) | `0N`: pad to `N` digits (1 to 6) | `{index:03}` |

`/` in the template starts a subdirectory (at most three), for example
`{channel}/{date:%Y} {title} [{id}]`. `{{` and `}}` are literal braces.
The template names the file without its extension; the extension comes
from the probed container (section 9).

Safety:

- The syntax is FRAMEHALL's own, not Python's `str.format`: no attribute or
  item access (`{title.__class__}`), no conversions, unknown fields and
  specs are refused when the template is saved (`FilenameTemplateError`,
  `invalid_filename_template`, with a reason and a position).
- Templates that start with `/`, contain `.` or `..` as a directory,
  backslashes or control characters, or give every file the same name (no
  field in the file name) are refused.
- Values never create directories: `/` and `\` in a title become `_`.
  Every directory and file name goes through `safe_filename` (no leading
  dots, no reserved Windows names, no control or format characters, at most
  255 bytes per directory and 200 bytes for the file name, leaving room for
  the extension and `.part`). Missing values render empty; empty
  directories are left out and an empty file name becomes the item id.
- The result is a relative path checked with `check_relative_path`; the
  worker links the finished file there without replacing anything
  (section 9).

## 7. Opening local files (review note N4)

`open_inside` (`paths.py`) opens a file inside a local root for reading:
it resolves and checks the path, opens it without following a final link,
and then checks the descriptor itself: a regular file, the same device and
inode that was checked, and (where `/proc` shows it) still inside the root.
A directory swapped for a link between the check and the open is refused.
The media import and the download manager open local source files only
through it.

## 8. Downloads in the database and as jobs

Downloads are rows of `source_downloads` ([DATABASE.md](../DATABASE.md));
the row holds the `Download` record of section 1 (`service.to_download` and
`service.apply` convert). Failure codes and reasons are stored as cleaned
codes (`[a-z0-9_]`, at most 64 characters, security note DJ-3); messages,
URLs and paths are never stored or logged.

**Creating a download** (`service.create_download`), in this order, before
anything is written:

1. The file name template is parsed (section 6).
2. The destination is checked (section 10).
3. The item is looked up: a URL through the registry (`accept_url`, then
   `resolve_item`), a local file through the local directory provider, an
   item id through a provider that can search (`get_item`).
4. `decide_download` must permit it ([PROVIDER_INTERFACE.md](PROVIDER_INTERFACE.md)
   section 3), otherwise `download_not_permitted` with the reason.
5. The template is rendered into `target_stem`. A rights basis is recorded
   with the user's id, user name and the time; the name survives when the
   user is deleted, and the rights fields are written only here (DJ-6).
6. The row is inserted. A second unfinished download of the same item into
   the same destination is refused with `download_exists`.

Then the dispatcher runs in the same transaction. Pause, resume, cancel and
retry (`pause_download`, `resume_download`, `cancel_download`,
`retry_download`) apply the actions of section 1; pausing or cancelling a
running attempt asks its job to stop (`cancel_job`; the worker notices
within its heartbeat interval), and cancelling also queues the cleanup.
Callers commit and then wake the workers.

**Job types** (queue `sources`, `downloads/jobtypes.py`):

| Type | Does | Attempts |
| --- | --- | --- |
| `sources.download` | One attempt of one download (section 9) | 1 |
| `sources.tick` | Runs the dispatcher: due retries, overdue attempts, lost attempts | 3 |
| `sources.cleanup` | Deletes a cancelled download's work directory once its attempt has stopped | 10 |

The download row, not the job, owns retries, backoff and the time limit, so
a download job has a single attempt. A worker that stops normally returns
the job to the queue without using it, and the attempt resumes on the next
worker. A worker that crashes leaves the job to fail when its lease ends;
the next tick puts the download back in the queue (`interrupt`, which counts
as a failed attempt, so a download that crashes every worker ends).

**The dispatcher** (`service.dispatch`) runs in the caller's transaction
under a transaction-scoped advisory lock, so two processes never start the
same download:

1. Lock the unfinished rows.
2. Put back attempts whose job is final or gone (`interrupt`).
3. Stop attempts past their deadline (`expire`, and cancel their job).
4. Ask `plan` (section 3) what to start, with the free space of every
   destination, and start it: `start` and a `sources.download` job.
5. Keep one waiting `sources.tick` while any download is unfinished, due at
   the earliest retry or deadline and at most 60 seconds ahead.

It runs after creating, resuming and retrying a download, after every
attempt, and in the tick.

## 9. One attempt

`jobs.run_attempt` (handler of `sources.download`):

1. Lock the row; go on only while it is `running` with this job's id (a
   paused or cancelled download does nothing).
2. Check the destination again (section 10).
3. Open the work directory `<destination>/.framehall-staging/<download id>/`.
   It lies on the destination's filesystem, so the finished file can be
   linked into place, and the library scanner skips folders that start
   with a dot. Its folders are private (`0700`) and owned by the worker's
   user. Before every attempt everything in it must be a regular file,
   owned by that user, with a single link; anything else (a planted link, a
   file of someone else) fails the attempt with `invalid_destination` /
   `unsafe_path`, and nothing is resumed through it (DJ-1). The attempt
   keeps the work directory open until the file is placed and gives the
   provider `/proc/<pid>/fd/<n>` instead of its path (DJ-7c): that path
   names the opened folder itself, for the worker and for programs it
   starts (FFmpeg), so whoever renames or replaces the root or a folder
   above it while the download runs cannot redirect the provider's writes.
   When the attempt is interrupted (cancellation, time limit), the folder
   stays open for two more minutes: asyncio cannot stop a thread the
   provider started, and a descriptor number closed at once could name the
   next attempt's folder by the time that thread writes (DJ-7d). Another
   attempt of the same download waits until then before it starts, so it
   never writes beside such a thread (DJ-7e; the `downloader` runs one
   worker process, and a process that stops ends its threads). Every
   interrupted attempt is counted, so the next one waits for the last of
   them, and a folder that fails to close still ends the wait (LW-2).
   This relies on the provider contract (LW-1): `fetch` may raise, other
   than by being cancelled, only after every thread and child process it
   started has stopped, because any other failure closes the folder at
   once.
4. A finished file left by an earlier attempt (a worker that stopped
   between downloading and placing) is used as it is. Otherwise the free
   space is checked (section 5, IR-7) and the provider's `fetch` runs in the
   work directory, under `asyncio.timeout` until the attempt's deadline.
   The progress callback checks the `AttemptGuard` (time limit, minimum
   rate; review note S5-3); every two seconds the progress is written to
   the row and the job, and the free space is checked again: a disk that
   fills up stops the attempt with `storage_full` / `insufficient_space`,
   which is retried. The rest still to write comes from the transfer's
   total (`Content-Length`) when the provider reports one, else from the
   announced size; a size the provider announced is an estimate
   (MediathekView's film list gives about half the size of some HD films),
   so once more than the total was written the rest counts as unknown and
   the attempt stops as soon as the reserve is reached. The provider's
   result must be the one finished file in the work directory.
5. FFprobe (`framehall.media.analyze_file`) reads the file and its container
   decides the extension, never the provider or the URL (IR-5): `mp4`,
   `m4v`, `m4a`, `mov`, `3gp`, `matroska` (`.mkv`), `webm`, `mpegts`
   (`.ts`), `avi`, `mp3`, `flac`, `ogg`, `wav`, `aac`. A file FFprobe cannot
   read, or another container, fails with `not_media` (not retried); a
   failure of FFprobe itself with `probe_failed` (retried).
6. Lock the row again; if it is still this attempt, place the file
   (`workdir.place`): the folders of `target_stem` are created one at a
   time relative to directory descriptors, never following a link (S5-1,
   DJ-2), and the file is hard-linked into place without replacing
   anything; a name that is taken gets ` (2)` up to ` (99)`, then
   `name_clash`. On filesystems without hard links it is renamed, also
   without replacing. The placed file is checked (same device and inode),
   then removed from the work directory. In the same transaction the row
   becomes `succeeded` with `relative_path`, an import asks for a library
   scan, and the dispatcher starts the next downloads. The work directory
   is deleted afterwards.

Every other exception is classified (section 2) and recorded with `fail`.
Cancellation (pause, cancel, a stopping worker, the job's own timeout)
reaches the provider as `asyncio.CancelledError`; providers that run a
thread stop it through their cancel event. A paused download keeps its
partial files, so the next attempt resumes them.

The worker builds the provider registry for every attempt, so settings
changed through the API apply at once and network facts are detected again
(review note R7). A provider that was disabled after the download was
requested fails the attempt with `provider_disabled`; MediathekView and
YouTube also decide the download permission again.

## 10. Destinations and imports into libraries

A download goes either to the **downloads folder** (default
`<data_dir>/downloads`; protected, never a library, its files stay until
someone moves them) or to an **import root**, from where it appears in a
library after the next scan.

Import roots are server configuration only (`FRAMEHALL_SOURCES_IMPORT_ROOTS`,
set by the installer; security note IR-2): the API can only choose among
them. When a download is created and again before every attempt, an import
root must (IR-1; the library service's `import_library` checks all but the
first two rules, and locks the library until the transaction ends):

| Rule | Otherwise (`invalid_destination` reason) |
| --- | --- |
| Be listed in `FRAMEHALL_SOURCES_IMPORT_ROOTS` | `not_configured` |
| Not overlap the downloads folder or the provider state folder | `protected_folder` |
| Lie strictly inside a media root (`FRAMEHALL_MEDIA_ROOTS`), never be the media root itself, and not overlap FRAMEHALL's configuration and data folders | `not_in_media_root` |
| Be a real folder, no link in any part of its path | `unsafe_path` |
| Not contain, or lie inside, another library's root | `overlaps_library` |
| Be exactly the root of a library | `no_library` |

The worker also refuses a root that does not resolve to itself when it
opens it (`unsafe_path`), a destination on another filesystem than its work
directory (`cross_device`) and a missing folder (`unavailable`).

**Nobody else may write in the root** (DJ-7). Providers write into the work
directory by name, so whoever can rename entries in the root could swap
`.framehall-staging` for a link while a download runs. A destination root
(the downloads folder too) that its group or others may write to is
refused with `writable_by_others`, unless it has the sticky bit (then only
an entry's owner renames it). The sticky bit does not hold back the owner
of the folder itself, so the root must also belong to the downloader's user
or to root, else `root_not_owned` (DJ-7b). The installer creates both
folders `0750` and owned by the downloader's user. A network share mounted
with `dir_mode=0777` (or similar) must therefore be mounted with a narrower
mode for imports, and with the downloader's user as owner (`uid=` or
`anonuid=`). Folders above the root are not checked here.

**The mounted folder must be the real one** (IR-10). Docker follows a link
in a bind mount's source when a container starts: whoever can write the
media share could replace `Downloads/` with a link and give the downloader
another host folder at its next start. So Core, which mounts the media
root read-only and sees such a link itself, checks the import root
whenever it accepts a download into it: every path component a real
folder, the root owned by FRAMEHALL's user (the downloader's), otherwise
`unsafe_path`. It records the root's device and inode in
`source_import_roots`. The downloader compares every descriptor it opens
of the root (creating the work directory, resuming, placing, cleaning up)
with that record. A different folder, or no record, fails the download
with `invalid_destination` / `import_root_changed` before anything is
written; it is not retried, and the administrator sees it in the download
list. After the share is repaired and the downloader restarted, retrying
the download imports it; a folder that was legitimately re-created is
recorded again with the next download into it.

Rules for what enters a library:

- **Create only** (IR-3). The downloader creates files and folders and
  never deletes, replaces, renames or changes anything it did not create
  for this download. Cleanup deletes only `.framehall-staging/<download id>`.
- **Modes** (IR-4): folders `0750`, files `0640`.
- **Only the media file** (IR-5): no `.nfo`, `.info.json`, artwork or other
  provider files. Rendered names that start with a dot, or whose last part
  is a sidecar name (`poster`, `folder`, `fanart`, `cover`, `banner`,
  `logo`, `thumb`), are refused.
- **Unrated** (IR-6): imported items carry no age rating, so child profiles
  do not see them until an administrator rates them. No rating is taken
  from provider metadata.
- **Scans**: after an import the library's scan is requested through the
  library service's `request_scan` (a `library.scan` job on the `media`
  queue; a waiting scan is reused and a running one walks the library once
  more), with the same checks as any library (IR-8).

Compose: only the `downloader` container mounts the import roots
read-write, at the same path Core sees them, and never a whole media root.
It needs `FRAMEHALL_MEDIA_ROOTS` (paths only) and
`FRAMEHALL_SOURCES_IMPORT_ROOTS` for the checks above, and FFprobe.

## 11. Server settings

`SourcesSettings` (`settings.py`), from the environment only, never the API:

| Variable | Default | Meaning |
| --- | --- | --- |
| `FRAMEHALL_SOURCES_DOWNLOADS_DIR` | `<data_dir>/downloads` | Downloads that are not imported |
| `FRAMEHALL_SOURCES_STATE_DIR` | `<data_dir>/sources` | Provider caches (MediathekView index, yt-dlp cache) |
| `FRAMEHALL_SOURCES_IMPORT_ROOTS` | none | Comma-separated import roots, at most 16 |
| `FRAMEHALL_SOURCES_FFMPEG_PATH`, `FRAMEHALL_SOURCES_DENO_PATH` | `PATH` | Programs for the YouTube provider |
| `FRAMEHALL_SOURCES_MAX_RUNNING` | 3 | Downloads at once (1 to 16) |
| `FRAMEHALL_SOURCES_MAX_RUNNING_PER_PROVIDER` | 2 | Downloads at once per provider (1 to 16) |
| `FRAMEHALL_SOURCES_ATTEMPT_TIME_LIMIT_MINUTES` | 360 | Time limit of one attempt (1 minute to 7 days) |
| `FRAMEHALL_SOURCES_MAX_ATTEMPTS` | 5 | Failed attempts before a download fails (1 to 100) |
| `FRAMEHALL_SOURCES_MIN_FREE_GIB`, `FRAMEHALL_SOURCES_MIN_FREE_PERCENT` | 2, 2 | Free-space reserve per destination |
| `FRAMEHALL_SOURCES_JOIN_LANGUAGE_VERSIONS` | `false` | Join the German and the original version of a MediathekView film into one file ([LANGUAGE_VERSIONS.md](LANGUAGE_VERSIONS.md)) |

Paths must be absolute and must not contain `$` or start with `~` (yt-dlp
expands both; review note Y-1).

Provider settings (enabled, configuration) are stored in `source_providers`
(`store.PostgresProviderStateStore`). Until secrets are encrypted at rest
(security review finding 3), a provider with secret settings cannot be
stored there: saving raises `secret_storage_unavailable`.

## 12. Security conditions and what is not done yet

The design was reviewed by Security (W2: downloader and imports): import
roots are the one exception to read-only media roots (LR-4), granted with
IR-1 to IR-8 and IR-10 (section 10; IR-9 is the installer's check), and the
jobs follow DJ-1 to DJ-6 (sections 8 and 9; DJ-4 and DJ-5 below). Before a
release enables download jobs:

- **DL-1**: the downloader connects as the restricted database role
  `framehall_downloader` ([DATABASE.md](../DATABASE.md), Database roles); the
  migration of the source tables grants it `SELECT` on `source_providers`
  and `source_import_roots` and `SELECT`, `UPDATE` on `source_downloads`.
  A test runs an import attempt on that role. The Valkey user limited to
  the queue keys is DevOps' part.
- **DL-2**: the downloader reaches the internet only through the egress
  gateway, which allows public addresses on ports 80 and 443
  ([PROVIDER_INTERFACE.md](PROVIDER_INTERFACE.md) section 7). The gateway
  is built; DevOps adds it as a service, moves the downloader to an
  internal network and sets `FRAMEHALL_SOURCES_EGRESS_GATEWAY`.
- **DJ-7**: destination roots that others may write to, or that belong to
  another user, are refused (section 10, DJ-7b); the installer creates them
  `0750` and owned by the downloader's user. Writes go through the open
  work directory (section 9, DJ-7c), and placing checks that the root still
  leads to that same folder (`unsafe_path`, or `import_root_changed` for an
  import root).

Known limits (review notes DJ-8, DJ-9): on filesystems without hard links
the placement falls back to a rename, and a file created at the target name
between the check and the rename would be replaced; FFprobe reads the
finished file by its real path (the media engine resolves paths before it
probes), and the placed file's size is read by path.

Not done yet:

- Progress events for the web interface: the downloader cannot publish
  events (DR-5), so clients poll the API ([API.md](API.md)), which shows
  downloads only to holders of the Source Manager permission and
  non-administrators only their own (DJ-4).
- Ratings set on a download or subscription (IR-6) and subtitles written
  by FRAMEHALL next to the media file (IR-5). Subscriptions (WP-S6,
  [SUBSCRIPTIONS.md](SUBSCRIPTIONS.md)) create ordinary downloads, so
  every rule of this document applies to them.
- Removing finished downloads from the history.
