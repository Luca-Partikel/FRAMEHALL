# ADR-0008: Studio frontend stack

- Status: Accepted (baseline 2026-12-08; WP-F1 details 2026-12-08; WP-F3, WP-F4 and WP-F5 details 2026-12-08)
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
| Fonts | Self-hosted through Fontsource (Mona Sans variable, SIL OFL 1.1; Instrument Serif until the visual rework below) | No requests to third-party font CDNs from a self-hosted product; works offline |
| Icons | `lucide-react` (ISC) | Consistent stroke icon set, tree-shaken per icon |
| Lint and format | ESLint 10 flat config with `typescript-eslint` (strict and stylistic, type-aware), `eslint-plugin-react-hooks`, `eslint-plugin-react-refresh`, `eslint-plugin-jsx-a11y-x`; Prettier with the Tailwind class sorter | `eslint-plugin-jsx-a11y` does not support ESLint 10; `jsx-a11y-x` is the eslint-community fork with the same rules |
| Unit and component tests | Vitest 5, jsdom, Testing Library, `axe-core` called directly | No wrapper package needed for axe; the matcher is one helper in `src/test/` |
| End-to-end | Playwright against the production build (`vite preview`), projects for desktop, tablet and phone viewports, `@axe-core/playwright` | Responsive and accessibility checks on the real bundle |
| Package manager | npm with a committed `package-lock.json`, `npm ci` in CI | Ships with Node.js; no extra tool to install |

## WP-F3 decisions

