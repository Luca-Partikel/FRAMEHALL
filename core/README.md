# FRAMEHALL Core

Python server and worker of FRAMEHALL (package `framehall`). Architecture:
[`docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md); stack: [ADR-0004](../docs/adr/0004-backend-stack.md).

## Status

Foundation skeleton plus the database foundation (WP-B1), authentication
(WP-B2), user administration (WP-B3), profiles (WP-B4), the job framework
(WP-B5) and live events (WP-B6). It contains:

- settings from `FRAMEHALL_*` environment variables (with `*_FILE` variants for secrets)
- structured JSON logging with redaction of sensitive fields
- the FastAPI application factory with request ids and RFC 9457 problem-details errors
- `GET /health/live`, `GET /health/ready` (PostgreSQL, Redis, schema version)
- `GET /api/v1/system/info` and the OpenAPI document at `/api/v1/openapi.json`
- the async database layer, UUIDv7 ids, naming conventions and the first Alembic
  migration: `server_instance`, `users`, `profiles`, `auth_sessions`,
  `audit_events` (schema in [`docs/DATABASE.md`](../docs/DATABASE.md)), plus
  `record_audit_event()` for writing audit records
- the CLI: `framehall serve | worker | migrate | check-config | setup-token | users reset-password | openapi`
- first-run setup with a one-time setup token, login, refresh token rotation
  with reuse detection, logout and session management for bearer (apps) and
  cookie + CSRF (browser) clients, Argon2id hashing and Redis rate limits
  (WP-B2, endpoints in [`docs/API.md`](../docs/API.md))
- user administration with roles and permissions, password change,
  temporary passwords, re-authentication for sensitive operations and the
  account recovery command (WP-B3)
- profiles with PINs, profile selection per session, child profiles and the
  content restriction helper every content query uses (WP-B4)
- the persistent job framework (WP-B5): `jobs` and `job_events` tables,
  `framehall.jobs` (typed job types, scheduling, cancel, pause, resume,
  progress) and the worker with leases, retries and per-queue concurrency
- the OpenAPI document checked in as [`openapi.json`](openapi.json) and
  kept current by a test (WP-B8)
- live events (WP-B6): a Redis event bus, `publish_after_commit()` for
  modules, and the `/api/v1/events` WebSocket with first-message
  authentication, one-time tickets for browsers and a server-side audience
  for every event (protocol and event types in [`docs/API.md`](../docs/API.md))
- a test suite that runs against real PostgreSQL and Redis

It does **not** yet contain job endpoints or any media
functionality. Those are the Backend, Media Engine and Source
Manager work packages in [`docs/TASKS.md`](../docs/TASKS.md).

## Development setup

Requirements: Python 3.13, [uv](https://docs.astral.sh/uv/), Docker (for the
development services) or a local PostgreSQL 16+ and Redis/Valkey.

```sh
docker compose -f ../deploy/compose.dev.yaml up -d   # PostgreSQL 17 + Valkey 8 on localhost
uv sync                                              # create .venv from uv.lock

export FRAMEHALL_DATABASE_URL=postgresql+asyncpg://framehall:framehall@127.0.0.1:5432/framehall
export FRAMEHALL_LOG_FORMAT=console
uv run framehall migrate
uv run framehall serve --port 8080                   # API docs: http://127.0.0.1:8080/api/docs
```

## Checks

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
uv run framehall openapi --output openapi.json   # after any API change
```

The tests create throwaway databases (the role in
`FRAMEHALL_TEST_DATABASE_URL` needs `CREATEDB`): one migrated database per test
session, rolled back after each test that uses `db_session`, and an empty one
for each migration test. They use Redis database 15. Jobs in the tests run
as their queue's restricted database role (`SET ROLE`), and some tests give
those roles a login: the test role must be a superuser, as the `framehall`
user of `compose.dev.yaml` is. Since PostgreSQL 16 a role with only
`CREATEROLE` may not `SET ROLE` to the roles it created.

| Variable | Default |
| --- | --- |
| `FRAMEHALL_TEST_DATABASE_URL` | `postgresql+asyncpg://framehall:framehall@127.0.0.1:5432/framehall` |
| `FRAMEHALL_TEST_REDIS_URL` | `redis://127.0.0.1:6379/15` |
| `FRAMEHALL_TEST_REQUIRE_LANDLOCK` | unset: profile picture tests are skipped on a kernel without Landlock; `1` (CI) fails them |

## Migrations

```sh
uv run alembic revision --autogenerate -m "describe the change"
uv run alembic upgrade head
uv run alembic downgrade -1
```

Review every generated revision by hand (server defaults, check constraints,
downgrade). Write enumerations as `sa.String` plus a named check constraint.
New model modules are listed in `src/framehall/db/registry.py`.
`tests/test_migrations.py` fails when the models and the migrations disagree.

Keep exactly one head: before merging, rebase on `main` and point the new
revision's `down_revision` at the current head. `tests/test_migrations.py`
fails on multiple heads. Deployments run `framehall migrate`, which holds a
PostgreSQL advisory lock so concurrent starts do not race.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `FRAMEHALL_DATABASE_URL` | required | PostgreSQL URL (`postgresql+asyncpg://...`) |
| `FRAMEHALL_DATABASE_URL_FILE` | – | File containing the database URL (instead of the variable above) |
| `FRAMEHALL_REDIS_URL` | `redis://127.0.0.1:6379/0` | Redis/Valkey URL |
| `FRAMEHALL_REDIS_URL_FILE` | – | File containing the Redis URL |
| `FRAMEHALL_DOWNLOADER_DB_PASSWORD_FILE` | – | File with the password `framehall migrate` gives the downloader's database role `framehall_downloader` (16 to 512 printable ASCII characters, no spaces); unset, the role cannot log in. Or `FRAMEHALL_DOWNLOADER_DB_PASSWORD` |
| `FRAMEHALL_WORKER_DB_PASSWORD_FILE` | – | The same for the media worker's role `framehall_worker`. Or `FRAMEHALL_WORKER_DB_PASSWORD` |
| `FRAMEHALL_TRANSCODER_DB_PASSWORD_FILE` | – | The same for the transcoder's role `framehall_transcoder`. Or `FRAMEHALL_TRANSCODER_DB_PASSWORD` |
| `FRAMEHALL_METADATA_DB_PASSWORD_FILE` | – | The same for the metadata worker's role `framehall_metadata`. Or `FRAMEHALL_METADATA_DB_PASSWORD` |
| `FRAMEHALL_SUBSCRIPTIONS_DB_PASSWORD_FILE` | – | The same for the subscription cycle's role `framehall_subscriptions`. Or `FRAMEHALL_SUBSCRIPTIONS_DB_PASSWORD` |
| `FRAMEHALL_ENVIRONMENT` | `development` | `development`, `test` or `production` |
| `FRAMEHALL_API_DOCS` | on, off in production | `true` serves the interactive API documentation at `/api/docs`. Its page loads Swagger UI from a public CDN, so keep it off on servers where administrators use the Studio. `/api/v1/openapi.json` is always served |
| `FRAMEHALL_STUDIO_DIR` | – | The built Studio; Core serves it from `/` (the server image sets it for the `core` service). Unset, Core serves only `/api` and `/health` |
| `FRAMEHALL_DATA_DIR` | `/srv/framehall` | Root of FRAMEHALL data |
| `FRAMEHALL_CONFIG_DIR` | `/srv/framehall/config` | Configuration directory |
| `FRAMEHALL_SERVER_NAME` | `FRAMEHALL` | Name shown to clients |
| `FRAMEHALL_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `FRAMEHALL_LOG_FORMAT` | `json` | `json` or `console` |
| `FRAMEHALL_TRUSTED_PROXIES` | empty | Comma-separated IP addresses or networks (`10.0.0.2`, `172.16.0.0/12`) of reverse proxies whose `X-Forwarded-*` headers are trusted. `*` trusts every client and, like `0.0.0.0/0` and `::/0`, is refused in production; anything else that is not an address or network is refused at startup |
| `FRAMEHALL_SESSION_MAX_AGE_WEB_DAYS` | `90` | Absolute lifetime of browser sessions in days (1–3650), however often they refresh |
| `FRAMEHALL_SESSION_MAX_AGE_APP_DAYS` | `365` | Absolute lifetime of app sessions (iOS, iPadOS, tvOS, other) in days |
| `FRAMEHALL_COOKIE_SECURE` | `always` in production, else `auto` | `Secure` flag of session cookies: `always`, `auto` (when the request used HTTPS) or `never`. In production, `auto` or `never` is the explicit opt-in to browser sessions over plain HTTP and logs a warning at every start |
| `FRAMEHALL_WORKER_QUEUES` | `default=2,media=1,transcode=1,metadata=1` | Queues of `framehall worker` with how many of their jobs run at once. `sources` (downloads, 2 at a time when named without `=n`) is never a default: only the downloader service, with its own database role, Valkey user and egress gateway, should serve it |
| `FRAMEHALL_JOB_LEASE_SECONDS` | `60` | Lease of a running job (10–3600); renewed every third of it |
| `FRAMEHALL_JOB_POLL_SECONDS` | `5` | How often an idle worker looks for jobs when no wake-up arrives |
| `FRAMEHALL_JOB_RETENTION_DAYS` | `30` | Finished jobs are deleted after this many days |
| `FRAMEHALL_WORKER_HEALTH_FILE` | `/tmp/framehall-worker.health` | Where `framehall worker` reports for `framehall worker --check`; keep it in the container's own `/tmp`, not on a shared volume |
| `FRAMEHALL_WORKER_SHUTDOWN_GRACE_SECONDS` | `30` | On SIGTERM, how long running jobs may finish before they are returned to the queue |
| `FRAMEHALL_EVENTS_REVALIDATE_SECONDS` | `60` | How often an open event socket reads its session, role and profile again, also without an event (up to 3600) |
| `FRAMEHALL_MEDIA_ROOTS` | `/srv/framehall/media` | Comma-separated absolute folders that libraries may use (at most 64). Library roots must lie inside one of them after resolving symbolic links. A folder that contains or lies inside FRAMEHALL's own data folders is ignored with a warning. Mount them read-only |
| `FRAMEHALL_METADATA_PROVIDERS` | `tmdb,tvmaze` | Metadata providers asked for titles, artwork and people, in this order (comma-separated: `tmdb`, `tvmaze`); empty turns matching off. TMDB is used only with a key; TVmaze has shows only and needs none. The worker running the `metadata` queue contacts them, and Core for search lookups (`FRAMEHALL_SEARCH_LOOKUPS`) |
| `FRAMEHALL_TMDB_API_KEY_FILE` | – | File with a TMDB API key (32 hex characters) or API read access token; never logged or shown. An empty file means no key. Or `FRAMEHALL_TMDB_API_KEY` |
| `FRAMEHALL_METADATA_LANGUAGE` | `en` | Language of titles, overviews and posters (`de` or `de-DE`) |
| `FRAMEHALL_SEARCH_LOOKUPS` | `true` | Search looks a title it cannot find up at the first metadata provider (only the typed text is sent, only when the client asks with `suggest=true`, at most 20 per account and 30 per server a minute, cached for a day) and suggests similar titles of the library; `false` keeps searches on the server (suggestions by spelling only). Core itself contacts the provider for these lookups |
| `FRAMEHALL_METADATA_COUNTRY` | `US` | Country whose certification becomes the age rating (`DE`: FSK) |

Artwork and photos are stored under `$FRAMEHALL_DATA_DIR/metadata/artwork/`
(about 0.5 MB per movie or show, plus episode stills): the worker running
the `metadata` queue writes there, Core reads it.

## First run

On a fresh database the API writes a one-time setup token to
`$FRAMEHALL_CONFIG_DIR/setup-token` (mode 0600) and logs where it is; the
token itself never appears in the log. The setup wizard (or
`POST /api/v1/setup`) uses it to create the first SUPERADMIN; the token is
then deleted. `uv run framehall setup-token` prints a new token while setup is
still open.

`uv run framehall check-config` prints the effective settings with
credentials masked.

The first profile PIN creates `$FRAMEHALL_CONFIG_DIR/pin-pepper` (mode
0600), a random server secret that PIN hashes depend on. Back it up with the
configuration: without it every PIN stops working (profiles stay usable once
a new PIN is set). A pepper file that is not exactly 32 hex-encoded bytes is
refused, and one readable by others is set back to 0600.

## Account recovery

When nobody who could reset a password can sign in, run on the server host
(in the container with Docker):

```sh
uv run framehall users reset-password <username> [--enable]
```

It prints a temporary password once, signs out every session of the account
and writes an audit event; the owner must choose a new password at the next
sign-in. `--enable` also enables a disabled account. Access to the host is
the authorisation, so keep shell access to the server restricted.

## Background jobs

`framehall worker` runs background jobs ([ADR-0005](../docs/adr/0005-job-system.md));
the API process only schedules them. Run one or more workers next to the API:

```sh
uv run framehall worker                          # queues from FRAMEHALL_WORKER_QUEUES
uv run framehall worker --queues transcode=1     # only transcodes, one at a time
uv run framehall worker --burst                  # exit when no job is ready
uv run framehall worker --check                  # health check (exit 0 = healthy)
```

`--check` connects to nothing: after every pass of its loop (at most once a
second) the worker rewrites `FRAMEHALL_WORKER_HEALTH_FILE`, and the check
reads it. Healthy means a report younger than `--max-age` (default 60 s, or
four poll intervals) from a worker that reaches its database. Container
health checks of every worker, the downloader included, can use it.

A worker stops on SIGTERM or SIGINT: it waits for running jobs up to the
shutdown grace and returns the rest to the queue without using an attempt.
If a worker dies, its jobs are retried by another worker once their lease
expires.

Declaring work in a module:

```python
class ScanPayload(BaseModel):
    library_id: uuid.UUID


SCAN = JobType("library.scan", ScanPayload, queue="default", max_attempts=3)


@SCAN.handler
async def scan(payload: ScanPayload, context: JobContext) -> None:
    await context.report_progress(1, 10, "reading the folder")


# in a service function, after checking permissions:
await enqueue(db, SCAN, ScanPayload(library_id=library.id), idempotency_key=str(library.id))
await db.commit()
await wake_workers(db, redis)
```

List the module in `JOB_MODULES` (`src/framehall/jobs/registry.py`). Handlers
must be idempotent (a job may run again after a crash), must not block the
event loop (use `asyncio.to_thread` or a subprocess), and re-validate paths
and URLs from the payload. Raise `PermanentJobError` for failures a retry
cannot fix and `JobError` for others whose message users may see. The job
keeps the `code` and `message` of a `JobError`, `PermanentJobError`, `AppError`
or `SourceError`; any other exception is stored as `internal_error` without
its text, which only the server log keeps. The messages of these classes,
and of every new `AppError` or `SourceError` subclass, become visible on the
job, so they must never contain secrets, URLs or server paths.

## Live events

Modules announce changes on the `/api/v1/events` WebSocket
([`docs/API.md`](../docs/API.md#events-websocket)) through the session that
makes them. The event goes out only when that session commits; a rollback
drops it:

```python
from framehall.events import Audience, Event, publish_after_commit

publish_after_commit(
    db,
    Event("library.item.added", {"item_id": item.id}, Audience.for_content(item.age_rating)),
)
await db.commit()
```

Every event names its audience: `Audience.for_users(...)`,
`Audience.for_sessions(...)`, `Audience.with_permission(permission)` (never
while a child profile is active) or `Audience.for_content(age_rating)`
(follows the active profile's restriction). Event data is visible to
everyone in the audience, so it carries ids and short codes, never secrets,
paths or text another audience may not see; clients load details through the
API. Name new types in `src/framehall/events/types.py` and document them in
`docs/API.md`.

Sessions of the API process publish through Redis pub/sub on a channel per
Redis database. Job processes may not publish there (Security CONT-06): a
job's session turns its events into small hints on
`framehall:hints:<queue>:<db>` that carry only ids, and Core's event hub
reads those rows itself and builds each event and its audience
(`framehall.events.hints`). A queue may hint only the kinds its jobs change:

| Queue | Hint kinds (events) |
| --- | --- |
| `default` | `jobs` (`jobs.changed`) |
| `media` | `jobs`, `library` (`library.updated`), `items` (`items.changed`) |
| `metadata` | `jobs`, `items` |
| `transcode` | `jobs`, `downloads` (`download.updated`), `playback_sessions` (`playback.session.ended`) |
| `copies` | `jobs`, `downloads` |

A job announces the jobs it queues on another queue on its own queue's
channel too: a scan's `library.metadata` jobs on `media`, the subscription
cycle's `sources.monitor`, `sources.download` and `sources.tick` jobs on
`default`. Core accepts there only these types (the same list as the roles'
row rules in [`docs/DATABASE.md`](../docs/DATABASE.md#database-roles)), and a
worker sends nothing else Core would refuse.

Core subscribes to exactly these channels and refuses a hint over 16 KiB,
with unknown keys, ids that are not UUIDs or more than 200 ids; it keeps at
most 2000 pending ids per kind and logs `hints_dropped` once a minute when
it drops more. Events of other types, of the downloader's `sources` queue
and of most commands are dropped; sockets still notice changes at their next
revalidation.
