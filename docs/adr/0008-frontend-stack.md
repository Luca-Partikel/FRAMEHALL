# ADR-0008: Studio frontend stack

- Status: Accepted (baseline); details decided in Frontend WP-F1
- Date: 2026-12-08
- Owner: Frontend

## Decision

- React with TypeScript (`strict`), built with Vite as a single-page app,
  served by Core from the same origin.
- Tailwind CSS with design tokens defined as CSS custom properties (colour,
  typography, spacing, radius, elevation, motion) shared with the Apple apps
  as a token table in `docs/design/`.
- Server state via TanStack Query; API types generated from `core/openapi.json`
  (openapi-typescript); no hand-written duplicate types.
- Accessible primitives (Radix UI or React Aria, chosen in WP-F1) wrapped in
  FRAMEHALL components; no generic admin template.
- Tests: Vitest + Testing Library for components, Playwright for end-to-end
  and responsive checks, axe for accessibility.

## Alternatives considered

- Next.js: server rendering adds a Node runtime to every installation without
  benefit for an authenticated SPA.
- Vue/Svelte: viable, but React matches the requested stack and has the
  largest component and testing ecosystem.

## Consequences

Studio needs Node only at build time. The Core image contains the built assets.
