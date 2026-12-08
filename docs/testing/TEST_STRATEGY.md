# FRAMEHALL test strategy

- Status: proposed (WP-Q1), reviewed by the CTO before merge
- Date: 2026-12-08
- Owner: QA; applies to every workstream
- Related: [TASKS.md](../TASKS.md), [ADR-0004](../adr/0004-backend-stack.md),
  [ADR-0008](../adr/0008-frontend-stack.md), [ADR-0009](../adr/0009-media-engine.md),
  [ADR-0010](../adr/0010-source-manager.md), [ADR-0011](../adr/0011-installer.md),
  [ADR-0012](../adr/0012-apple-applications.md),
  [test review checklist](TEST_REVIEW_CHECKLIST.md)

This document says which tests FRAMEHALL needs, where they run, what data
they may use and what has to be green before a change reaches `main`. It
describes targets; section 2 records what exists today. Changes to this
strategy go through a pull request that touches `docs/testing/`.

## 1. Principles

1. **A test proves behaviour.** A test is only useful if it fails when the
   behaviour it covers breaks. Tests without meaningful assertions, or tests
   that re-implement the code they check, are not counted.
2. **Real dependencies where behaviour depends on them.** PostgreSQL,
   Redis/Valkey, FFmpeg/FFprobe and the filesystem are used for real
   ([ADR-0004](../adr/0004-backend-stack.md): no SQLite substitutes). Fakes
   are allowed only at external network boundaries (metadata and source
   providers) and for hardware that the test environment cannot have (GPUs).
3. **Failure paths are first-class.** Every feature is tested for its errors:
   invalid input, missing permission, unavailable dependency, timeout,
   corrupt media, interrupted job.
4. **Deterministic and isolated.** Tests do not depend on order, wall-clock
   time, shared state, the network or each other. A test that sometimes
   fails is a bug (section 8).
5. **Fast by default.** The suites a developer runs before every commit
   stay under a few minutes; slow and hardware-bound suites run in dedicated
   jobs.
6. **Safe.** Tests never touch real user media, never use real credentials
   and never change a system that is not disposable (section 9).
7. **Honest results.** Reports state the exact command, environment and
   counts. Nothing is called passing that was not run.

## 2. Suites on `main` (checked 2026-12-08 at 17b2963, updated since)

| Suite | Location | Runner | Size | CI job (workflow) | Runs for |
| --- | --- | --- | --- | --- | --- |
| Repository policy and CI tooling | `tools/tests/` | `unittest` (standard library) | 51 tests | Attribution and secrets (`repo-policy.yml`) | every pull request and push |
| Core, including Media Engine, Source Manager, metadata and security tests | `core/tests/` | pytest against PostgreSQL 17, Valkey 8, FFmpeg and Landlock | 4,453 tests collected | Lint, types and tests (`ci-core.yml`) | changes in `core/`, `deploy/compose.dev.yaml` (change detection, section 7) |
| Studio units and components | `studio/src/` | Vitest, Testing Library | 234 tests in 27 files | Types, lint, unit tests and build (`ci-studio.yml`) | changes in `studio/`, `core/openapi.json` |
| Studio end-to-end and responsive | `studio/e2e/` | Playwright | 114 tests in 7 files (listed) | End-to-end and responsive checks (`ci-studio.yml`) | changes in `studio/`, `core/openapi.json` |
| Installer | `installer/tests/` | pytest | 590 tests collected | Lint, types and tests (Python matrix), Detect on (image), Install Docker on (system), Install, maintain and remove on the runner (`ci-installer.yml`) | changes in `installer/`, `deploy/` |
| Images and Compose | `deploy/`, `core/Dockerfile` | Docker, shell | – | Dockerfile, scripts and Compose files; Core image and production stack (`ci-deploy.yml`) | changes in `core/`, `deploy/`, `studio/` |
| Apple | `apple/FramehallKit/Tests/` | Swift on Linux in CI; Xcode on the owner's Mac | – | FramehallKit tests (Linux) (`ci-apple.yml`) | changes in `apple/`, `core/openapi.json`, the Studio design tokens |
| Websites (framehall.de, doc., api.) | `website/test/` | `node --test`, builds all three sites | 9 tests | Build and check the sites (`ci-website.yml`) | changes in `website/`, `docs/`, the Markdown files the documentation site renders, `core/openapi.json`, the Studio icons and brand images |
| Security scans | dependency audit, licences, secret scanning, CodeQL | – | – | `security.yml` (five jobs) | every pull request, pushes to `main`, weekly |
| End-to-end API flows | `e2e/tests/` | pytest, black box against the running server | 35 tests (21 stack, 14 harness) | API flows (`e2e.yml`) | every pull request and push; steps skip when `core/`, `e2e/` and `deploy/` are unchanged |

