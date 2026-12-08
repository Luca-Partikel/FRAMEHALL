# ADR-0003: Service topology

- Status: Accepted
- Date: 2026-12-08
- Owner: CTO, Installer/DevOps

## Context

The master prompt proposes `framehall-core`, `framehall-web`,
`framehall-worker`, `framehall-transcoder`, `framehall-source-manager`,
`framehall-postgres` and `framehall-redis`, and asks to avoid unnecessary
containers.

## Decision

- `framehall-core`: API, WebSocket, streaming endpoints, and the built Studio
  assets (same origin, so cookies, CSRF and CORS stay simple).
- `framehall-worker`: same image, `framehall worker`, consuming named queues
  (`default`, `media`, `transcode`, `sources`) with per-queue concurrency.
- `postgres`, `redis` (served by Valkey, see ADR-0004), and optional `caddy` (only when the installer manages
  TLS and reverse proxying).
- No separate web, transcoder or source-manager containers initially. A queue
  can be moved to a dedicated worker container later with
  `framehall worker --queues transcode` and its own device mappings (GPU).

## Alternatives considered

- Separate `framehall-web` (nginx) container: one more container for static
  files that Core can serve; split origins complicate authentication.
- Dedicated transcoder service with an RPC API: useful for remote GPU nodes,
  not needed for a first release; the queue design keeps the option open.

## Consequences

Four or five containers per installation. GPU device access is granted only to
the worker container that runs the `transcode` queue.
