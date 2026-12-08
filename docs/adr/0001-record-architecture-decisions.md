# ADR-0001: Record architecture decisions

- Status: Accepted
- Date: 2026-12-08
- Owner: CTO

## Context

FRAMEHALL is built by several parallel workstreams. Decisions that affect
more than one module must be visible, reviewable and stable.

## Decision

Significant decisions are recorded as numbered ADRs in `docs/adr/` using
`0000-template.md` and listed in `docs/DECISIONS.md`. An ADR is changed only
by a pull request; a reversed decision gets a new ADR that supersedes the old
one. Workstreams propose ADRs for decisions inside their area; cross-module
ADRs are approved by the CTO.

## Alternatives considered

- Decisions only in PR descriptions: not discoverable, lost over time.
- A wiki: separated from the code it describes and not reviewed with it.

## Consequences

Small overhead per decision; new contributors and agents can read why the
system looks the way it does.