Results observed in this check (development container: Python 3.13.18,
Node 22.23.5, PostgreSQL 16.15, Redis 7.0.15). CI is the reference for
merging; these runs only confirm that the suites run outside CI too.

| Command | Result |
| --- | --- |
| `python3 -m unittest discover -s tools/tests` | 51 tests, OK (28 at 17b2963; the change detection added 23) |
| `npx vitest run` in `studio/` | 27 files, 234 passed |
| `uv run pytest` in `installer/` | 589 passed, 1 skipped (a test that is skipped for root, which this container is) |
| `uv run pytest` in `e2e/` | 21 passed at 17b2963; 35 with the Phase 1 flows, which are on `main` since |
| `uv run pytest tests/auth tests/users` in `core/` | 576 passed in 345 s |
| Full Core suite, Playwright, Apple | Not run here: the auth and users part alone took almost six minutes, so all 4,453 Core tests are a long run on this machine; Playwright needs a running Core and browsers; Apple needs the Swift toolchain |

**Coverage is not measured by any suite yet.** The 93 % recorded for Core
in the first version of this strategy was measured when Core had 32 tests
and says nothing about the current code. The first coverage run in CI sets
the real baseline (section 12, follow-up 1).

## 3. Test levels

### 3.1 The pyramid

| Level | Scope | Dependencies | Typical speed |
| --- | --- | --- | --- |
| Unit | One function or class, pure logic (decisions, validation, parsing, planning) | None | Milliseconds |
| Integration | A module with real PostgreSQL, Redis, FFmpeg or filesystem | Real services | Tens of milliseconds to seconds |
| API | An HTTP or WebSocket endpoint through the ASGI app, including auth dependencies | Real services | Tens of milliseconds |
| Process | Real `framehall` processes (`serve`, `migrate`, `worker`, `check-config`) | Real services | Seconds |
| End-to-end | The running stack through public interfaces only (HTTP, WebSocket, browser) | Full stack | Seconds per flow |
| Disposable system and device | Installer, updates, hardware transcoding, Apple devices | VMs, GPUs, devices | Minutes, often manual |

Most tests belong to the lower three levels. End-to-end tests cover user
journeys and the seams between modules, not every branch: a behaviour is
tested once, at the lowest level that can show it, plus one end-to-end flow
when it is part of a critical journey.

### 3.2 Per component

| Component | Unit and integration | API / process | End-to-end and beyond | Owner |
| --- | --- | --- | --- | --- |
| Repository tooling (`tools/`) | `unittest`, standard library only | The real `.githooks/` scripts run in scratch repositories | – | CTO |
| Core (`core/`) | pytest against real PostgreSQL and Redis; models and constraints, services, migrations | httpx `ASGITransport` with lifespan (`tests/conftest.py`); subprocess tests for the CLI | `e2e/` API flows | Backend |
| Media Engine (`core/src/framehall/media/`) | Table-driven playback decisions; command builders assert argument lists; FFprobe over generated fixtures; HLS output validated with FFprobe | Streaming endpoints: range requests, HLS sessions, seeking, cleanup | Hardware matrix on GPU hosts (section 4) | Media Engine |
| Source Manager (`core/src/framehall/sources/`) | Provider contract suite on recorded fixtures; URL validation and SSRF; download manager logic with an injected clock | Source Manager endpoints with authorisation | Monitoring cycle with fixtures and a simulated restart | Source Manager |
| Studio (`studio/`) | Vitest and Testing Library; API layer against mocked responses typed from `core/openapi.json`; axe checks | – | Playwright against a running Core; desktop, tablet and phone viewports; keyboard focus | Frontend |
| Installer (`installer/`) | Detection and planning library on captured fixtures (Debian 12/13, Ubuntu) | Textual snapshot tests of screens | Execution, update, repair, uninstall on disposable VMs | Installer/DevOps |
| Images and Compose (`deploy/`, `core/Dockerfile`) | – | Image builds; container reaches `/health/ready` | Stack up, readiness, restart keeps data | Installer/DevOps |
| Security | Authorisation matrix, IDOR, path traversal, token handling in `core/tests/security/` | Header and CORS tests | Dependency, secret, SAST and container scans | Security |
| Apple (`apple/`) | `FramehallKit` unit tests (API decoding against `core/openapi.json` examples, offline store) | – | UI tests on simulators; playback, offline and tvOS focus on real devices | Apple |

