# Source Manager API

Status: **implemented and tested, 2026-12-08 (WP-S9).** Code:
`core/src/framehall/sources/router.py` (endpoints), `schemas.py` (bodies),
`tasks.py` (lookups and refreshes in Core), `tasktypes.py` (their jobs),
handlers in `jobs.py`; tests: `core/tests/sources/test_api.py`,
`test_api_authorisation.py`. The machine-readable contract is
`core/openapi.json` (tag `sources`). General API rules (authentication,
problem details, pagination): [../API.md](../API.md).

## 1. Who may do what

| Permission | Roles | Allows |
| --- | --- | --- |
| `sources.manage` | ADMIN, SUPERADMIN | List providers, look up URLs, search, self-tests, index refreshes, destinations, create and control downloads |
| `sources.configure` | SUPERADMIN | Provider settings, enabling and disabling providers, the private-copy confirmation |

USER and CHILD accounts have neither (403 `permission_denied`). No
permission applies while a child profile is active (403
`child_profile_active`, AUTH_REQUIREMENTS AZ-4). Changing settings, enabling
a provider and confirming or withdrawing private copies also need the
password confirmed within the last 10 minutes (`POST
/api/v1/auth/reauthenticate`; otherwise 403 `reauthentication_required`,
security note S9-4); disabling does not.

Administrators see every user's lookups and downloads. Anyone else who
holds `sources.manage` (no role does today) sees only their own; another
user's task or download answers 404, as one that does not exist (security
notes DJ-4, B5-3, S9-3).

Provider changes, private-copy confirmations and created downloads are
written to the audit log in the same transaction: `source.provider.configured`
(the names of the changed settings, never their values),
`source.provider.enabled`, `source.provider.disabled`,
`source.private_copy.confirmed`, `source.private_copy.withdrawn` and
`source.download.created` (provider, rights basis, whether it is imported).

## 2. Endpoints

All under `/api/v1/sources`.

| Method and path | Permission | Answer |
| --- | --- | --- |
| `GET /providers` | manage | Every provider: capabilities, settings (secrets masked), settings schema, download rules, `private_copy` for MediathekView |
| `GET /providers/{id}` | manage | One provider |
| `PUT /providers/{id}/config` | configure, recent password | The provider; all settings, checked against its schema, unknown ones refused (DJ-5) |
| `POST /providers/{id}/enable`, `/disable` | configure (enable: recent password) | The provider |
| `POST /providers/{id}/private-copy` | configure, recent password | Body `{"private_use": true}`; records your user name and the time |
| `DELETE /providers/{id}/private-copy` | configure, recent password | Withdraws the confirmation |
| `POST /providers/{id}/test` | manage | 202, a task: the provider's self-test, also for a disabled provider |
| `POST /providers/{id}/refresh` | manage | 202, a task: import the MediathekView film list now |
| `POST /lookups` | manage | 202, a task: `{"kind": "url", "url": ...}` or `{"kind": "search", "provider_id": ..., "query": {...}, "cursor": ...}` |
| `GET /tasks/{id}` | manage | The task, with its result once it is done |
| `GET /destinations` | manage | The downloads folder and the import roots, with their library and whether each can be used now |
| `GET /downloads` | manage | Cursor page, newest first; `state` filters (repeatable) |
| `POST /downloads` | manage | 201, the download |
| `GET /downloads/{id}` | manage | The download |
| `POST /downloads/{id}/pause`, `/resume`, `/cancel`, `/retry` | manage | The download |
| `GET /subscriptions` | manage | Cursor page, newest first |
| `POST /subscriptions` | manage | 201, the subscription (section 6) |
| `GET /subscriptions/{id}` | manage | The subscription, with its last check and item counts |
| `PATCH /subscriptions/{id}` | manage | The subscription; only the fields given change |
| `DELETE /subscriptions/{id}` | manage | 204; its downloads stay |
| `POST /subscriptions/{id}/check` | manage | 202, the subscription: a check within a minute; at most once every 10 minutes |
| `GET /subscriptions/{id}/items` | manage | Cursor page of its items; `state` filters (repeatable) |
| `POST /subscriptions/{id}/items/{item}/select`, `/skip` | manage | The item |

## 3. Lookups and tasks

