# FRAMEHALL end-to-end tests

Black-box tests of a running FRAMEHALL stack (WP-Q2). They use only what a
client or an operator can see: the `framehall` command line, HTTP, and the
process output. They never import the `framehall` package. Test levels and
rules: [docs/testing/TEST_STRATEGY.md](../docs/testing/TEST_STRATEGY.md).

## Status

Partially implemented. The harness and the smoke checks against the Core
skeleton work; the Phase 1 flow (setup token, first administrator, login,
users, profiles, events) is added once Backend WP-B2 to WP-B6 exist. The
stack is Core started from source; the Compose stack replaces it after
Installer/DevOps WP-I3.

| File | Checks |
| --- | --- |
| `tests/test_api_contract.py` | Liveness, readiness of every dependency, server identification, request ids and no server banner, OpenAPI routes only under `/api/v1` and `/health`, problem details for unknown routes |
| `tests/test_server_process.py` | `framehall migrate` on an empty database, JSON logs, no database credential in any output, clean stop on SIGTERM |
| `tests/test_harness.py` | The harness configuration and helpers |

## Modes

**Managed (default).** The harness creates a throwaway PostgreSQL role (with
a random password) and database, runs `framehall migrate`, starts
`framehall serve` on a free local port, runs the tests, stops the server with
SIGTERM and drops the database and role.

**External.** With `FRAMEHALL_E2E_BASE_URL` set, the tests run against a
stack that is already running, for example a Compose deployment or a test VM.
Tests that need the server process are skipped with the reason
"external stack". Use a disposable stack: later flows create users and data.

## Running

Requirements: Python 3.13, [uv](https://docs.astral.sh/uv/), PostgreSQL 16+
and Redis 7+ or Valkey 8 (for example `deploy/compose.dev.yaml`).

```sh
(cd core && uv sync --locked)          # the server under test
cd e2e
uv sync --locked
uv run ruff check . && uv run ruff format --check . && uv run mypy
uv run pytest
```

| Variable | Default | Meaning |
| --- | --- | --- |
| `FRAMEHALL_E2E_DATABASE_URL` | `postgresql://framehall:framehall@127.0.0.1:5432/framehall` | Administrative connection; the role needs `CREATEDB` and `CREATEROLE` |
| `FRAMEHALL_E2E_REDIS_URL` | `redis://127.0.0.1:6379/14` | Redis database for the stack (Core's own tests use 15) |
| `FRAMEHALL_E2E_CORE_BIN` | `core/.venv/bin/framehall` | The `framehall` executable to test |
| `FRAMEHALL_E2E_STARTUP_TIMEOUT` | `30` | Seconds to wait for `/health/live` |
| `FRAMEHALL_E2E_BASE_URL` | unset | Test an already running stack instead (external mode) |

The harness removes inherited `FRAMEHALL_*` variables before it starts Core,
so a developer's own settings never leak into a run.

## Writing flows

- One file per journey (`test_setup_and_login.py`, later
  `test_library_import.py`), named after what the user achieves.
- Create the data a flow needs through the API, with unique names
  (`secrets.token_hex`), so flows do not depend on each other.
- Wait for asynchronous results (jobs, events) with a deadline, never with a
  fixed `sleep`.
- Behaviour that a Core test can show stays in `core/tests/`; a flow here
  covers the path through several modules once.
