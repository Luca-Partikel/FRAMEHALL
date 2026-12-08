# Download manager: domain logic

Status: **domain logic implemented and tested (WP-S5), 2026-12-08.** Code:
`core/src/framehall/sources/downloads/`; tests:
`core/tests/sources/test_download_*.py`. The job integration (persistent
records, workers, events) follows once the job framework exists (WP-B5,
[ADR-0005](../adr/0005-job-system.md)). Providers and their download
methods: [PROVIDER_INTERFACE.md](PROVIDER_INTERFACE.md).

Everything here is pure logic without database access, I/O or clocks of its
own: callers pass the time, the free space and the random source, so every
rule is tested without waiting or touching a disk.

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
  destination; partial files are keyed by it (YouTube's staging directory
  `framehall-<hex>` too). `idempotency_key` (`download:<sha256>`) is meant
  for the job framework's unique index on non-final jobs, so the same
  target cannot be queued twice; the scheduler also never runs two
  downloads of one target at once.
- **Abandoned partial files.** When a download is cancelled, or a failed
  one is removed from the history, the worker deletes its partial files:
  for YouTube with `YouTubeProvider.discard_partial(external_id,
  directory)`, which removes the staging directory (files and links only,
  never what a link points to).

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
  unknown size needs some room above the reserve.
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
a single download.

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
The template names the file without its extension; the provider adds it.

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
  caller joins it to the destination and moves the finished file there
  without replacing anything (`move_without_replacing`).

## 7. Opening local files (review note N4)

`open_inside` (`paths.py`) opens a file inside a local root for reading:
it resolves and checks the path, opens it without following a final link,
and then checks the descriptor itself: a regular file, the same device and
inode that was checked, and (where `/proc` shows it) still inside the root.
A directory swapped for a link between the check and the open is refused.
The media import and the download manager open local source files only
through it.

## 8. Not yet done

- Persistence, workers, leases and progress events: with the job framework
  (WP-B5). The worker then: plans, starts, runs the provider's `download`
  under `AttemptGuard` and `asyncio.timeout`, records progress through
  `ProgressMeter`, classifies failures, expires overdue attempts, deletes
  partial files of abandoned downloads (for YouTube: `discard_partial`) and
  imports the result.
- A common download entry point across providers (their `download`
  signatures differ today: URL, item id, quality, rights basis).
- Server settings and API for limits, storage policy and templates (WP-B7,
  WP-S9).
