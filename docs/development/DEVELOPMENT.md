# Development guide

How to set up a FRAMEHALL development environment and run the checks. Module
specific details live in each module's README (for Core:
[core/README.md](../../core/README.md)).

## Tools

| Tool | Needed for | Notes |
| --- | --- | --- |
| Git | everything | Hooks in `.githooks/` must be active |
| Python 3.13 and [uv](https://docs.astral.sh/uv/) | `core/`, `installer/` | uv installs the Python version and the locked dependencies |
| Python 3.11+ (`python3`) | git hooks and policy checks | Standard library only |
| Docker Engine with Compose | PostgreSQL and Valkey for development and tests | `deploy/compose.dev.yaml` |
| Node.js 22 | `studio/` | npm installs the locked dependencies |
| macOS with Xcode | `apple/` (Phases 7 and 8) | Not available in Linux environments |

## Clone setup

```sh
git clone https://github.com/Luca-Partikel/FRAMEHALL.git
cd FRAMEHALL
git config core.hooksPath .githooks
```

Contributors commit with their own identity. Project agents and workstream
clones follow the identity and signing setup in
[CLEAN_DEVELOPMENT_POLICY.md](CLEAN_DEVELOPMENT_POLICY.md) §4.

Verify before the first commit:

```sh
git config --get core.hooksPath    # .githooks
git var GIT_AUTHOR_IDENT
```

## Everyday commands

```sh
# repository policy checks (no dependencies)
python3 -m unittest discover -s tools/tests
python3 tools/attribution_check.py files $(git ls-files)
python3 tools/attribution_check.py commits origin/main..HEAD

# backing services for Core
docker compose -f deploy/compose.dev.yaml up -d

# Core (run inside core/)
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest
uv run alembic upgrade head
uv run framehall serve

# Installer (run inside installer/)
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest

# Studio (run inside studio/)
npm ci
npm run check      # types, lint, format, unit tests
npm run build
npm run e2e        # Playwright, after npx playwright install chromium
```

The test suite needs PostgreSQL and a Redis-compatible server; see
[core/README.md](../../core/README.md) for the connection settings it uses.

## Policy checks

- `tools/attribution_check.py` rejects AI attribution in commit messages,
  pull request text and files. Modes: `message`, `text`, `files`, `staged`,
  `commits`. Paths that must quote forbidden forms are listed in
  `.attribution-allowlist`; every change to that file is reviewed.
- `tools/secret_check.py` blocks high-confidence secrets (private keys, API
  tokens) in staged files.
- `.githooks/commit-msg` and `.githooks/pre-commit` run both checks; CI runs
  them again in the `Repository policy` workflow.

Rules and rationale: [CLEAN_DEVELOPMENT_POLICY.md](CLEAN_DEVELOPMENT_POLICY.md).

## Engineering rules

The rules every contributor and automated agent follows (policy summary,
layout and ownership, commands, working rules) are in
[ENGINEERING_RULES.md](ENGINEERING_RULES.md). Workstream ownership and work
packages: [docs/TASKS.md](../TASKS.md).

AI assistant instruction and settings files are kept in the local clone only.
They are listed in `.gitignore`, and the policy checks reject them if they are
staged or pushed.

## Agent environment notes

Verified facts about the hosted environments project agents run in:

- Hosted cloud threads run in Linux containers. Xcode is not available there;
  Apple work runs on the owner's Mac.
- The Docker daemon may not be running; start it before using Docker
  (for example `dockerd > /tmp/dockerd.log 2>&1 &` as root).
- Docker Hub image pulls can be rate-limited (HTTP 429). Retry later or use
  locally installed services for tests.
- Hosted sessions cannot change GitHub repository settings.
- Pull requests and comments created through an AI tool's GitHub integration
  are labelled by GitHub with the tool's name, and the integration can append a
  footer to pull request descriptions. The owner therefore decided that hosted
  sessions have no GitHub write access: they hand over git bundles, and every
  push, pull request and merge runs on the owner's Mac with the owner's own
  login. See [CLEAN_DEVELOPMENT_POLICY.md](CLEAN_DEVELOPMENT_POLICY.md) §6 and
  [TASKS.md](../TASKS.md) §2.
