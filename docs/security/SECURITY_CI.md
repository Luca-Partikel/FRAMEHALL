# Security CI

- Work package: WP-SEC2 ([TASKS.md](../TASKS.md) §4.6)
- Owner: Security workstream
- Workflow: [`.github/workflows/security.yml`](../../.github/workflows/security.yml)
- Related risks: [THREAT_MODEL.md](THREAT_MODEL.md) SUP-01 to SUP-06, CONT-04

## 1. What runs

The `Security` workflow runs on every pull request, on every push to `main`,
weekly on Monday at 05:23 UTC (new advisories appear without code changes)
and on demand.

| Job | Tool | Scope | Fails when |
| --- | --- | --- | --- |
| Python dependencies and security tests | `pip-audit` 2.10.1 | Every package in `core/uv.lock` (runtime and development groups), exported with hashes | A known vulnerability affects a locked version, or a package cannot be audited (`--strict`) |
| | `pytest tests/security` | License check, threat model register, workflow hardening rules (§3–§5) | Any check fails |
| Studio dependencies | `npm audit` | `studio/package-lock.json`, once Studio exists (WP-F1); skipped with a notice until then | An advisory of severity high or critical |
| Secret scanning | gitleaks 8.30.1 (release archive pinned by SHA-256) | The full git history of the checked-out ref | A secret is detected; output is redacted |
| CodeQL | `github/codeql-action` 4.39.5, `security-extended` queries | `actions` (workflows) and `python`; `javascript-typescript` is added automatically once `studio/package.json` exists | Analysis errors. Alerts appear under Security → Code scanning; they block merges only once the owner adds the ruleset in §7 |

Container image scanning is not active yet: there is no image until WP-I2
(see §8).

The same checks run locally:

```sh
cd core
uv export --locked --format requirements-txt --no-emit-project --all-groups \
  --output-file /tmp/requirements.txt
uvx --from "pip-audit==2.10.1" pip-audit --requirement /tmp/requirements.txt \
  --require-hashes --disable-pip --strict
uv run pytest tests/security
gitleaks git --redact .            # with gitleaks installed locally
```

## 2. Pinning of tools and actions

- Actions are referenced by full commit SHA with the version in a comment.
  `tests/security/test_workflows.py` fails for any workflow that uses a tag
  or branch. To update an action, look up the commit of the new tag
  (`git ls-remote https://github.com/<owner>/<repo> 'refs/tags/<tag>^{}'`,
  or the tag itself for lightweight tags) and change SHA and comment
  together.
- gitleaks is downloaded from its GitHub release and checked against the
  SHA-256 from the release's `checksums.txt`, stored in the workflow. Update
  version and checksum together.
- `pip-audit` is installed by exact version with `uvx`; its own dependencies
  are resolved at run time. It runs without access to secrets and with a
  read-only token.

Moved tags are a real attack: in March 2026 most tags of
`aquasecurity/trivy-action` were force-pushed to malicious commits that
stole CI secrets (CVE-2026-33634). Workflows pinned to commit SHAs were not
affected.

## 3. Dependency license check

`core/tests/security/test_dependency_licenses.py` reads the installed
metadata of every package in the runtime dependency closure of `framehall`
(development tools are not distributed and are not checked) and requires a
license that can be combined with the AGPL-3.0
([ADR-0013](../adr/0013-license.md)).

- Licenses come from the SPDX `License-Expression` field, then the legacy
  `License` field, then trove classifiers that name exactly one license.
- `OR` needs one allowed choice, `AND` needs all, `WITH <exception>` is
  judged by its license.
- Allowed SPDX identifiers: 0BSD, AGPL-3.0-only, AGPL-3.0-or-later,
  Apache-2.0, BSD-2-Clause, BSD-3-Clause, BSL-1.0, CC0-1.0,
  GPL-3.0-or-later, HPND, ISC, LGPL-2.1-or-later, LGPL-3.0-only,
  LGPL-3.0-or-later, MIT, MIT-0, MIT-CMU, MPL-2.0, PSF-2.0, Python-2.0,
  Unlicense, Zlib.
- Anything else, and any package whose metadata does not state its license
  clearly, fails the test. Security reviews it and either records the
  result in `REVIEWED` in the test (SPDX expression, reason, date) or
  rejects the dependency. Workstreams adding a dependency mention its
  license in the pull request (engineering rules: a reason for every new
  dependency).

