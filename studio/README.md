# FRAMEHALL Studio

The web interface of FRAMEHALL: administration, media management and the web
player. React + TypeScript single-page app built with Vite and served by Core
from the same origin. Stack and reasons: [ADR-0008](../docs/adr/0008-frontend-stack.md).
Design system: [docs/design/DESIGN_SYSTEM.md](../docs/design/DESIGN_SYSTEM.md).

## Status

| Part                                                          | Maturity            |
| ------------------------------------------------------------- | ------------------- |
| Scaffold, tooling, CI (WP-F1)                                 | implemented, tested |
| Design system, app shell, gallery at `/design-system` (WP-F2) | implemented, tested |
| API layer, session handling, server status (WP-F3)            | implemented, tested |
| Onboarding (WP-F4), sign-in and profiles (WP-F5)              | planned             |

Studio talks to Core's public endpoints today: the shell and the overview show
the server's name, version and readiness. The session handling for cookie
sign-in is in place and tested against a fake Core, but there is no sign-in
screen yet; that arrives with WP-F5 on top of Core's authentication endpoints.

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
npm run api:snapshot    # refresh src/api/openapi.json from Core (needs uv until Core exports it)
npm run api:types       # regenerate src/api/schema.d.ts from the snapshot
```

The development server proxies `/api` and `/health` (including WebSockets) to
Core at `http://127.0.0.1:8080`; set `FRAMEHALL_CORE_URL` to use another
address. Start Core as described in [core/README.md](../core/README.md).

Playwright uses its own Chromium. To use a Chromium that is already installed,
set `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` to its executable.

## Talking to Core

All requests go through `src/api/`:

- `client.ts` is a typed client (openapi-fetch) generated from Core's OpenAPI
  document. `src/api/openapi.json` is a snapshot of that document and
  `schema.d.ts` is generated from it; CI fails if they drift apart. After a
  Core API change, run `npm run api:snapshot && npm run api:types` and commit
  both files.
- `session.ts` implements the browser session contract from
  [docs/API.md](../docs/API.md): it sends the `X-CSRF-Token` header (read from
  the `framehall_csrf` cookie each time) on every unsafe request, refreshes an
  expired access token once for all waiting requests, replays them, and
  reports a signed-out session.
- `problem.ts` turns error responses into `ApiProblem` (RFC 9457, with Core's
  `code`) and lost connections into `NetworkError`. Branch on `code`, never on
  `title` or `detail`; `describeError` gives the user-facing wording.
- Server state lives in TanStack Query. Lost connections and server errors are
  retried twice; client errors are never retried. Hooks such as
  `useSystemInfo` and `useReadiness` in `system.ts` are the only way
  components read server data.

Tests never reach a real server: `src/test/core-mock.ts` replaces `fetch`
in unit tests, and `e2e/fixtures.ts` intercepts the same endpoints in
Playwright.

## Layout

| Path                 | Contents                                                                      |
| -------------------- | ----------------------------------------------------------------------------- |
| `src/app/`           | Router, route table, root layout                                              |
| `src/api/`           | Core API client, session handling, error model, query hooks, OpenAPI snapshot |
| `src/shell/`         | Application shell: navigation rail, top bar, mobile drawer, server status     |
| `src/design-system/` | Tokens (`tokens.css`) and FRAMEHALL components built on React Aria Components |
| `src/pages/`         | Route screens                                                                 |
| `src/test/`          | Test setup and helpers (router rendering, axe, fake Core)                     |
| `e2e/`               | Playwright end-to-end, responsive and accessibility tests                     |

## Rules

- Use design tokens only: no hex colours, pixel values or ad-hoc durations in
  components. Tokens live in `src/design-system/tokens.css` and are
  documented in `docs/design/DESIGN_SYSTEM.md`; a unit test keeps both in sync.
- Every screen has loading, empty and error states, works with the keyboard
  and shows a visible focus ring.
- Core enforces authorisation. Studio may hide controls, but never relies on
  hiding them, and always handles `401` and `403` problem responses.
- Nothing that is not backed by a working Core endpoint is presented as a
  feature.
