# ADR-0011: Installer technology, distribution and signing

- Status: Accepted
- Date: 2026-12-08 (TUI framework); distribution and signing decided 2026-12-08 (WP-I1)
- Owner: Installer/DevOps

## Context

The installer turns a Debian server into a running FRAMEHALL installation. It
runs as root, so the way it reaches the server must be at least as
trustworthy as the Debian packages it installs. Constraints:

- Targets: Debian 12 (`python3` 3.11) and Debian 13 (`python3` 3.13) on amd64
  and arm64; Ubuntu LTS best effort.
- No mandatory central FRAMEHALL service: a release must be verifiable with
  files and a public key alone.
- An inspect-before-run path must always exist; the one-line bootstrap comes
  only after signed releases exist.
- The project is maintained by a small team: few moving parts, no
  infrastructure that needs constant care.

## Decision

### TUI and code structure (unchanged)

- Python with Textual (MIT) for the interactive TUI; detection and planning
  logic is a plain library with unit tests, the TUI is a thin layer on top
  (`installer/`, detection implemented in WP-I4).
- The installer never overwrites existing configuration (Caddy, Docker,
  firewall) without explicit confirmation, writes a log of every action, and
  preserves media and backups on uninstall by default.

### Distribution format: a deterministic Python zipapp

- Each release ships `framehall-installer-<version>.pyz`: a standard-library
  `zipapp` containing the `framehall_installer` package and its runtime
  dependencies, started with the system's `python3` (3.11 or newer).
- **Runtime dependencies must be pure Python** (`py3-none-any` wheels). Then
  one file serves amd64 and arm64. Textual 8.2.8 and all its dependencies
  meet this today (textual, rich, pygments, markdown-it-py, mdit-py-plugins,
  linkify-it-py, mdurl, platformdirs, typing-extensions). The build fails if
  a native extension (`.so`) enters the archive.
- **The build is reproducible**: dependencies come from the lock file, entries
  are sorted, timestamps fixed (`SOURCE_DATE_EPOCH`), permissions normalised.
  Anyone can rebuild a release and compare the SHA-256.
- Python comes from Debian (security updates through `apt`). The bootstrap
  installs `python3` with `apt` when it is missing.

### Signing: minisign over a checksum list, build provenance from CI