Core asks no provider: everything that reaches a provider's network or its
state files runs as a job on the `sources` queue in the `downloader`
container, behind the egress gateway. Core only checks a URL's syntax and
the providers' URL rules, without DNS, so a bad URL is refused at once
(422 `url_rejected` with `reason`, or `no_provider_for_url`) and nothing is
queued for it. When no enabled provider takes the link but a disabled one
would, the answer is 409 `provider_disabled` with `provider_id`, the first
such provider in registration order (`youtube` for a `youtu.be` link while
YouTube is off), so the client can say which provider to turn on. Only the
disabled provider's URL rules are checked; it stays off and is not asked.
Direct URL takes every HTTP(S) link on ports 80 and 443, so while it is off
such a link that no other provider knows names `direct-url`. Every
`provider_disabled` answer of this API carries `provider_id`.

A task is a row in `source_tasks` that Core writes ([../DATABASE.md](../DATABASE.md))
and a job:

| Kind | Job | Started by |
| --- | --- | --- |
| `url` | `sources.lookup` | `POST /lookups`, kind `url`: the item behind a URL |
| `search` | `sources.lookup` | `POST /lookups`, kind `search`: one page of results (at most 100 items) |
| `test` | `sources.lookup` | `POST /providers/{id}/test` |
| `refresh` | `sources.refresh` | `POST /providers/{id}/refresh` |

A lookup has one attempt and a two-minute time limit; ask again after a
failure. Lookups go before downloads in the queue (priority 50, refreshes
10, downloads 0), so running downloads hold them up only while every slot
of the downloader is busy.

