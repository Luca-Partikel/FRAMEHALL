# ADR-0005: Persistent job system on PostgreSQL

- Status: Accepted (principle); library choice under evaluation (Backend WP-B5)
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
- WP-B5 evaluates Procrastinate (PostgreSQL-based task queue) against an
  in-house implementation of the above and records the result here.

## Alternatives considered

- Celery: mature, but state lives in the broker/result backend, heavy
  configuration, weak fit for asyncio and for user-visible job history.
- RQ, arq, Dramatiq, SAQ: Redis holds the state, so durability depends on
  Redis persistence settings and job history needs a second store.

## Consequences

Durability and history come from the database and its backups. Throughput is
bounded by PostgreSQL, which is far above home-server needs.