- Every release has `SHA256SUMS` listing the installer `.pyz`, the bootstrap
  script and the Compose bundle, and `SHA256SUMS.minisig`, a
  [minisign](https://jedisct1.github.io/minisign/) (Ed25519) signature.
- The release public key is published in the repository, on framehall.de and
  embedded in the bootstrap. The secret key is generated and kept by the
  owner offline (encrypted with a passphrase, offline backup), never as a CI
  secret.
- Release flow: the release workflow builds the artifacts and `SHA256SUMS`
  and adds GitHub artifact attestations (Sigstore, keyless, tied to the
  workflow run) as build provenance. The owner verifies the attestation (or
  rebuilds), signs `SHA256SUMS` locally with minisign and uploads the
  signature. Only then is the release published.
- Container images are published to GHCR and referenced **by digest** in the
  Compose files inside the signed release, so the minisign signature also
  covers the exact images. Images additionally get keyless cosign signatures
  for users who verify them directly.
- Verification on the server needs only `minisign` (Debian package: 0.11 in
  Debian 12, 0.12 in Debian 13) and `sha256sum` (coreutils).
- Key rotation: the new public key is announced in a release signed with the
  old key; the bootstrap and the installer carry the list of accepted keys.

### Bootstrap and inspect-before-run

- `install.sh` is a short POSIX shell script, signed like every artifact. It
  checks for root, Debian/apt and the architecture, installs `python3` and
  `minisign` with `apt` if missing (asking first), downloads `SHA256SUMS`,
  its signature and the `.pyz` from the GitHub release, verifies the
  signature with the embedded key and the checksum, and only then runs the
  installer. It never runs anything it downloaded before the signature and
  checksum check passed, and it stops on any verification failure.
- The documented inspect-before-run path does the same by hand: download,
  `minisign -Vm SHA256SUMS -P <key>`, `sha256sum --check --ignore-missing
  SHA256SUMS`, read, run `python3 framehall-installer-<version>.pyz`.
- `curl -fsSL https://get.framehall.de | sh` becomes available only after the
  first signed release, as a redirect to the signed `install.sh` of the
  latest release. Until then no such command is published.
- Self-update of the installer uses the same verification.

## Alternatives considered

Measured on 2026-12-08 on an x86_64 VM with a prototype that starts a
Textual app headless (`App.run_test()`, one click) and runs the WP-I4
detection. The zipapp ran on the `python:3.11-slim-bookworm` and
`python:3.13-slim-trixie` images (Debian 12 and 13 userland); the PyInstaller
binary was built on `python:3.11-bookworm` (glibc 2.36) and ran on
`debian:12`, `debian:13` and `ubuntu:24.04`.

| | Zipapp (chosen) | PyInstaller one-file |
| --- | --- | --- |
| Size | 2.65 MB | 22.2 MB |
| Artifacts | one for amd64 and arm64 | one per architecture, built on the oldest supported glibc |
| Two builds of the same input | identical SHA-256 | different SHA-256 |
| Wall time of the probe (3 runs) | 1.8–2.5 s | 0.8–0.9 s |
| `/tmp` mounted `noexec` | works | fails: `error while loading shared libraries: libz.so.1: failed to map segment` |
| Python security fixes | from Debian | rebuild and re-release for every CPython fix |

- **PyInstaller / Nuitka binaries:** no Python needed on the host and faster
  start, but per-architecture builds, a bundled interpreter we must keep
  patched, no reproducible builds without extra work, and one-file binaries
  break on hardened hosts with `noexec` `/tmp`. Nuitka (not measured) adds a C
  toolchain and long builds with the same distribution drawbacks.
- **pip/pipx from PyPI:** small, but adds `pipx`, a second trust root (the
  PyPI account) and network access to PyPI during installation; Debian
  marks its system Python as externally managed (PEP 668).
- **uv tool with a downloaded Python:** fast and convenient, but a third-party
  binary and interpreter downloaded at install time.
- **Installer in a container:** needs Docker before the installer can run
  (installing Docker is one of its jobs), and inspecting the host from a
  container needs host PID and network namespaces, the host filesystem and
  the Docker socket: the opposite of least privilege, and the detection would
  see a distorted system.
- **Debian package in a FRAMEHALL APT repository:** native signing and updates
  through `apt`, but needs a hosted repository and its own key handling.
  Reconsidered for 1.0, when update traffic justifies it; the zipapp can be
  wrapped in a `.deb` without changes.
- **Sigstore only (cosign keyless) for the bootstrap:** no long-lived key, but
  verification needs `cosign` or a recent `gh` on the server and the Sigstore
  trust root (fetched online). Kept for provenance and images, not as the
  mandatory check.
- **OpenPGP (`gpgv`):** available, but complex key handling and output for a
  single-purpose signature; minisign is simpler to use and to audit.
- **Bash + whiptail/dialog, Go + Bubble Tea, Rust + Ratatui** for the TUI:
  unchanged from the original decision (hard to test, or a second language).

## Consequences

- The installer's runtime dependencies stay pure Python; a dependency with
  native code needs a new decision.
- Start-up is about two seconds slower than a native binary; acceptable for an
  installer that runs occasionally.
- Follow-up work (release work package): deterministic `.pyz` build script
  with a native-extension check, `release.yml` with artifact attestations,
  `install.sh`, CI job that runs the built `.pyz` on Debian 12 and 13 with
  Debian's own `python3`, release documentation.
- **Owner actions before the first release:** generate the release key pair
  with minisign on the Mac (`minisign -G`), keep the encrypted secret key and
  an offline backup, add the public key to the repository, and decide where
  `get.framehall.de` is served from (a static redirect is enough).
- If the owner prefers unattended releases, signing can move to CI with the
  key in a protected GitHub environment that requires the owner's approval;
  that trades key exposure for convenience and needs an ADR update.
