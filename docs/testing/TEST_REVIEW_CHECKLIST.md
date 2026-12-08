# Test review checklist

- Status: proposed (WP-Q4), used from the first pull request after it is merged
- Owner: QA
- Basis: [TEST_STRATEGY.md](TEST_STRATEGY.md)

QA reviews the tests of every pull request with this list. Authors can use it
before asking for review. A finding names the item, the file and line, and
what is missing; it is a request, not a verdict on the author.

## 1. Evidence

- [ ] The Testing section lists the exact commands, the environment
      (OS, Python, PostgreSQL and Redis versions; FFmpeg for media; browser for
      Playwright) and the counts (passed, failed, skipped).
- [ ] The counts match what CI reports for the same commit. A difference is
      explained.
- [ ] Every skipped test and every relevant suite that was not run is named
      with its reason.
- [ ] No test was deleted, skipped, marked as expected to fail or weakened to
      get a green run. If an assertion was loosened, the reason is in the PR.

## 2. Does the test prove the behaviour?

- [ ] Each acceptance criterion of the work package in
      [TASKS.md](../TASKS.md) maps to at least one test (name the tests in the
      PR).
- [ ] Assertions check results that matter to the caller: status code and
      body, database state, emitted events, files written. Not only "no
      exception".
- [ ] Mutating the code under test would make a test fail. Spot check: flip a
      condition or remove a permission check mentally (or for real) and find
      the test that catches it.
- [ ] Bug fixes carry a regression test that fails without the fix.
- [ ] Mocks and fakes are only at external network boundaries or for
      unavailable hardware. PostgreSQL, Redis, FFmpeg and the filesystem are
      real.

## 3. Failure paths

- [ ] Invalid input: 422 with problem details and field errors.
- [ ] Missing authentication (401) and missing permission (403), via the
      authorisation matrix for new routes.
- [ ] Not found (404) where an id is accepted; another user's id is treated as
      not found or forbidden, never returned (IDOR).
- [ ] Rate limits: 429 with `Retry-After`.
- [ ] Dependencies down or slow: database, Redis, FFprobe timeouts, provider
      errors.
- [ ] Interrupted work: cancelled jobs, killed workers, expired leases,
      restarts in the middle of a download or scan.
- [ ] Error bodies and logs contain no secrets, tokens, PINs, stack traces or
      internal paths.

## 4. Safety

- [ ] Paths from users are validated against configured roots; traversal
      cases are tested.
- [ ] Outbound URLs are validated; SSRF cases are tested.
- [ ] Tests that touch media work on copies and assert that originals are
      unchanged.
- [ ] Destructive tests carry the `destructive` marker and both guards from
      the strategy (section 9).

## 5. Determinism and isolation

- [ ] No `sleep` to wait for time-based behaviour; an injected clock or a poll
      with a deadline instead.
- [ ] No dependency on test order or on data created by another test.
- [ ] No network access beyond localhost and the CI services.
- [ ] Files only in `tmp_path`; ports from binding to port 0; Redis database
      15 (Core) or 14 (end-to-end), never 0.
- [ ] Random input is seeded and the seed is reported on failure.
- [ ] No retry loops around assertions.

## 6. Data and fixtures

- [ ] No real personal data, credentials or third-party media.
- [ ] Generated test media instead of committed binaries; committed fixtures
      under 100 KB unless the CTO approved it in the PR.
- [ ] Recorded provider responses are scrubbed and record source URL, date and
      tool version.

## 7. Maintainability

- [ ] Test names state the behaviour (`test_refresh_reuse_revokes_family`), not
      the implementation.
- [ ] Table-driven tests for decision logic, with readable case ids.
- [ ] Shared setup lives in fixtures of the owning module, not copied between
      files.
- [ ] Type hints and `mypy --strict` apply to tests as well (Core).
- [ ] Slow tests are marked so they can run in a dedicated job.

## 8. Coverage

- [ ] Coverage did not drop below the targets of the strategy (section 6).
- [ ] New `# pragma: no cover` lines carry a reason.
- [ ] Security-critical modules have every error branch tested.
