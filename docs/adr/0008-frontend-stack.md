# ADR-0008: Studio frontend stack

- Status: Accepted (baseline 2026-12-08; WP-F1 details 2026-12-08)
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

## WP-F1 decisions

| Topic | Choice | Reason |
| --- | --- | --- |
| Build | Vite 8 with `@vitejs/plugin-react` | Fast builds, first-class TypeScript, static output that Core can serve |
| Language | TypeScript 6.0, `strict` plus `noUncheckedIndexedAccess`, `verbatimModuleSyntax`, `erasableSyntaxOnly` | TypeScript 7 (native compiler) is not yet supported by `typescript-eslint` (peer range `<6.1`); move once type-aware linting supports it |
| Router | React Router 8 in data mode (`createBrowserRouter`) | Mature, small API, route-level error elements, nested layouts for the shell, works without a framework runtime |
| Primitives | React Aria Components | Strong accessibility (focus management, keyboard interaction, screen reader semantics, internationalisation), unstyled with `data-*` state attributes that map directly to Tailwind variants, actively maintained, includes toasts, menus, tables and date fields the later screens need |
| Styling | Tailwind CSS 4 (`@tailwindcss/vite`), tokens in `@theme` | CSS-first configuration: every token is a CSS custom property and a utility at the same time |
| Fonts | Self-hosted through Fontsource (Mona Sans variable, Instrument Serif; both SIL OFL 1.1) | No requests to third-party font CDNs from a self-hosted product; works offline |
| Icons | `lucide-react` (ISC) | Consistent stroke icon set, tree-shaken per icon |
| Lint and format | ESLint 10 flat config with `typescript-eslint` (strict and stylistic, type-aware), `eslint-plugin-react-hooks`, `eslint-plugin-react-refresh`, `eslint-plugin-jsx-a11y-x`; Prettier with the Tailwind class sorter | `eslint-plugin-jsx-a11y` does not support ESLint 10; `jsx-a11y-x` is the eslint-community fork with the same rules |
| Unit and component tests | Vitest 5, jsdom, Testing Library, `axe-core` called directly | No wrapper package needed for axe; the matcher is one helper in `src/test/` |
| End-to-end | Playwright against the production build (`vite preview`), projects for desktop, tablet and phone viewports, `@axe-core/playwright` | Responsive and accessibility checks on the real bundle |
| Package manager | npm with a committed `package-lock.json`, `npm ci` in CI | Ships with Node.js; no extra tool to install |

## Alternatives considered

- Next.js: server rendering adds a Node runtime to every installation without
  benefit for an authenticated SPA.
- Vue/Svelte: viable, but React matches the requested stack and has the
  largest component and testing ecosystem.
- TanStack Router: excellent type-safe routes and search parameters, but
  adds a code generator or a more verbose route tree; React Router covers the
  needs of an authenticated SPA with less machinery. Revisit if search
  parameter typing becomes a recurring source of bugs.
- Radix UI: good primitives, but fewer components relevant to later screens
  (date fields, tables, grid lists, toasts) and slower release activity.
- Headless UI, Ariakit: smaller component sets.
- Google Fonts CDN: rejected; it contacts a third party on every page load.

## Consequences

Studio needs Node only at build time. The Core image contains the built
assets. Core must serve the SPA from `/`, keep `/api` and `/health` for
itself, and return `index.html` for unknown non-API paths (Backend work,
noted in the WP-F1 pull request). React Aria's toast components are still
exported as `UNSTABLE_*`; FRAMEHALL wraps them in one module so a rename is
a one-file change.
