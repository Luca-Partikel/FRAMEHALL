# ADR-0005: Persistent job system on PostgreSQL

- Status: Accepted; in-house implementation chosen in WP-B5 (see Evaluation)
- Date: 2026-12-08
- Owner: Backend; consumers: Media Engine, Source Manager

## Context

Scans, analysis, metadata matching, downloads and transcodes run in the
background. Requirements: unique job ids, persistent state, recovery after
server restarts, retries with backoff, idempotency, locking, duplicate
prevention, cancellation, pause/resume for downloads, priorities, per-queue
concurrency limits, progress reporting.

## Decision

- PostgreSQL is the system of record for jobs (`jobs` table with an explicit
  state machine: `queued → running → succeeded | failed | cancelled`, plus
  `paused` and `retry_scheduled`), and every transition is written in the same
  transaction as its side effects where possible.
- Workers claim jobs with `SELECT ... FOR UPDATE SKIP LOCKED`, take a lease
  (`lease_owner`, `lease_expires_at`) and renew it with heartbeats. A job whose
  lease expired is recovered by another worker (requeued or failed after
  `max_attempts`).
- Idempotency: a unique partial index on `(type, idempotency_key)` for
  non-final jobs prevents duplicates.
- Redis is used only to wake idle workers (`LPUSH`/`BRPOP` or pub/sub) and to
  publish progress events; if Redis is lost, workers fall back to polling.
- Job handlers are registered by type and receive a typed payload; the public
  interface lives in `framehall.jobs` and is the only way other modules
  schedule work.
- WP-B5 evaluated Procrastinate (PostgreSQL-based task queue) against an
  in-house implementation of the above; the result is below.

## Evaluation (WP-B5, 2026-12-08)

Procrastinate 3.12.0 (MIT, Python 3.11+, PostgreSQL 13+), checked against its
documentation and API reference:

| Requirement | Procrastinate | In-house |
| --- | --- | --- |
| Driver | psycopg 3, aiopg or psycopg2; no asyncpg connector, so a second driver and pool next to SQLAlchemy + asyncpg | the existing async SQLAlchemy sessions |
| Schema | its own `procrastinate_*` tables and SQL migrations, outside Alembic; no foreign keys to our tables | `jobs` and `job_events` in our Alembic history |
| Crash recovery | heartbeats per worker; stalled jobs are found by `get_stalled_jobs()`, which the application must call (for example from a periodic task) and retry itself | a lease per job, renewed by heartbeats and recovered by every worker |
| Duplicate prevention | `queueing_lock` covers waiting jobs only | unique key over every unfinished job |
| Cancellation | waiting jobs; running jobs only cooperatively (`should_abort()`) | waiting jobs at once, running jobs at the next heartbeat |
| Pause and resume, progress | not available | built in |
| Per-queue concurrency | one concurrency per worker | a concurrency per queue |
| Typed payloads, job history | keyword arguments as JSON; history in its own tables | Pydantic payload per job type; `job_events` |
| Retries with backoff, priorities | yes | yes |

Decision: **in-house**, as described above. The missing pieces (pause and
resume, progress, per-job leases, per-queue limits) and the second database
driver outweigh what the library would save. The implementation is about
1,300 lines including documentation, with tests for every failure mode.

Implementation notes:

- Package `framehall.jobs`: `JobType` (typed payload, queue, priority,
  attempts, timeout, backoff, pausable), `enqueue` (in the caller's
  transaction), `wake_workers` (after commit), `cancel_job`, `pause_job`,
  `resume_job`; worker in `framehall.jobs.worker`, CLI `framehall worker`.
- Leases default to 60 s, renewed every 20 s; an expired lease is retried
  with the next attempt, or fails after the last one. A pending cancel or
  pause request is honoured during recovery.
- Retries wait `retry_delay * 2^(attempt-1)`, capped by `max_retry_delay`,
  half fixed and half random.
- Pausing, and stopping a worker, return the job without using an attempt;
  a worker stopping waits `FRAMEHALL_WORKER_SHUTDOWN_GRACE_SECONDS` first.
- Workers claim only job types they have a handler for; finished jobs are
  purged after `FRAMEHALL_JOB_RETENTION_DAYS`.
- Periodic job types (`JobType(..., every=...)`, at least 1 s; payload from
  the model's defaults): on every recovery pass, each worker gives every
  periodic type on its queues that has no unfinished job one, with the
  idempotency key `periodic`, due `every` after the previous job ended
  (succeeded, failed or cancelled; at once if none did). The cycle so goes
  on after failures and outages without a scheduler process; a paused job
  pauses it. Only jobs on the type's own queue count, and an end in the
  future is ignored. Their succeeded jobs are purged after a day (or two
  cycles).
- Progress is stored on the job (at most one write per second); publishing
  `job.progress` events is WP-B6.

## Alternatives considered

- Celery: mature, but state lives in the broker/result backend, heavy
  configuration, weak fit for asyncio and for user-visible job history.
- RQ, arq, Dramatiq, SAQ: Redis holds the state, so durability depends on
  Redis persistence settings and job history needs a second store.

## Consequences

Durability and history come from the database and its backups. Throughput is
bounded by PostgreSQL, which is far above home-server needs.