### 3.3 Core in detail

- **Database.** Models, constraints and services run against PostgreSQL.
  Each test session creates and drops its own database (exists). Within a
  session, tests do not rely on rows other tests created: use unique values
  (for example a UUID suffix) or a per-test transaction fixture once models
  exist (Backend WP-B1).
- **Migrations.** One head (exists), `upgrade head` and `downgrade base` on an
  empty database (exists). A migration that changes or moves data gets a test
  that seeds rows at the previous revision and checks them after the upgrade.
- **API.** Every endpoint: success, validation error (422 problem details
  with `errors`), unauthenticated (401), forbidden (403), not found (404)
  where it applies, 429 with `Retry-After` where it is rate-limited, and no
  internal details in error bodies ([ADR-0007](../adr/0007-api-conventions.md)).
- **Authorisation matrix.** One table-driven test lists every route of the
  application against every caller (anonymous, `child`, `user`, `admin`,
  `superadmin`) with the expected status. It reads the routes from the
  application, so a new route without a row fails the test. Backend
  delivers it with WP-B3; Security extends it in WP-SEC3.
- **Time.** Token expiry, refresh rotation, lease expiry, rate-limit windows
  and PIN lockout are tested with an injected clock, not with `sleep`.
- **Jobs (WP-B5).** Success, retry with backoff, idempotency key, cancellation,
  per-queue concurrency, and recovery after a worker process is killed or its
  lease expires.
- **Events (WP-B6).** Authentication by first message, delivery, audience
  filtering, and `session.revoked` closing open sockets.
- **Logging.** Tests that handle passwords, tokens or PINs assert that the
  captured log output does not contain them.

### 3.4 End-to-end suite (`e2e/`, QA)

Black-box tests that use only the public interfaces of a running stack. They
never import `framehall`. Phase 1 flow (WP-Q2): setup token → first
administrator → login → users → profiles → events. Later flows: library
import with analysis (M2), playback decision and HLS (M3), subscription import
(M4). Browser flows of Studio live in `studio/` (Frontend); `e2e/` holds the
flows that cross module boundaries. The stack under test is Core started from
source. The production Compose stack (WP-I3) can be tested in external mode;
running the CI job against it is a QA follow-up (section 12).

## 4. Environments

| Environment | Runs | Services | Notes |
| --- | --- | --- | --- |
| Developer machine | Unit, integration, API, process | `deploy/compose.dev.yaml` (PostgreSQL 17, Valkey 8) or local PostgreSQL 16+ and Redis 7+ | Report the service versions used |
| Hosted development container | Same as developer machine | Same; the Docker daemon may not be running and Docker Hub may rate-limit, so local PostgreSQL and Redis binaries are acceptable | Never destructive tests |
| CI (GitHub-hosted `ubuntu-24.04`) | Every suite that gates merging | Service containers `postgres:17`, `valkey/valkey:8` | Source of truth for merging |
| End-to-end stack | `e2e/` | Core from source now; Core image and Compose after WP-I3 | Own database and Redis database |
| Disposable VMs | Installer, updates, repair, uninstall, other destructive tests | Debian 12, Debian 13, Ubuntu 24.04 LTS; amd64 and arm64 | Created for the run, destroyed afterwards |
| GPU hosts | Hardware transcoding (QSV, VAAPI, NVENC) | Self-hosted runner or documented manual runs | GitHub-hosted runners have no GPUs |
| macOS with Xcode | Apple builds and tests | Owner's Mac (Remote Control) or a macOS runner | Real devices for playback and offline |

Version policy: CI tests the versions that the Compose files ship
(PostgreSQL 17, Valkey 8). [ADR-0004](../adr/0004-backend-stack.md) also says
Redis 7.2 and later work; that claim needs a scheduled CI job against Redis
7.2 before it is repeated in user documentation.

