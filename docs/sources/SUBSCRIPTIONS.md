# Subscriptions and monitoring

Status: **implemented, 2026-12-08 (WP-S6)**: `framehall.sources.subscriptions`,
tables in migration `a5622a78d6b9`, tests in `core/tests/sources/test_subscription*.py`.
Security conditions SUB-1 to SUB-8 are listed in section 8.
Builds on the download jobs ([DOWNLOADS.md](DOWNLOADS.md)), the Source
Manager API ([API.md](API.md)) and the providers' `monitor` capability
([PROVIDER_INTERFACE.md](PROVIDER_INTERFACE.md)).

A subscription watches one source and turns what appears there into
downloads, by rules the administrator sets. FRAMEHALL checks the source on a
schedule, remembers every item it has seen, and never downloads an item
twice or deletes a file it placed.

## 1. What can be subscribed

| Kind | Provider capability | Example |
| --- | --- | --- |
| `playlist` | `monitor` and `list_playlist` | A YouTube playlist |
| `channel` | `monitor` and `list_channel` | A YouTube channel's uploads |
| `search` | `monitor` and `search` | A saved MediathekView query (channel, series, text) |

Local directories are not subscribable yet: the `downloader` does not mount
them (DevOps layout), and watching a folder is a different job (later).

## 2. Import modes

| Mode | Downloads |
| --- | --- |
| `all` | Every item the source lists now and later (the listing is read up to `max_entries`, newest 1,000 by default) |
| `new` | Items published on or after `since` (a date the administrator sets), now and later; items without a publication date count from the first check |
| `future` | Only items that appear after the first successful check; the first check records what is there without downloading it |
| `selected` | Nothing by itself; the administrator picks items from the subscription's item list |

In every mode the administrator can pick single items as well (an older
episode in `future` mode) or skip one that a rule would download.

## 3. Items

Every item a check has seen is a row of the subscription
(`source_subscription_items`): its id at the provider, title, publication
time, position in the listing, when it was first and last seen, whether the
latest listing still has it, its availability and its state:

| State | Meaning |
| --- | --- |
| `seen` | Known, not wanted (mode, or before `since`) |
| `wanted` | To be downloaded; waits for its details (a resolve) |
| `unavailable` | Wanted, but the provider reports it removed, private, geo-blocked or not yet published; asked again at the next checks |
| `queued` | A download was created (`download_id`) |
| `skipped` | Not downloaded, with a reason: `skipped_by_admin`, `not_permitted` (the download rules refused it, for example a missing private-copy confirmation or rights basis), `gone` (unavailable for 30 days), `download_exists` (another download of it into the same folder), `invalid_name` (the file name template gives no usable name for it) |

`detail` says more where there is more to say: the availability
(`unavailable`, `geo_blocked`, `not_yet_available`), the download rule
(`rights_basis_required`, `private_copy_not_confirmed`) or the error code
of a failed lookup.

An item that drops out of the listing keeps its row and its file; it is
marked `listed = false`. Rows of items that were never downloaded and have
not been listed for 90 days are removed.

**Order.** `order` decides in which order wanted items become downloads:
`listing` (the provider's order; a playlist's own order), `oldest_first` or
`newest_first` (by publication time). Downloads start in the order they are
created. The file name template's `{index}` is the item's position in the
listing when its download was created.

**Unavailable items** are never downloaded and nothing tries to get past
the reason (DRM, geo-blocking, private videos). A premiere or announced
programme is asked again after its announced time; anything else at the
next checks, for 30 days, then it is `skipped` (`gone`).

## 4. Schedule

Each subscription has an interval (`interval_minutes`, 60 to 10,080,
default 360) and the time of its next check. A failed check is tried again
sooner (15 minutes, doubling up to the interval). `POST
/subscriptions/{id}/check` asks for a check now, at most once every 10
minutes. Checks of different subscriptions are spread by up to a tenth of
the interval so that they do not all start at once.

## 5. How a check runs

Core asks no provider (as for lookups, [API.md](API.md) section 3). Two job
types share the work:

1. `sources.subscriptions` on the `default` queue, in the `worker` (Core's
   database role): once a minute while any subscription is enabled. It
   reads finished jobs of subscriptions, updates their items, creates
   downloads and starts the next jobs. It holds an advisory lock, so one
   cycle runs at a time.
2. `sources.monitor` on the `sources` queue, in the `downloader`, behind
   the egress gateway: either `list` (read the listing, at most
   `max_entries` entries in pages) or `resolve` (the details of at most 20
   named items, by URL or id). One attempt, 10 minutes. Priority 20:
   after lookups (50), before downloads (0).

A subscription has at most one open monitor job. Core keeps its id in the
subscription's row (Core only), and for a resolve the id on each item it
asked for; it accepts only items it asked for, and checks every result as
untrusted before it uses it (size first, then strict parsing, then every
item rebuilt with texts cleaned; as security note S9-2 for lookups).