| Topic | Choice | Reason |
| --- | --- | --- |
| Server state | TanStack Query 5, one `QueryClient` per app | Caching, deduplication, background re-checks and retry policy in one place; the baseline decision |
| HTTP client | `openapi-fetch` over generated `openapi-typescript` types | Paths, parameters and bodies are checked against Core's OpenAPI document at compile time; a thin `fetch` wrapper (a few kilobytes) with no generated runtime code |
| Source of the types | A committed snapshot `studio/src/api/openapi.json` built from Core's application factory, until Core exports `core/openapi.json` (WP-B8); then the snapshot is a copy of that file | Studio can be built and type-checked without a running Core; CI regenerates the types and fails on drift |
| `openapi-typescript` and TypeScript 6 | npm `overrides` lets it use the project's TypeScript | Its peer range still says TypeScript 5; the generator only uses stable compiler APIs and its output type-checks under 6.0 |
| Errors | `ApiProblem` (RFC 9457 with Core's `code`, request ID, `Retry-After`) and `NetworkError` for lost connections and proxy error pages | Components branch on `code` only; one `describeError` gives consistent wording for error states and toasts |
| Retries | Lost connections, `408` and `5xx` (except `501`) twice with backoff; never `4xx`, never mutations | Repeating a client error cannot succeed; repeating a write could apply it twice |
| Browser session | Cookies only, as specified by WP-B2: `X-CSRF-Token` read from the `framehall_csrf` cookie on every unsafe request; on `401 token_expired` one shared refresh for all waiting requests, then a replay; signed-out codes end the session | Access and refresh tokens never reach JavaScript; concurrent requests share one refresh instead of racing Core's refresh-token rotation |
| Bundling | Separate chunks for React and React Router, React Aria, and the data layer | Libraries change less often than Studio and stay cached across updates; keeps every chunk under the 500 kB warning |

## WP-F4 and WP-F5 decisions

| Topic | Choice | Reason |
| --- | --- | --- |
| Session state | `GET /auth/me` in the query cache is the only source of truth: the account and session, or `null` when signed out. Sign-in and setup write their answer into it; Core's signed-out codes set it to `null` | No second store that can disagree with Core; every screen reacts to the same answer |
| Route protection | Layout routes (`RequireSession`, `RequireProfile`) send visitors to setup, sign-in, the password change or the profile choice, with a checked `next` path back | Guards in the tree keep loaders free of auth logic; `next` only accepts paths inside Studio, so it cannot redirect to another site |
| Expired access cookie | A `401 not_authenticated` while the readable CSRF cookie exists triggers one refresh | The access cookie expires with its token after 15 minutes and the browser drops it, so Core sees no token rather than an expired one; the refresh and CSRF cookies live 30 days |
| Profile before the shell | A session without an active profile chooses one first; a single profile without a PIN is selected without asking | The active profile decides content restrictions (AZ-5); asking someone with one profile would be noise |
| PIN lockout | `423 profile_locked` asks for the account password (`POST /auth/reauthenticate`) and then the PIN again | Follows Core's lock rule; the PIN never replaces the password |
| Server errors on forms | Field errors (`errors`, `weak_password`, `invalid_setup_token`, `invalid_current_password`) appear on the field through React Aria's `validationErrors`; other problems above the form as an alert | People see the fix where they type; screen readers hear the problem once |
| Device name | `Studio on <browser>, <system>` from the user agent, with the Studio version as `client_version` | Readable entries in the session list without asking the user |
| API snapshot | Taken from Backend WP-B8's `core/openapi.json` export before it is on `main` | Studio's types match the endpoints it calls; the CI check compares with Core's file once it lands |
| Sign-out | `POST /auth/logout` takes the normal refresh-and-replay path when the access cookie has expired. If Core cannot be told (network, server error, CSRF failure), the sign-in page warns that the session may still be active and offers to sign out again; a signed-out code counts as signed out | Only Core can clear HttpOnly cookies. A silent local sign-out on a shared device would hand the account to the next person (security review F4-1) |
| Return path (`next`) | Resolved with `new URL(next, origin)` and kept only on Studio's own origin; control characters and backslashes are refused first | The URL parser drops tabs and line breaks, so a check on the first characters alone lets `/\t/evil.example` through (security review F4-2) |
| PIN rate limit | After `429 rate_limited`, "Open profile" stays disabled until `Retry-After` has passed, with the time to try again | Core counts tries made while rate limited toward the lock; sending them would lock the profile after a few real guesses (F4-3) |
| PIN field autofill | `type="password"`, `autocomplete="off"`, kept as it is | `one-time-code` would stop some password managers from offering to save the PIN, but makes iOS offer codes from text messages, and each accidental fill costs a try toward the lock. Revisit with a real password manager test (F4-4) |

## Visual rework: amethyst and one typeface (2026-12-08)

The product owner asked for a purple design system that does not look generated.
Research into what makes interfaces read as generated (gradient text, glows and glass,
saturated indigo-violet accents, a serif or italic display accent, uppercase eyebrow
labels, icon tiles above headings, nested and identical cards, side stripes, centred
layouts, looping pulses, filler copy) became section 8 of `docs/design/DESIGN_SYSTEM.md`.

| Topic | Choice | Reason |
| --- | --- | --- |
| Palette | Graphite surfaces with a trace of violet (`#0b0b0d` to `#232226`), one amethyst accent: solid `#7c49b8` under white text for primary controls, light `#c2a1f4` for accent text, icons and progress. The product owner chose it from three rendered directions (lilac, amethyst, mauve) | A deep, slightly red amethyst picked for FRAMEHALL rather than a framework default; neutral surfaces keep artwork in front; the solid and light tones each meet WCAG AA where they are used |
| Type | Mona Sans only: width 125 for display titles, width 100 for everything else. Instrument Serif removed | One family keeps the system coherent; the wide cut gives titles character without a serif accent, and drops a font download |
| Labels | Sentence case everywhere; the `eyebrow` style and token removed | Uppercase tracked labels above headings are one of the most common generated patterns |
| Structure | Rows and hairlines instead of cards; radii 3 to 12 px; shadows only for floating layers; no `backdrop-filter` | Fewer boxes, clearer hierarchy, nothing glassy |
| Status | Static status dot next to its words; the online pulse removed | Nothing loops without a reason |
| Profiles | Five muted identity tones (violet, mauve, indigo, teal, clay) instead of status colours | Status colours keep their meaning |

## Languages: English and German (2026-12-08)

The product owner asked for Studio in German and English, throughout. The Apple apps
use the same terms: `docs/design/GLOSSARY.md`.

| Topic | Choice | Reason |
| --- | --- | --- |
| Library | i18next with react-i18next; JSON catalogs in `src/i18n/locales/` (`en.json` is the source, `de.json` the translation); keys typed from `en.json` | JSON is what translation tools and contributors handle; typed keys turn a missing or misspelt key into a type error; plurals follow `Intl.PluralRules` |
| Language | The device's language when Studio has it, else English. A choice in the account menu, or before sign-in in the footer, overrides it on this browser (`localStorage`). `<html lang>` follows | Works before sign-in, without an account setting in Core yet |
| Formats | `Intl` with the device's own variant of the language (en-GB, de-AT), else en-US or de-DE; React Aria gets the same locale through `I18nProvider` | Times and numbers look the way the person is used to |
| German voice | "du", chosen by the product owner | A personal home cinema, and the tone Apple's German apps use |
| Text from Core | Core writes problem `detail` and field messages in English. Studio maps the `code`; in German, an unmapped detail becomes Studio's own sentence. The problem code stays visible | No English sentences in a German interface; support still sees the code |
| Guards | Unit tests fail on readable text written straight into a component, on a German catalog that lacks a key, a placeholder or markup, and on formal address in German. A browser test runs setup, sign-in, the PIN and the overview in German at every size for overflow and axe | Translations stay complete as screens are added |
| Gallery | The design-system gallery stays in English, marked `lang="en"`, with a German note | It documents tokens and code, like the rest of the developer documentation |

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
- Orval or a hand-written client: Orval generates hooks and clients as code
  that must be reviewed and kept in sync; a hand-written client duplicates
  types, which the baseline decision rules out.
- Bearer tokens in `localStorage` for the browser: rejected; any script
  injection could read them. Core's cookie mode keeps them `HttpOnly`.
- FormatJS (react-intl) and Lingui for translations: both solid. FormatJS needs
  ICU message syntax for every string and a larger runtime; Lingui needs a
  compiler plugin in the build. Typed TypeScript catalogs without a library
  were also considered; they are harder for translators and tools to edit.

## Consequences

Studio needs Node only at build time. The Core image contains the built
assets. Core must serve the SPA from `/`, keep `/api` and `/health` for
itself, and return `index.html` for unknown non-API paths (Backend work,
noted in the WP-F1 pull request). React Aria's toast components are still
exported as `UNSTABLE_*`; FRAMEHALL wraps them in one module so a rename is
a one-file change.