Clients poll `GET /tasks/{id}` until `state` is `succeeded` or `failed`.
Nothing is sent as an event: the downloader cannot publish events
(security note DR-5). Found items carry `download`, whether they may be
downloaded without a rights basis and why (not) (`reason`, a
`DownloadReason`). A failed task carries only an error code (`error.code`,
for example `item_unavailable`, `provider_not_ready`, `timeout`,
`result_invalid`), never a message from the downloader, which can carry
paths and URLs (S9-7). For `item_unavailable`, `error.reason` says why:
`private`, `members_only`, `age_restricted`, `sign_in_required` (the
operator wants a login, for example YouTube's bot check),
`geo_blocked`, `removed`, `not_yet_available` or `unsupported`. Core
shows only these codes; anything else the downloader recorded, and the
reason of every other error, is `null`.

Limits (S9-6), counted from `source_tasks`, never from the jobs (S9-1):

- At most 5 unfinished lookups per user and 20 in all (429
  `too_many_lookups`). A lookup counts as unfinished for at most three
  minutes, whatever its job says.
- One film-list refresh per provider at a time, and at most one start
  every 10 minutes (409 `refresh_too_soon`, `Retry-After`).
- URLs at most 2048 characters, search texts at most 200. Neither URLs nor
  search texts are logged.

**Results are untrusted (S9-2).** The downloader's database role may change
any column of a `sources` job, so Core checks a result before it shows it:
its size in the database first (at most 512 KiB), then strict parsing
against the result model (no unknown fields, no type coercion, limited
lengths and item count), then every item again as a `RemoteItem` (only
`http`/`https` links without credentials, time zones required). Control
characters, direction overrides and isolates are removed from titles,
names and descriptions; an external id that contains any is refused. A
result that fails any check is not shown in part: the task reads as
failed with `result_too_large` or `result_invalid`. Items carry no links
and no thumbnails: clients must not load remote images, which would tell
the provider the administrator's address.

## 4. Downloads

`POST /downloads` takes a finished URL lookup or search of yours (an
administrator may use anyone's), at most one hour old by Core's record, and
the `external_id` of one of its items (S9-1):

```json
{
  "task_id": "01938a52-7d39-7759-b8ad-956cdfc5cf9d",
  "external_id": "https://videos.example.com/films/Heat%20(1995).mp4",
  "destination": "/srv/framehall/media/Downloads",
  "priority": "normal",
  "rights_basis": "rights_holder",
  "options": {"quality": "hd"},
  "filename_template": "{title}"
}
```

The provider comes from the lookup, never from the request. Otherwise 409
`lookup_not_usable` with `reason`: `not_finished`, `failed`,
`not_an_item_lookup`, `expired` or `item_not_in_lookup`; another user's
lookup is 404 `task_not_found`. Core then checks the destination (the
downloads folder, or a configured import root that is exactly a library's
root, [DOWNLOADS.md](DOWNLOADS.md) section 10), decides the download
permission again ([PROVIDERS.md](PROVIDERS.md); 422 `download_not_permitted`
with `reason`, for example `rights_basis_required` or
`private_copy_not_confirmed`) and renders the file name; the downloader
decides again before every attempt. A rights basis is recorded with your
user name and the time.

Pause keeps the partial files; cancel deletes them; retry tries a failed or
cancelled download again, or a scheduled retry now. An action the state
does not allow is 409 `invalid_download_state`; the same item into the same
destination while one is unfinished is 409 `download_exists`.

Downloads report progress in `bytes_done` and `bytes_total`; poll
`GET /downloads?state=running` while any runs. A download that a
subscription created has its `subscription_id` (until the subscription is
removed). Two MediathekView downloads that the downloader joined into one file
(German and original version, [LANGUAGE_VERSIONS.md](LANGUAGE_VERSIONS.md))
have each other's id in `joined_with_id` and the same `relative_path`;
otherwise it is `null`.

## 5. Provider settings and the private-copy confirmation

`PUT /providers/{id}/config` replaces the settings; left-out settings get
their default, left-out secret settings keep their stored value. No
built-in provider has secret settings today; a provider that has them
cannot store them until secrets are encrypted at rest (409
`secret_storage_unavailable`, security review finding 3). Invalid settings
are 422 `invalid_provider_config` with `config_errors`
(`[{"field", "message"}]`).

The private-copy confirmation (MediathekView: copies of ARD, ZDF, ARTE and
3sat programmes, owner decision on PROVIDERS.md Q3) is not a setting:
`PUT /providers/{id}/config` refuses `private_copy_confirmed_by` and
`private_copy_confirmed_at`, and keeps the stored confirmation while
`server_country` stays the same. Changing `server_country` drops it,
because it was given for that country. `POST /providers/{id}/private-copy` needs
`server_country` in the settings and records the caller's user name and
the database time; `DELETE` withdraws it. Downloads that rely on it are
refused from their next attempt. The downloader's database role can only
read provider settings, so it cannot confirm for itself.

## 6. Subscriptions

A subscription watches a playlist, a channel or a saved search and creates
downloads by its rules; design and limits in
[SUBSCRIPTIONS.md](SUBSCRIPTIONS.md). Administrators see every
subscription, anyone else with the permission only their own; another
user's subscription is 404 `subscription_not_found`.

```json
{
  "provider_id": "youtube",
  "kind": "playlist",
  "url": "https://www.youtube.com/playlist?list=PLsubscriptionTest01",
  "name": "Lectures",
  "import_mode": "new",
  "since": "2026-12-01",
  "item_order": "oldest_first",
  "interval_minutes": 360,
  "destination": "/srv/framehall/media/Downloads",
  "filename_template": "{index:02} {title}",
  "rights_basis": "written_permission"
}
```

`kind` is `playlist` or `channel` with a `url`, or `search` with a `query`
(as for lookups). `import_mode` is `all`, `new` (with `since`), `future` or
`selected`; `item_order` is `listing`, `oldest_first` or `newest_first`.
Core checks the URL with the providers' URL rules (422 `url_rejected`,
`no_provider_for_url`, `url_of_another_provider`, or `wrong_kind_of_url`
when a playlist subscription is given a video or channel link), the
provider (409 `capability_not_supported`, `provider_disabled`), and the
destination, options and file name template as for a download. A rights
basis is recorded with your user name and the time, on creation and
whenever a `PATCH` gives `rights_basis` (`null` removes it). At most 200
subscriptions (409 `too_many_subscriptions`).

The answer carries the rules, `rights_recorded_by` and
`rights_recorded_at`, `enabled` and `paused_reason` (`owner_lost`: the
owner's account was disabled or lost the permission; a `PATCH` with
`"enabled": true` resumes it), `checks`, `last_checked_at`,
`next_check_at`, `last_error` (an error code of the last check or batch of
downloads, such as `result_invalid`, `check_lost` or
`destination_no_library`), `checking` and `items`, the number of
items in each state.

Items (`GET /subscriptions/{id}/items`) carry their `external_id`, title,
publication time, position, `listed`, `state` (`seen`, `wanted`,
`unavailable`, `queued`, `skipped`), `skip_reason`, `detail`, `picked` and
`download_id`, and no link: clients load nothing from the provider.
`select` downloads an item whatever the rules say (also a skipped one);
`skip` skips it. An item that already has a download keeps it.

## 7. Not done yet

- Local directories as subscriptions; automation rules (WP-S7).
- Progress events: the downloader cannot publish, so clients poll.
- Links to the operator's page and artwork fetched by the downloader
  through the gateway.
- The administrator's network settings (`NetworkRules`) as server settings
  (with WP-B7).
- Removing finished downloads and old tasks from the history.
