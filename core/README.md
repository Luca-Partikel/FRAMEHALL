# FRAMEHALL Core

Python server and worker of FRAMEHALL (package `framehall`). Architecture:
[`docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md); stack: [ADR-0004](../docs/adr/0004-backend-stack.md).

## Status

Foundation skeleton plus the database foundation (WP-B1), authentication
(WP-B2) and user administration (WP-B3). It contains:

- settings from `FRAMEHALL_*` environment variables (with `*_FILE` variants for secrets)
- structured JSON logging with redaction of sensitive fields
- the FastAPI application factory with request ids and RFC 9457 problem-details errors
- `GET /health/live`, `GET /health/ready` (PostgreSQL, Redis, schema version)
- `GET /api/v1/system/info` and the OpenAPI document at `/api/v1/openapi.json`
- the async database layer, UUIDv7 ids, naming conventions and the first Alembic
  migration: `server_instance`, `users`, `profiles`, `auth_sessions`,
  `audit_events` (schema in [`docs/DATABASE.md`](../docs/DATABASE.md)), plus
  `record_audit_event()` for writing audit records
- the CLI: `framehall serve | migrate | check-config | setup-token | users reset-password`
- first-run setup with a one-time setup token, login, refresh token rotation
  with reuse detection, logout and session management for bearer (apps) and
  cookie + CSRF (browser) clients, Argon2id hashing and Redis rate limits
  (WP-B2, endpoints in [`docs/API.md`](../docs/API.md))
- user administration with roles and permissions, password change,
  temporary passwords, re-authentication for sensitive operations and the
  account recovery command (WP-B3)
- a test suite that runs against real PostgreSQL and Redis

It does **not** yet contain profile endpoints, jobs, events or any media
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
uv run framehall serve --port 8080                   # http://127.0.0.1:8080/api/docs
```

## Checks

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

The tests create throwaway databases (the role in
`FRAMEHALL_TEST_DATABASE_URL` needs `CREATEDB`): one migrated database per test
session, rolled back after each test that uses `db_session`, and an empty one
for each migration test. They use Redis database 15.

| Variable | Default |
| --- | --- |
| `FRAMEHALL_TEST_DATABASE_URL` | `postgresql+asyncpg://framehall:framehall@127.0.0.1:5432/framehall` |
| `FRAMEHALL_TEST_REDIS_URL` | `redis://127.0.0.1:6379/15` |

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
| `FRAMEHALL_ENVIRONMENT` | `development` | `development`, `test` or `production` |
| `FRAMEHALL_DATA_DIR` | `/srv/framehall` | Root of FRAMEHALL data |
| `FRAMEHALL_CONFIG_DIR` | `/srv/framehall/config` | Configuration directory |
| `FRAMEHALL_SERVER_NAME` | `FRAMEHALL` | Name shown to clients |
| `FRAMEHALL_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `FRAMEHALL_LOG_FORMAT` | `json` | `json` or `console` |
| `FRAMEHALL_TRUSTED_PROXIES` | empty | Comma-separated IP addresses or networks (`10.0.0.2`, `172.16.0.0/12`) of reverse proxies whose `X-Forwarded-*` headers are trusted. `*` trusts every client and, like `0.0.0.0/0` and `::/0`, is refused in production; anything else that is not an address or network is refused at startup |
| `FRAMEHALL_SESSION_MAX_AGE_WEB_DAYS` | `90` | Absolute lifetime of browser sessions in days (1–3650), however often they refresh |
| `FRAMEHALL_SESSION_MAX_AGE_APP_DAYS` | `365` | Absolute lifetime of app sessions (iOS, iPadOS, tvOS, other) in days |
| `FRAMEHALL_COOKIE_SECURE` | `always` in production, else `auto` | `Secure` flag of session cookies: `always`, `auto` (when the request used HTTPS) or `never`. In production, `auto` or `never` is the explicit opt-in to browser sessions over plain HTTP and logs a warning at every start |

## First run

On a fresh database the API writes a one-time setup token to
`$FRAMEHALL_CONFIG_DIR/setup-token` (mode 0600) and logs where it is; the
token itself never appears in the log. The setup wizard (or
`POST /api/v1/setup`) uses it to create the first SUPERADMIN; the token is
then deleted. `uv run framehall setup-token` prints a new token while setup is
still open.

`uv run framehall check-config` prints the effective settings with
credentials masked.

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
