# Contributing to FRAMEHALL

Thank you for your interest in FRAMEHALL. The project is in early
development: the architecture and the server foundation are being built, so
expect larger changes and ask before starting big pieces of work.

Please read the [Code of Conduct](CODE_OF_CONDUCT.md) first. Security
problems are never reported in public issues; see [SECURITY.md](SECURITY.md).

## Where to start

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) – how the system fits together
- [docs/DECISIONS.md](docs/DECISIONS.md) – architecture decision records
- [docs/ROADMAP.md](docs/ROADMAP.md) and [docs/TASKS.md](docs/TASKS.md) – what is
  planned, who owns which area, and the acceptance criteria of each work package
- [docs/development/DEVELOPMENT.md](docs/development/DEVELOPMENT.md) – setting
  up a development environment
- [docs/testing/TEST_STRATEGY.md](docs/testing/TEST_STRATEGY.md) – which tests
  a change needs, test data rules and how to report results

## Issues

- Search existing issues before opening a new one.
- Bug reports: what you did, what you expected, what happened, versions, and
  logs with secrets removed.
- Feature requests: describe the problem you want solved, not only the
  solution. Larger changes start as an issue or an ADR proposal
  (`docs/adr/0000-template.md`) so the design can be agreed first.

## Setting up your clone

The repository ships git hooks that check commit messages and staged files.
Activating them is mandatory:

```sh
git clone https://github.com/Luca-Partikel/FRAMEHALL.git
cd FRAMEHALL
git config core.hooksPath .githooks
```

Commit with your own name and e-mail address. Never use another person's
identity or the identity of a tool.

The hooks need `python3` (3.11 or later) and nothing else.

## Branches and commits

- Branch from the latest `main`: `<area>/<topic>`, for example
  `backend/auth-sessions`, `studio/design-tokens` or `docs/install-guide`.
- Conventional commit messages: `type(scope): concise description`.
  Types: `feat`, `fix`, `refactor`, `docs`, `test`, `chore`, `ci`, `build`,
  `perf`, `security`. The scope is the module, for example `core`, `auth`,
  `studio`, `installer`.
  - `feat(core): add media library management`
  - `fix(streaming): handle interrupted playback`
- Keep commits focused; explain the reason for a change in the body when it
  is not obvious.
- Never bypass the hooks (`--no-verify`).

## Pull requests

- One topic per pull request; rebase on `main` before asking for review.
- Fill in every section of the template: **Summary**, **Technical details**,
  **Testing** (the exact commands you ran and their real results),
  **Risks**, and **Screenshots** for UI changes.
- Never write that something passes unless you ran it. Report failures with
  their output.
- Changes to shared contracts (API conventions, database conventions, job and
  event interfaces) need an ADR or an update to an existing one.
- New dependencies need a short justification in the PR description.

## Required local checks

Run these before opening a pull request:

```sh
# repository policy checks (standard library only)
python3 -m unittest discover -s tools/tests
python3 tools/attribution_check.py commits origin/main..HEAD
```

For changes in `core/` (run inside `core/`, see [core/README.md](core/README.md)):

```sh
uv sync
uv run ruff check .
uv run ruff format --check .
uv run mypy
docker compose -f ../deploy/compose.dev.yaml up -d   # PostgreSQL and Valkey for the tests
uv run pytest
```

Other components (`studio/`, `installer/`, `apple/`) document their own checks
in their README files once they exist. CI runs the same checks on every pull
request.

## Clean repository policy

FRAMEHALL keeps its history and files free of AI tool attribution. Do not add
co-author trailers naming AI tools, session or project links of AI services,
tool footers or signatures, statements that a tool wrote or helped write the
change, machine-readable attribution markers, or promotional links for AI
products to commits, pull requests, code, comments or documentation. The git
hooks and CI reject such content. Copyright notices, license texts and real
human co-authors are of course fine.

The full policy, including what is allowed, is in
[docs/development/CLEAN_DEVELOPMENT_POLICY.md](docs/development/CLEAN_DEVELOPMENT_POLICY.md).

## License of contributions

FRAMEHALL is licensed under the GNU Affero General Public License v3 (see
[LICENSE](LICENSE) and [ADR-0013](docs/adr/0013-license.md)). By submitting a
contribution you agree that it is licensed under the same terms as the
project (inbound = outbound). There is no contributor license agreement. Only
submit work you have the right to contribute.

The FRAMEHALL name and logo are not covered by the software license.