## 5. Test data and fixtures

1. **Ownership.** Fixtures live with the module that owns them
   (`core/tests/fixtures/media/` belongs to Media Engine). Cross-module data
   builders for end-to-end tests live in `e2e/`.
2. **Generated, not committed.** Test media is generated with FFmpeg `lavfi`
   sources at test time and cached outside the repository, keyed by the
   generator version and the FFmpeg version
   ([ADR-0009](../adr/0009-media-engine.md)). No media binaries in git, and no
   committed fixture over 100 KB without CTO approval in the pull request.
3. **Recorded provider data.** Provider tests use recorded responses
   (JSON or text) instead of the network
   ([ADR-0010](../adr/0010-source-manager.md)). Recordings are scrubbed of
   cookies, tokens, account ids and IP addresses, and record their source
   URL, date and tool version (for example the yt-dlp version). They contain
   metadata only, never third-party media.
4. **No real people, credentials or media.** Synthetic users only. Passwords,
   tokens and keys are generated at runtime (`secrets.token_urlsafe`); the
   secret check (`tools/secret_check.py`) must stay green. User media in
   tests is synthetic.
5. **Originals stay untouched.** Tests of scanning, import, analysis,
   streaming and downloads work on copies in a temporary directory and
   assert that the source files are unchanged afterwards (size, modification
   time and SHA-256).
6. **Isolation.** Files go to `tmp_path`, never to the repository, `$HOME` or
   `/srv`. Core tests use Redis database 15; the end-to-end suite uses
   database 14; nothing uses database 0. Ports are chosen by binding to
   port 0.
7. **No network.** Tests reach only localhost and the CI service containers.
   A test that needs the internet is a defect, except the explicitly marked
   tests of section 4 that run on dedicated hosts.
8. **Time and randomness.** Time-dependent code takes a clock; random input
   uses a seed that is printed when the test fails.

## 6. Coverage targets

Coverage is a floor that catches untested code, not a goal. It is measured
with coverage.py for statements and branches, including subprocesses. Lines
excluded with `# pragma: no cover` need a reason in a comment.

| Area | Target | Notes |
| --- | --- | --- |
| Core overall | 90 % | The gate fails below the target; the baseline is not measured yet (section 2) |
| `auth/`, permission dependencies, profile restrictions, path validation, outbound URL validation | 95 % of branches, every error branch tested | Security-critical; checked in review |
| Playback decision engine, FFmpeg command builders | 100 % of branches | Pure functions ([ADR-0009](../adr/0009-media-engine.md)) |
| Source Manager provider and download logic | 90 % | |
| Studio (`studio/src/`, without generated API types) | 80 % of lines | Vitest coverage |
| Installer detection and planning library | 90 % | TUI screens are covered by snapshot tests instead |

Enforcement needs a coverage step in `.github/workflows/ci-core.yml` (owned
by Backend). Configuration verified locally on 2026-12-08:

```toml
[tool.coverage.run]
branch = true
source = ["framehall"]
patch = ["subprocess"]
parallel = true

[tool.coverage.paths]
source = ["src/framehall", "*/site-packages/framehall"]

[tool.coverage.report]
fail_under = 90
show_missing = true
skip_covered = true
```

with `uv run coverage run -m pytest`, `uv run coverage combine` and
`uv run coverage report` in place of `uv run pytest`.

## 7. Required checks

A pull request is merged only when every required check is green. The owner
configures the list in the GitHub ruleset for `main`; hosted sessions cannot
change repository settings.

| Check (job name) | Workflow | Runs for | Can be required |
| --- | --- | --- | --- |
| Attribution and secrets | `repo-policy.yml` | every pull request and push | Yes |
| Pull request text | `repo-policy.yml` | every pull request | Yes |
| API flows | `e2e.yml` | every pull request and push | Yes |
| Python dependencies and security tests, Studio dependencies, Secret scanning, Select CodeQL languages, CodeQL (actions), CodeQL (python), CodeQL (javascript-typescript) | `security.yml` | every pull request | Yes |
| Core result | `ci-core.yml` | every pull request and push | Yes |
| Studio result | `ci-studio.yml` | every pull request and push | Yes |
| Installer result | `ci-installer.yml` | every pull request and push | Yes |
| Deploy result | `ci-deploy.yml` | every pull request and push | Yes |
| Apple result | `ci-apple.yml` | every pull request and push | Yes |
| Website result | `ci-website.yml` | every pull request and push | Yes |
| Detect changes and the module jobs (Lint, types and tests; Types, lint, unit tests and build; and so on) | the six module workflows | every pull request and push; skipped when their area is unchanged | No: require the result job of their workflow |