Downloads come from `create_download` with the item the resolve found, so
every check of the download path applies: the destination (downloads folder
or an import root that is a library's root, IR-1, IR-10), the download
permission with the subscription's rights basis, the file name template.
The downloader decides again before every attempt. At most 4 monitor jobs
run at once, so downloads keep most of the downloader's slots.

**Restarts.** Everything lives in PostgreSQL: subscriptions, items, the
next check time and the open jobs. After a restart, a monitor job that was
running is recovered by the job framework (its lease expires) and, having
one attempt, ends as failed; the next cycle records the failure and
schedules the next check. A job that is gone altogether (purged while no
cycle ran) is recorded as `check_lost` and asked again at once. The cycle
job schedules its successor before it starts its work, so a failing cycle
does not stop the schedule; creating, changing or enabling a subscription,
and asking for a check, start it again if it is missing. Only a waiting
cycle job on the `default` queue counts: the downloader's role may write
job rows on its own queue (security note PJ-1). Once Backend's periodic
jobs (`JobType(every=...)`) are on main, the cycle becomes one of them and
this chaining goes.

**What Core checks in a result.** A listing entry's id must have the form
of the provider's ids (`Provider.valid_external_id`); for playlists and
channels its link must be that item's own link
(`Provider.is_item_url`), because Core hands the link to the downloader
for the item's details. Saved searches look their items up by id, so no
link from a result goes back to the downloader. A playlist subscription
needs a playlist link and a channel subscription a channel link
(`Provider.collection_kind`), checked when it is created.

**Owners.** Before a cycle acts for a subscription it checks the owner: an
account that is gone, disabled or without `sources.manage` pauses it
(`enabled = false`, `paused_reason = owner_lost`, audited). Deleting the
account deletes its subscriptions. Downloads a subscription created stay,
with their files and their rights record (`rights_recorded_by_name`), when
the subscription or its owner goes; they follow the rules of every download.

## 6. API

All under `/api/v1/sources`, permission `sources.manage`; administrators
see every subscription, anyone else only their own (as tasks and
downloads).

| Method and path | Answer |
| --- | --- |
| `GET /subscriptions` | Cursor page |
| `POST /subscriptions` | 201: provider, kind, `url` or `query`, name, mode, `since`, order, interval, destination, priority, options, file name template, rights basis, enabled |
| `GET /subscriptions/{id}` | The subscription, with its last check (time, result code, counts) |
| `PATCH /subscriptions/{id}` | Change name, mode, `since`, order, interval, destination, priority, options, template, rights basis, enabled |
| `DELETE /subscriptions/{id}` | Removes it and its item rows; downloads and files stay |
| `POST /subscriptions/{id}/check` | 202: a check soon |
| `GET /subscriptions/{id}/items` | Cursor page; filter by state |
| `POST /subscriptions/{id}/items/{item}/select`, `/skip` | Pick or skip one item |

A rights basis given here is recorded with the user and the time, and the
subscription's downloads carry it with that user. Created, changed and
deleted subscriptions and recorded rights bases go to the audit log.

## 7. Limits

- 200 subscriptions in all; `max_entries` 1 to 5,000 (default 1,000).
- 5,000 item rows per subscription (the oldest unlisted, never downloaded
  rows go first).
- Monitor results at most 2 MiB (a listing of 5,000 entries), resolves at
  most 512 KiB.
- At most 4 monitor jobs open at once, over all subscriptions.
- At most 200 downloads created per cycle over all subscriptions, and none
  while 1,000 downloads of subscriptions are unfinished. A batch of item
  details (20) is asked for only while there is room for all of its
  downloads; the rest wait for a later cycle.
- `POST /subscriptions/{id}/check` at most once every 10 minutes (409
  `check_too_soon` with `Retry-After`).
- URLs at most 2,048 characters, search texts at most 200, names 200.
- A listing with more entries than `max_entries` is refused whole.

Known limits (security review notes SC-3, SC-4): the cap of 200
subscriptions and the cap on unfinished downloads hold for the whole
server, not per owner; and the downloads of a removed subscription no
longer count towards the cap of unfinished downloads (they stay, as every
download does).

## 8. Security conditions

| Note | Where |
| --- | --- |
| SUB-1 owner checked before every cycle acts, paused as `owner_lost` and audited; owner foreign key `CASCADE` | `service._owner_may_run`, `_pause`; `source_subscriptions.user_id` |
| SUB-2 rights basis recorded with user and database time on create and on a `PATCH` that gives it, audited in the same transaction; downloads carry basis, recorder and `subscription_id` | `service._record_rights`, `create_download(rights=, subscription_id=)` |
| SUB-3 results untrusted: size, strict parsing, texts cleaned and cut, only items Core asked for, ids and links by the provider's own rules, only the job id in Core's row, any fault fails the whole result | `service._apply_listing`, `_apply_resolve`, `_checked_entry` |
| SUB-4 the cycle type is never run from the `sources` queue (the worker claims only types declared on its queues); the downloader's role may write `sources.monitor` jobs but no cycle job on any queue (its `jobs` policies, Security PJ-1, extended by migration `a5622a78d6b9`) and has no grant on the subscription tables | tests `test_a_cycle_job_on_the_sources_queue_is_never_run`, `test_the_downloader_role_may_queue_monitor_jobs_but_never_the_cycle`, `test_the_downloader_role_cannot_touch_subscriptions` |
| SUB-5 a destination that cannot be used is the subscription's `last_error` (`destination_<reason>`) until its next check, not a retry every minute | `service._apply_resolve` |
| SUB-6 limits per cycle and for unfinished downloads; IR-7 applies to every download | section 7 |
| SUB-7 scoping as for downloads (others get 404), child profiles refused, URL and query checked in Core, check limit, audit | `router.py`, `tests/sources/test_subscriptions_api.py`, the authorisation matrix |
| SUB-8 logs carry ids and codes only | `service.py` |

## 9. Not in this package

- Automation rules, bandwidth limits and retention (WP-S7).
- Local directories as sources.
- Notifications about new items (no events from the downloader, DR-5).