Current result (2026-12-08): 29 runtime packages, all MIT, BSD-3-Clause,
Apache-2.0 or PSF-2.0 (alone or in combination); nothing in `REVIEWED`.

## 4. Threat model register

`core/tests/security/test_threat_model.py` (WP-SEC1) keeps the risk tables
in [THREAT_MODEL.md](THREAT_MODEL.md) consistent: ratings follow the matrix,
every High and Critical risk has an owner work package that exists, and the
summary register matches.

## 5. Workflow hardening rules

`core/tests/security/test_workflows.py` checks every file in
`.github/workflows/`:

1. Third-party actions are pinned to a full commit SHA (container actions to
   an image digest).
2. No `pull_request_target` or `workflow_run` triggers.
3. Top-level `permissions` are declared and read-only; jobs that need write
   access (for example `security-events: write` for CodeQL) request it
   themselves.
4. Every `actions/checkout` step sets `persist-credentials: false`.
5. Untrusted event text (pull request and issue titles and bodies, comment
   bodies, branch names, commit messages) is passed to scripts only through
   `env:` variables, never expanded inside `run:` or action inputs.

These rules apply to all workstreams' workflows; a workflow that needs an
exception is discussed with Security first.

## 6. Triage

| Finding | First response | Action |
| --- | --- | --- |
| Committed secret | Same day | Revoke and rotate the secret first, then remove it. Removing it from history needs the owner's approval (history of `main` is not rewritten otherwise); a revoked secret may stay in history. |
| Critical or high vulnerability in a runtime dependency | Within 7 days | Upgrade, or document why FRAMEHALL is not affected and suppress (below). |
| Medium or low vulnerability, or a development-only dependency | Within 30 days or at the next dependency update | Upgrade or suppress with reason. |
| CodeQL alert | Within 14 days | Fix with a regression test, or dismiss in the Security tab with the reason ("false positive", "used in tests") and a one-line justification. |
| License failure | Before merge | Review the license; record it in `REVIEWED` or replace the dependency. |

Suppressions are explicit and visible in review:

- `pip-audit`: add `--ignore-vuln <ID>` to the workflow step with a comment
  giving the reason, the date and a review date at most 90 days ahead.
- gitleaks: confirmed false positives are listed by fingerprint in
  `.gitleaksignore` at the repository root (CTO-owned path; Security
  proposes the entry with the reason).
- `npm audit`: fix through dependency updates or `overrides`; there is no
  silent ignore list.

Security vulnerabilities in FRAMEHALL itself follow [SECURITY.md](../../SECURITY.md)
and are never discussed in public issues before a fix.

## 7. Repository settings (owner only)

Hosted sessions cannot change GitHub settings; the owner sets these once:

1. **Code security → Private vulnerability reporting:** enable (needed for
   SECURITY.md, WP-SEC5).
2. **Code security → Secret scanning** and **Push protection:** enable (free
   for public repositories). This complements the gitleaks job and blocks
   pushes that contain known token formats.
3. **Code security → Code scanning:** keep "default setup" disabled; this
   workflow uses the advanced setup, and GitHub refuses results from an
   advanced setup while the default setup is on.
4. **Dependabot alerts:** enable (alerts only; update pull requests are
   optional).
5. **Rules → Rulesets** for `main`: require a pull request, require the
   status checks `Attribution and secrets`,
   `Python dependencies and security tests`, `Secret scanning`, the
   `CodeQL` jobs, `API flows` and the result job of each module workflow
   (`Core result`, `Studio result`, `Installer result`, `Deploy result`,
   `Apple result`, `Website result`; the full list is in docs/testing/TEST_STRATEGY.md §7),
   require code scanning results without high or critical alerts, and
   block force pushes and deletion (threat model SUP-06).

## 8. Planned additions

| Addition | When | Notes |
| --- | --- | --- |
| Container image scanning | When `core/Dockerfile` exists (WP-I2) | Build the image in the job and scan it for high and critical vulnerabilities with a scanner pinned by version and checksum (binary) or by image digest; never through a mutable action tag (§2). |
| Studio license check | When Studio exists (WP-F1) | Same allowlist as §3 for production npm dependencies. |
| Configuration scanning of Dockerfiles and Compose files | With WP-I2 and WP-I3 | Root user, missing healthchecks, published data-service ports (threat model CONT-01, CONT-02). |
| SBOM and image signing | WP-SEC8 (proposed) | Part of release integrity. |
