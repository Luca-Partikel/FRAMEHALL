# Installing FRAMEHALL

> **Status: no installer yet.** FRAMEHALL has not been released and cannot be
> installed for regular use. The installer is in development (Phase 6, WP-I1
> to WP-I7 in [TASKS.md](TASKS.md)): its read-only system check and an
> interactive preview that shows the complete installation plan exist (see
> [Checking a system](#checking-a-system) and
> [Previewing the installation](#previewing-the-installation)). The production
> stack can be set up by hand ([DEPLOYMENT.md](DEPLOYMENT.md#manual-setup)).

## Checking a system

The installer's detection library (WP-I4) already runs on its own. It only
reads the system and changes nothing:

```sh
git clone https://github.com/Luca-Partikel/FRAMEHALL.git
cd FRAMEHALL/installer
sudo env PYTHONPATH=src python3 -m framehall_installer detect
```

It needs Python 3.11 or newer (Debian 12 and 13 ship it; on Ubuntu 22.04 use
the `python3.11` package). It reports the operating system and its support
level, CPU, memory, disks, filesystems, free space for `/srv/framehall`,
network addresses, ports 80, 443 and 8080, Docker and Compose, Caddy, GPUs and
traces of an existing installation. Details:
[installer/README.md](../installer/README.md).

Supported systems: Debian 12 and 13 on amd64 or arm64. Ubuntu LTS 22.04 or
newer and other Debian derivatives are best effort (expected to work, not
tested). Provisional minimums until measurements on real systems exist:
Docker Engine 26.1 and Compose 2.26, 1 GiB of memory (2 GiB recommended), and
5 GiB free for the data directory without media (20 GiB recommended).

## Previewing the installation

The interactive installer (WP-I5) runs the same checks, asks for the
settings and shows every step it would take. This version changes nothing:
its last step is a preview that logs what each step would do. The executor
follows with WP-I6.

```sh
cd FRAMEHALL/installer
uv sync
sudo .venv/bin/framehall-installer
```

- **Install FRAMEHALL** uses the recommended settings: data in
  `/srv/framehall`, HTTPS through FRAMEHALL's Caddy with its own certificate
  authority, the host name and every LAN address of the server
  ([ADR-0015](adr/0015-https-by-default.md)).
- **Custom installation** adds a storage step (data directory, separate
  media directory such as a NAS share) and a network step (public
  certificate for a domain, ports, or the direct port mode behind your own
  reverse proxy or with plain HTTP as an explicit opt-in).
- **Check this system** only shows what the installer found.

The review lists every finding: errors (with the fix) block the
installation, warnings need attention. `F1` opens help for the current
screen, `Escape` goes back and `Ctrl+Q` quits.

## Planned installer

Decision: [ADR-0011](adr/0011-installer.md). The installer is an interactive
terminal application (Python with Textual) for Debian stable.

### Planned flow

1. Analyse the system: operating system and version, CPU, RAM, architecture,
   disks, filesystems, mount points, free space, network interfaces, Docker
   and Compose, Caddy, existing FRAMEHALL installations, port conflicts,
   hardware acceleration.
2. Validate prerequisites and choose a mode: standard, advanced, existing
   Docker server, update, repair, backup, restore, diagnostics, uninstall.
3. Configure storage: media, database, transcode cache, downloads and backups,
   with checks for free space, write permissions, filesystem and mount points.
4. Configure networking: local network only, own domain, existing reverse
   proxy, or FRAMEHALL-managed Caddy.
5. Show the complete plan for review, then deploy pinned images, initialise
   the database, run migrations and health checks.
6. Print the access URL and the one-time setup token for the web onboarding,
   and write an installation log.

Principles: existing configuration is never overwritten without explicit
confirmation, every action is logged, and uninstalling keeps media and
backups by default.

### Planned distribution

Decision: [ADR-0011](adr/0011-installer.md). Nothing below works yet: there is
no release and no release key.

- **Format:** one file, `framehall-installer-<version>.pyz`, for amd64 and
  arm64. It runs with the system's `python3` (3.11 or newer) and is built
  reproducibly, so anyone can rebuild a release and compare checksums.
- **Signature:** every release has `SHA256SUMS` and `SHA256SUMS.minisig`, a
  minisign signature made with the FRAMEHALL release key. The public key will
  be published in the repository and on framehall.de. CI also attaches build
  provenance (GitHub artifact attestations).
- **Inspect before running (always available):**

  ```sh
  apt install minisign                        # Debian 12 and 13
  # download framehall-installer-<version>.pyz, SHA256SUMS and
  # SHA256SUMS.minisig from the release page, then:
  minisign -Vm SHA256SUMS -P <release public key>
  sha256sum --check --ignore-missing SHA256SUMS
  unzip -l framehall-installer-<version>.pyz  # a zip archive: list or unpack it to read the code
  sudo python3 framehall-installer-<version>.pyz
  ```

- **One-line bootstrap (only after the first signed release):**
  `curl -fsSL https://get.framehall.de | sh`. The bootstrap installs
  `python3` and `minisign` with `apt` if needed (after asking), verifies the
  signature and checksum of the installer, and runs nothing it downloaded
  before both checks pass. This is an intended distribution pattern, not a
  working command today.

## After installation (planned)

The web onboarding wizard guides through server name, administrator account,
profiles, storage, network, domain, transcoding, hardware acceleration,
libraries, metadata providers, Source Manager, automation rules, backups and a
final health check, then opens FRAMEHALL Studio.
