# ADR-0002: Monorepo with a modular monolith for Core

- Status: Accepted
- Date: 2026-12-08
- Owner: CTO

## Context

FRAMEHALL has a server, a web app, an installer and Apple apps. The server
covers authentication, library, streaming, transcoding and source management.
Users run it on a single home server; operational simplicity matters more
than independent scaling of services.

## Decision

- One repository with top-level directories per product: `core/`, `studio/`,
  `installer/`, `deploy/`, `apple/`, `docs/`, `tools/`.
- Core is one Python package (`framehall`) with strict module boundaries (see
  `docs/ARCHITECTURE.md` §4). Modules communicate through public service
  functions, shared models and the job and event systems.
- Directories are created by the workstream that puts real content in them;
  no empty placeholder trees.

## Alternatives considered

- Microservices per module: independent deployment, but network contracts,
  distributed failures, more containers and more operational load for every
  self-hoster, with no scaling benefit at home-server scale.
- Multiple repositories: harder cross-cutting changes, version skew between
  server and clients during early development.

## Consequences

Shared files (`core/pyproject.toml`, `core/uv.lock`, the API router list,
Alembic history) need coordination rules (`docs/TASKS.md` §2). Module
boundaries are enforced by review and, later, by an import-linter check.
