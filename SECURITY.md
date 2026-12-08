# Security Policy

FRAMEHALL is self-hosted software that stores accounts, media libraries and
viewing history on servers its users operate. We take security reports
seriously and appreciate responsible disclosure.

This is the initial policy. The Security workstream extends it as the project
matures (see [docs/TASKS.md](docs/TASKS.md), WP-SEC5).

## Supported versions

FRAMEHALL has not published a release yet. Only the `main` branch is
supported; security fixes land there. A version support table will be added
with the first release.

| Version | Supported |
| --- | --- |
| `main` (unreleased) | Yes |
| Releases | None published yet |

## Reporting a vulnerability

**Do not open a public issue, discussion or pull request for a security
problem.**

- **Preferred:** GitHub private vulnerability reporting ("Report a
  vulnerability" on the repository's Security tab). This option appears only
  after the maintainer enables it in the repository settings; it is not
  enabled yet at the time of writing.
- **Until then:** contact the maintainer, Luca-Partikel, privately using the
  contact options on the GitHub profile https://github.com/Luca-Partikel, and
  ask for a private channel before sending details.

Please include:

- the affected component (Core API, Studio, installer, apps, deployment files)
  and commit or version;
- a description of the issue and its impact;
- steps to reproduce or a proof of concept;
- any known mitigations or workarounds;
- whether and how you would like to be credited.

## What to expect

These are goals, not guarantees, for a small volunteer-run project:

- acknowledgement of your report within 7 days;
- an initial assessment within 14 days;
- coordinated disclosure: a fix or mitigation before details are published,
  with a disclosure date agreed with you, normally within 90 days of the
  report.

## Scope

In scope:

- the code in this repository (Core server and worker, Studio, installer,
  Apple apps, deployment files);
- insecure defaults in the configuration this repository ships.

Out of scope:

- vulnerabilities in third-party services or dependencies that are not caused
  by how FRAMEHALL uses them (please report those upstream; tell us if
  FRAMEHALL is affected);
- servers operated by third parties, and social engineering or physical
  attacks;
- denial of service through excessive traffic against an installation you do
  not own.

Never test against FRAMEHALL installations that you do not own or have
explicit permission to test.

## Security design

The security architecture is described in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and
[ADR-0006](docs/adr/0006-authentication-and-sessions.md) (authentication,
sessions and authorisation). A threat model is planned in `docs/security/`
(WP-SEC1).