**Path filters and required checks.** A required check whose workflow is
skipped by a `paths` filter stays pending and blocks the merge; GitHub's
advice is to avoid requiring workflows that can be skipped ([GitHub docs:
troubleshooting required status checks](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks)).
A job skipped by an `if` condition reports success instead. Workflows that
gate merging therefore have no `paths` filters: they run on every pull
request and push, decide first whether their area changed, and skip the
expensive jobs with `if`. `tools/ci_changes.py` makes that decision for all
of them (`e2e.yml` in a first step, the module workflows in a `changes`
job), with the same rules everywhere:

- A pull request is compared with its base commit, a push to `main` with the
  previous tip of `main`, and a push to any other branch with the commit
  where it left `main`. A branch push and its pull request therefore see the
  same changes, and their checks agree.
- The detection fails open: a manual or scheduled run, a base that is not
  a full commit id or not in the checkout, or any git error runs everything. Skipping is only ever the result
  of a clear "nothing in scope".
- A pattern is an exact path or a directory followed by `/**`; each
  workflow's list includes the workflow file and `tools/ci_changes.py`.

**Result jobs.** Each module workflow ends in a result job (`Core result`,
`Studio result`, `Installer result`, `Deploy result`, `Apple result`,
`Website result`). It
needs every other job of its workflow, runs even when they fail or are
cancelled, and passes only when each of them succeeded or was skipped; a
failed `changes` job fails it too. Require the result jobs, not the jobs
behind them: GitHub does not expand the matrix of a job that `if` skips, so
its check carries the unexpanded name (for example `Lint, types and tests
(Python ${{ matrix.python }})`) and a required matrix name would stay
pending. A new job in a module workflow gets `needs: changes` (or a list
starting with `changes`), the condition `!cancelled() &&
needs.changes.outputs.run != 'false'` and a place in the result job's
`needs`; `tools/tests/test_ci_changes.py` fails when one of these is missing.

Recommended ruleset for `main` (owner decision): pull request required, the
checks marked "Yes" above required, branch up to date with `main` before
merging (rebase merges otherwise combine states that CI never tested
together).

## 8. Flaky tests

A flaky test passes and fails on the same code in the same environment.

1. **No automatic retries.** No rerun plugins, no retry loops around
   assertions. Retries hide exactly the races that leases, workers, events and
   transcode sessions produce.
2. **Report at once.** The person who sees a suspected flake opens an issue
   labelled `flaky-test` with the run link, seed, logs and the test id, and
   names it in the pull request. One manual re-run to confirm the suspicion
   is fine; a green re-run does not close the issue.
3. **Fix first.** The owning workstream fixes the cause before new feature
   work in that module. Typical fixes: replace `sleep` with an awaited event
   or a poll with a deadline; inject the clock; isolate shared state; sort
   before comparing; bind to port 0.
4. **Quarantine is a CTO decision.** No contributor skips, deletes or
   weakens a flaky test on their own. If the CTO quarantines a test,
   the decision is recorded in the issue, the test keeps running in a
   non-blocking job so its signal is kept, and the quarantine ends after 14
   days with a fix or a new decision.

## 9. Destructive tests

A test is destructive if it changes anything outside its temporary directory,
its own database and its own Redis database: running the installer,
installing packages, changing Docker, systemd, firewall or network
configuration, writing to `/srv/framehall`, creating system users, filling a
disk, updating, rolling back or uninstalling.

1. They run only on **disposable systems**: VMs created for the run from a
   known image and destroyed afterwards, or GitHub-hosted runners (a fresh VM
   per job). Never on developer machines, the owner's server or Mac,
   self-hosted runners without a per-job reset, or hosted development
   containers.
2. **Two guards.** Such a test refuses to run unless
   `FRAMEHALL_DESTRUCTIVE_TESTS=1` is set and the marker file
   `/etc/framehall-disposable` exists (created by the VM provisioning). It
   carries the `destructive` marker and is excluded by default.
