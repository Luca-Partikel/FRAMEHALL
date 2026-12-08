# Security Policy

FRAMEHALL is self-hosted software that stores accounts, media libraries and
viewing history on servers its users operate. We take security reports
seriously and appreciate responsible disclosure.

## Supported versions

FRAMEHALL has not published a release yet. Until the first release, only the
`main` branch is supported and security fixes land there.

| Version | Supported |
| --- | --- |
| `main` (unreleased) | Yes |
| Releases | None published yet |

Policy from the first release on (it will be reflected in the table above):

- **Before 1.0:** only the latest release receives security fixes. Upgrade
  to it to get a fix.
- **From 1.0:** the latest minor release receives all security fixes; the
  previous minor release receives fixes for critical and high severity
  issues for three months after its successor is published.
- Fixes are published as new patch releases. Container images are rebuilt
  for supported releases when a base image or dependency fix is relevant.

## Reporting a vulnerability

**Do not open a public issue, discussion or pull request for a security
problem**, and do not post details in chats or social media before a fix is
available.

- **Preferred:** GitHub private vulnerability reporting: "Report a
  vulnerability" on the repository's Security tab
  (https://github.com/Luca-Partikel/FRAMEHALL/security). The button appears
  only after the maintainer enables the feature in the repository settings;
  it is not enabled yet at the time of writing.
- **Until then:** contact the maintainer, Luca-Partikel, privately using the
  contact options on the GitHub profile https://github.com/Luca-Partikel, and
  ask for a private channel before sending details. A dedicated security
  e-mail address will be listed here once it exists.

Please include:

- the affected component (Core API, worker, Studio, installer, Apple apps,
  deployment files) and the commit or version;
- a description of the issue and its impact;
- steps to reproduce or a proof of concept;
- any known mitigations or workarounds;
- whether and how you would like to be credited.

## How reports are handled

These are goals, not guarantees, for a small volunteer-run project:

| Step | Target |
| --- | --- |
| Acknowledgement of the report | within 7 days |
| Initial assessment (validity, affected versions, severity) | within 14 days |
| Fix or mitigation available | critical: 30 days, high: 60 days, medium and low: 90 days |
| Public disclosure | after the fix is released, on a date agreed with the reporter, normally within 90 days of the report |

1. **Triage.** The maintainers reproduce the issue in a private GitHub
   security advisory, rate it with CVSS v4.0 and keep the reporter informed.
2. **Fix.** The fix is developed in the advisory's private fork or a private
   branch, with a regression test, and reviewed before it is merged.
3. **Release.** A patch release is published; release notes name the fixed
   issue without exploit details.
4. **Disclosure.** The advisory is published with affected and fixed
   versions, a CVE identifier requested through GitHub when the issue
   warrants one, and credit to the reporter if they want it.

If a vulnerability is already public or actively exploited, the maintainers
publish a mitigation as quickly as possible, even before a complete fix.

## Good-faith research

We will not pursue or support legal action against people who research and
report vulnerabilities in good faith under this policy, as long as they:

- test only against installations they own or are explicitly allowed to
  test;
- do not access, modify or delete data that is not theirs, and stop and
  report as soon as they could;
- do not degrade service for others (no denial-of-service testing against
  installations they do not own);
- give the maintainers reasonable time to fix the issue before disclosure.

This statement does not authorise testing systems operated by third parties
and cannot waive the rights of anyone else.

## Scope

In scope:

- the code in this repository: Core server and worker, Studio, installer,
  Apple apps, deployment files and CI workflows;
- insecure defaults in the configuration this repository ships;
- release artefacts built from this repository (container images,
  installer packages) once they exist.

Out of scope:

- vulnerabilities in third-party services or dependencies that are not
  caused by how FRAMEHALL uses them (please report those upstream; tell us
  if FRAMEHALL is affected);
- servers operated by third parties, and social engineering or physical
  attacks;
- denial of service through excessive traffic against an installation you
  do not own;
- findings that require an attacker who already has root on the host or
  access to the Docker daemon.

## Security updates

FRAMEHALL does not contact a central service, so it cannot notify you by
itself. Watch the repository's releases and security advisories on GitHub
to hear about fixes.

## Security design

- Threat model: [docs/security/THREAT_MODEL.md](docs/security/THREAT_MODEL.md)
- Authentication, session and authorisation requirements:
  [docs/security/AUTH_REQUIREMENTS.md](docs/security/AUTH_REQUIREMENTS.md)
- Security checks in CI and triage of their findings:
  [docs/security/SECURITY_CI.md](docs/security/SECURITY_CI.md)
- Architecture: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md);
  [ADR-0006](docs/adr/0006-authentication-and-sessions.md) (authentication,
  sessions and authorisation) and
  [ADR-0015](docs/adr/0015-https-by-default.md) (HTTPS by default)
