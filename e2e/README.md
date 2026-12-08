# FRAMEHALL end-to-end tests

Black-box tests of a running FRAMEHALL stack (WP-Q2). They use only what a
client or an operator can see: the `framehall` command line, HTTP, and the
process output. They never import the `framehall` package. Test levels and
rules: [docs/testing/TEST_STRATEGY.md](../docs/testing/TEST_STRATEGY.md).

## Status

Implemented for Phase 1: the flow of WP-Q2 (setup token, first
administrator, sign-in, accounts, profiles, events) runs against the real
server process. The stack is Core started from source; the Compose stack
can be tested in external mode. Library, playback and source flows follow
their milestones (M2 to M4).

| File | Checks |
| --- | --- |
| `tests/test_first_run_setup.py` | The setup token from the 0600 file in the configuration directory, a wrong token refused, the first SUPERADMIN and its profile created exactly once, the token file removed |
| `tests/test_accounts.py` | Temporary password replaced at the first sign-in; the same answer for a wrong password and an unknown account; the session list shows the address the proxy reported; USER and ADMIN boundaries; disabling an account ends its sessions and closes its event socket |
| `tests/test_profiles.py` | PIN rules, PIN-protected selection with `profiles.changed` and `profile.selected` events; child profiles set only by administrators and limiting the session |
| `tests/test_sessions_and_events.py` | Refresh rotation, the race answer `409 refresh_token_rotated`, reuse of an old refresh token ending the session and closing its socket; socket authentication errors; browser sign-in with cookie flags, CSRF, one-time tickets, cross-site handshakes refused, sign-out closing the socket |
| `tests/test_api_contract.py` | Liveness, readiness of every dependency, server identification, request ids and no server banner, OpenAPI routes only under `/api/v1` and `/health`, problem details for unknown routes |
| `tests/test_server_process.py` | `framehall migrate` on an empty database, JSON logs, no database password, setup token, password or token of the run in any output, clean stop on SIGTERM |
| `tests/test_harness.py` | The harness configuration and helpers |

## Modes

**Managed (default).** The harness creates a throwaway PostgreSQL role (with
a random password) and database, runs `framehall migrate`, starts
`framehall serve` on a free local port, runs the tests, stops the server with
SIGTERM and drops the database and role. The server runs with
`FRAMEHALL_ENVIRONMENT=production` and trusts the harness on 127.0.0.1 as its
reverse proxy: every simulated device sends its own `X-Forwarded-For`
address from 198.18.0.0/15 (a range that is never routed), so rate limits
per client address never carry over from one test to another. Browser
sign-in uses no forwarded address, because cookies over plain HTTP are
accepted only from the loopback address.

**External.** With `FRAMEHALL_E2E_BASE_URL` set, the tests run against a
stack that is already running, for example a Compose deployment or a test VM.
Tests that need the server process are skipped with the reason
"external stack". The Phase 1 flows need a stack that was never set up and
its setup token in `FRAMEHALL_E2E_SETUP_TOKEN`; without it they are skipped.
Use a disposable stack: the flows create accounts and data. Such a stack
usually does not trust the test machine as its proxy, so every flow counts
against one client address (a run stays below the limits) and the check of
the proxy-reported address is skipped.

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
| `FRAMEHALL_E2E_SETUP_TOKEN` | unset | External mode: the setup token of the fresh stack |

The harness removes inherited `FRAMEHALL_*` variables before it starts Core,
so a developer's own settings never leak into a run.

## Writing flows

- One file per journey (`test_setup_and_login.py`, later
  `test_library_import.py`), named after what the user achieves.
- Create the data a flow needs through the API, with unique names
  (`secrets.token_hex`), so flows do not depend on each other.
- Wait for asynchronous results (jobs, events) with a deadline, never with a
  fixed `sleep`: `EventSocket.wait_for()` and `wait_closed()` do that.
- Use a new `Device` for each simulated client, and `create_account()` for an
  account that has replaced its temporary password; add every password and
  token a flow uses to `stack.secrets`, so the leak check covers it.
- Behaviour that a Core test can show stays in `core/tests/`; a flow here
  covers the path through several modules once.
