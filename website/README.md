# FRAMEHALL websites

Three static sites, built from this repository:

| Site | Address | Content |
| --- | --- | --- |
| Product site | https://framehall.de | What FRAMEHALL is, screenshots, features, self-hosting, status. German at `/`, English at `/en/`. Legal notice and privacy policy. |
| Documentation | https://doc.framehall.de | The repository's Markdown (`docs/`, `SECURITY.md`, `CONTRIBUTING.md`, component READMEs) with navigation and search, plus a quick start in English and German. |
| API reference | https://api.framehall.de | Every endpoint and schema from `core/openapi.json`, and the API guide (`docs/API.md`). It describes the API; there is no live API on this host. |

The output is plain HTML, CSS and a little JavaScript: no server process, nothing
loaded from another origin, no inline scripts or styles, no cookies, no analytics.

## Build

Node.js 22 or newer:

```sh
cd website
npm ci --ignore-scripts # no dependency needs an install script
npm run build          # dist/www, dist/doc, dist/api
npm test               # builds into a temporary folder and checks every page
```

`npm run build:preview` writes all three sites into one folder, `dist-preview/`, with
relative links (the product site at the top, `doc/` and `api/` below it), and
`npm run serve` shows it at http://127.0.0.1:4321 with the production
Content-Security-Policy.

## Serving

Serve each folder as the root of its host name. What the server must do:

- `index.html` for folder addresses (`/install/` is `install/index.html`), and
  `404.html` of the same site for addresses that do not exist.
- Files under `/assets/` carry a content hash in their names
  (`name.<10 hex digits>.ext`) and never change: cache them for a year
  (`immutable`). Revalidate everything else (`no-cache`).
- Send this Content-Security-Policy, which the pages are built for:
  `default-src 'self'; img-src 'self'; media-src 'self'; style-src 'self';
  script-src 'self'; font-src 'self'; connect-src 'self'; object-src 'none';
  base-uri 'none'; form-action 'self'; frame-ancestors 'none'`.

## Legal notice

The operator's name, address and e-mail address are not in the repository. Copy
`legal.example.json` to `legal.json` (ignored by git) next to this file, or point
`FRAMEHALL_SITE_LEGAL` at a file elsewhere, before building the product site.
`accessLogDays` says how long the web server keeps access logs (`0`: none); the
privacy policy states it. Without the file the build warns and the two pages say
that the details are missing.

## Where things are

| Path | What |
| --- | --- |
| `build.mjs` | Entry point: builds the three sites |
| `src/www/` | Product site: texts in German and English (`content.mjs`), page (`build.mjs`), legal pages |
| `src/doc/nav.mjs` | Which Markdown file becomes which documentation page, in which order |
| `src/api/build.mjs` | API reference from the OpenAPI document |
| `src/lib/` | Markdown rendering, links between the sites, hashed assets, page frames |
| `src/styles/` | Stylesheets in the Amethyst design system (`docs/design/DESIGN_SYSTEM.md`) |
| `src/scripts/` | Copy buttons, search and the page outline |
| `content/doc/` | Pages that exist only on the documentation site (overview, quick start) |
| `static/screens/` | Screenshots of Studio and the Apple apps, with sample data and invented titles |

Brand images, the icons and the font come from where Studio keeps them
(`studio/src/assets/brand/`, `studio/public/`, `@fontsource-variable/mona-sans`),
and the README images from `docs/assets/readme/`, so the sites and the app share one
set.

## Writing for the sites

- A new Markdown file in `docs/` appears on the documentation site once it is listed in
  `src/doc/nav.mjs`. Links between Markdown files keep working: a link to a file that is
  a page goes to that page, any other repository path to GitHub.
- In `content/doc/`, a link that starts with `/` is relative to the repository root, and
  `api:`, `doc:` or `www:` link to a page of that site.
- German texts address the reader with "du" and use the words of
  `docs/design/GLOSSARY.md`; `npm test` fails on "Sie".
- Describe only what `main` can do. Planned work is labelled as planned.
- Screenshots show sample data only: no real film titles, posters or people.
