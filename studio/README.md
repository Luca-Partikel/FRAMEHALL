# FRAMEHALL Studio

The web interface of FRAMEHALL: administration, media management and the web
player. React + TypeScript single-page app built with Vite and served by Core
from the same origin. Stack and reasons: [ADR-0008](../docs/adr/0008-frontend-stack.md).

## Status

| Part | Maturity |
| --- | --- |
| Scaffold, tooling, CI (WP-F1) | implemented, tested |
| Design system, app shell, gallery (WP-F2) | in progress |
| API layer (WP-F3), onboarding (WP-F4), sign-in and profiles (WP-F5) | planned |

Studio does not yet talk to Core: there is no sign-in, no data and no
administration screen. Those arrive with the work packages above, each on top
of the matching Core endpoints.

## Requirements

- Node.js 22.12 or newer (npm ships with it)
- For end-to-end tests: Chromium for Playwright (`npx playwright install chromium`)

## Commands

Run inside `studio/`:

```sh
npm ci                  # install the locked dependencies
npm run dev             # development server on http://127.0.0.1:5173
npm run typecheck       # tsc --build, strict
npm run lint            # ESLint, zero warnings allowed
npm run format:check    # Prettier
npm test                # Vitest component and accessibility tests
npm run build           # production build into dist/
npm run e2e             # Playwright against `vite preview` (run `npm run build` first)
npm run check           # typecheck, lint, format check and unit tests
```

The development server proxies `/api` and `/health` (including WebSockets) to
Core at `http://127.0.0.1:8080`; set `FRAMEHALL_CORE_URL` to use another
address. Start Core as described in [core/README.md](../core/README.md).

Playwright uses its own Chromium. To use a Chromium that is already installed,
set `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` to its executable.

## Layout

| Path | Contents |
| --- | --- |
| `src/app/` | Router, route table, root layout |
| `src/pages/` | Route screens |
| `src/test/` | Test setup and helpers |
| `e2e/` | Playwright end-to-end, responsive and accessibility tests |

## Rules

- Use design tokens only (WP-F2 defines them): no hex colours, pixel values or
  ad-hoc durations in components.
- Every screen has loading, empty and error states, works with the keyboard
  and shows a visible focus ring.
- Core enforces authorisation. Studio may hide controls, but never relies on
  hiding them, and always handles `401` and `403` problem responses.
- Nothing that is not backed by a working Core endpoint is presented as a
  feature.