3. **Synthetic media only**, even on a VM.
4. Each scenario documents the VM image, steps, expected result and the
   evidence collected (logs, `docker compose ps`, health output). The media
   and installer matrices are WP-Q3.

## 10. Tests each kind of change needs

| Change | Required tests |
| --- | --- |
| Bug fix | A regression test that fails without the fix |
| New or changed endpoint | Success, 422 with problem details, 401, 403 via the authorisation matrix, 404 and 429 where they apply; OpenAPI updated |
| Migration | Single head, upgrade and downgrade on an empty database, data test with seeded rows when data changes |
| Job handler | Success, retry, idempotency, cancellation, recovery after lease expiry |
| WebSocket event | Delivery, audience filtering, authentication failure |
| File or path input | Traversal (`..`, absolute paths, symlinks out of the root, encoded separators), originals unchanged |
| Outbound URL | Loopback, private, link-local and IPv6 addresses, redirects to them, non-HTTP schemes |
| Source provider | Contract suite, recorded fixtures, capability and download-permission checks |
| Setting | Valid and invalid values, the `_FILE` variant for secrets, masking in `framehall check-config` |
| Studio component | Behaviour, keyboard use with visible focus, axe without violations, loading, empty and error states |
| Installer step | Unit tests on captured fixtures, screen snapshot, VM procedure when it changes the system |
| Dependency update | The full suites of every module that uses it |

## 11. Reporting results

The Testing section of every pull request lists:

- each command exactly as run;
- the environment: OS, Python, PostgreSQL and Redis versions, FFmpeg version
  for media tests, browser for Playwright;
- counts: passed, failed, skipped, expected failures;
- every skipped test with its reason, and every relevant suite that was not
  run with the reason (for example "no GPU: NVENC tests not run").

A missing tool is a failure in CI, not a skip: tests that need FFmpeg or
another tool skip locally with a stated reason but fail when the CI job
declares the tool as required.

## 12. Responsibilities and follow-ups

| Who | Responsibility |
| --- | --- |
| Every workstream | Unit, integration and API tests for its module and fixtures; its CI green |
| QA | This strategy; `e2e/`; test review on every pull request ([checklist](TEST_REVIEW_CHECKLIST.md), WP-Q4); flaky-test triage; media and installer matrices and the release regression checklist (WP-Q3); verifying claimed results |
| Security | Security tests and scans; threat-model coverage |
| CTO | Approves this strategy, quarantines, the required-check list |
| Owner | Applies the ruleset in GitHub |

Follow-ups (status on 2026-12-08):

| # | Follow-up | Owner | Status |
| --- | --- | --- | --- |
| 1 | Coverage step and gate in CI (section 6): Core first, then Studio and installer | Backend, Frontend, Installer/DevOps | Open |
| 2 | Replace workflow-level `paths` filters with change detection so the module checks can be required (section 7) | QA (done); owners keep new jobs in their workflow's result job: Backend (`ci-core.yml`), Frontend (`ci-studio.yml`), Installer/DevOps (`ci-installer.yml`, `ci-deploy.yml`), Apple (`ci-apple.yml`) | Done: `tools/ci_changes.py` and one result job per module workflow |
| 3 | pytest markers `slow`, `media`, `destructive` | Backend | Not needed so far: no custom markers are in use, and Core fails instead of skipping in CI through `FRAMEHALL_TEST_REQUIRE_MEDIA_TOOLS` and `FRAMEHALL_TEST_REQUIRE_LANDLOCK`, as section 11 asks. Register the markers with the first test that needs one |
| 4 | Scheduled job against Redis 7.2 to back the compatibility claim in ADR-0004 | Backend, QA | Open |
| 5 | FFmpeg version parity: CI installs the FFmpeg of Ubuntu 24.04, the Core image the one of Debian; run media integration tests with the image's FFmpeg or report the version | Media Engine, Installer/DevOps | Open |
| 6 | Required checks in the `main` ruleset (section 7): the result jobs instead of individual module jobs | Owner | Not visible from hosted sessions |
| 7 | Reference this strategy from `CONTRIBUTING.md` | CTO | Done |
| 8 | Run the end-to-end job against the production Compose stack built from the Core image | QA | Open |
