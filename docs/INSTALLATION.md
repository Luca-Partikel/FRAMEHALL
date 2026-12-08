# Installing FRAMEHALL

> **Status: installs from source; not released.** FRAMEHALL has no release
> yet, so there is no published image and no signed installer. From a source
> checkout the installer checks the system, installs Docker when it is
> missing and deploys FRAMEHALL with an image built locally (see
> [Installing from source](#installing-from-source)). Update, repair, backup,
> restore and uninstall follow with WP-I7 ([TASKS.md](TASKS.md)). The
> production stack can also be set up by hand
> ([DEPLOYMENT.md](DEPLOYMENT.md#manual-setup)).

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

## Installing from source

Until the first release, the installer runs from a checkout and installs an
image built from the same checkout. Use a machine you can reinstall: the
installer is new and only tested on disposable systems so far.

```sh
git clone https://github.com/Luca-Partikel/FRAMEHALL.git
cd FRAMEHALL
docker build --tag framehall-core:local core/   # needs Docker; see below
cd installer
uv sync                                         # https://docs.astral.sh/uv/
sudo .venv/bin/framehall-installer
```

The screens need Textual, which `uv sync` installs; the unattended mode
([below](#without-the-interface)) runs with the system's `python3` alone.
Without Docker, start the installer first: it installs Docker Engine and the
Compose plugin from Docker's APT repository (the repository's signing key is
part of the installer). Build the image afterwards and choose **Continue the
installation**.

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

The installer runs the same checks as `detect`, asks for the settings, shows
the complete plan and asks once more before it changes anything. Then it:

1. installs Docker when it is missing,
2. prepares the data directory with `deploy/scripts/init-data-root.sh`
   (directories with their owners, generated database and Valkey passwords),
3. writes the Compose project to `<data>/config/compose` (the files from
   `deploy/` and a `.env` from the settings),
4. downloads the missing images (pinned by digest),
5. starts the stack with `docker compose up --wait` (migrations run first),
6. checks `/health/ready` the way clients reach FRAMEHALL: over HTTPS with the
   configured name, verified against the internal certificate authority.

At the end it shows the addresses, the root certificate that devices need to
trust, and the one-time **setup token** for creating the first administrator
in the browser (the token appears once on screen and is never logged; until
setup is done Core keeps it in `<data>/config/core/setup-token`).

The installer runs as root and acts on files that decide what root runs, so
it refuses to start when another user could change them:

- the data directory, every directory above it, and its `config`,
  `config/compose` and `config/secrets` directories must belong to root and
  must not be writable by group or others. Existing secret files must belong
  to root or to the service that reads them. A new data directory under
  `/srv` meets this;
- the deployment bundle (`deploy/` of the checkout) and every directory above
  it must belong to root or to the administrator who runs the installer with
  `sudo`, and must not be writable by others. Group write is accepted only
  for that administrator's own private group (as a checkout under umask 002
  has it), not for a group that other accounts belong to.

The finding names the directory and the fix, for example
`chown root:root /srv/framehall && chmod go-w /srv/framehall`.

Values that go into the Compose settings (`.env`) are written single-quoted,
so Compose takes them literally (`$` and `#` included). A newline or other
control character, a single quote, or a `:` in a directory (it would split
Compose's volume definitions) is refused with a finding.

Every run is logged to `/var/log/framehall-installer.log` (root only). The
installer records the settings and its progress in
`/var/lib/framehall-installer/state.json`; it holds no secrets.

### Interrupted installations

Every step can run again without harm: existing directories and passwords
are kept, unchanged files are left alone (a changed one is kept as
`<file>.previous`), present images are not downloaded again and
`docker compose up` converges on the running stack. If an installation stops
(an error, `Escape`, a lost SSH session), start the installer again and
choose **Continue the installation**, or run it without the interface:

```sh
sudo .venv/bin/framehall-installer install --resume
```

A finished installation is never installed over: a second installation into
the same data directory is refused.

### Without the interface

`--yes` installs without the interactive screens. Unset options keep the
defaults the interactive installer proposes; the run prints the findings and
the plan and stops before changing anything if a finding is an error.
This mode needs no Textual, so it also runs with the system's `python3`:

```sh
sudo env PYTHONPATH=src python3 -m framehall_installer install --yes \
    --site-address framehall.local --site-address 192.168.1.20
sudo .venv/bin/framehall-installer install --yes --access direct --core-port 8080 \
    --trusted-proxy 192.168.1.5/32          # behind your own reverse proxy
sudo .venv/bin/framehall-installer install --help   # every option
```

Exit codes: 0 installed, 1 failed (see the log), 3 not started because of
error findings.

The output of unattended runs often ends up in logs (cloud-init,
configuration management, CI), so it names the file with the setup token
(`Setup token: in <data>/config/core/setup-token (root only)`) instead of
printing the token. `--show-setup-token` prints the token itself.

### Previewing

`--preview` walks through the plan and logs what each step would do without
changing anything; it needs no root:

```sh
.venv/bin/framehall-installer install --preview
```

### Testing the installer

The installer changes the system, so its end-to-end test runs only on a
machine that can be thrown away: a fresh VM or a CI runner.
[`installer/tests/e2e/install-on-this-machine.sh`](../installer/tests/e2e/install-on-this-machine.sh)
installs FRAMEHALL with HTTPS and checks it with `curl` against the internal
certificate authority, checks that a second installation is refused,
interrupts and resumes an installation, installs again in direct mode with an
existing media directory, and removes everything at the end. It refuses to
run unless `FRAMEHALL_E2E_DISPOSABLE=yes` is set and stops if an installation
already exists.

On a VM (Debian 12, Debian 13 or Ubuntu 24.04, amd64 or arm64, 2 GiB of
memory, 20 GiB of disk; for example from the distribution's cloud image):

```sh
sudo apt-get install -y git curl python3 ca-certificates
git clone https://github.com/Luca-Partikel/FRAMEHALL.git && cd FRAMEHALL
# Docker: let the installer add it (and continue after building the image),
# or install it from Docker's repository first. Then:
sudo docker build --tag framehall-core:local core/
sudo env FRAMEHALL_E2E_DISPOSABLE=yes installer/tests/e2e/install-on-this-machine.sh
```

Delete the VM afterwards. CI runs the same script on its runner in the
`Installer` workflow (job "Install, resume and remove on the runner") and
installs Docker with the installer's own steps in Debian 12, Debian 13 and
Ubuntu 24.04 containers (job "Install Docker on ...").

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
   the database, run migrations and health checks (implemented, WP-I6).
6. Print the access URL and the one-time setup token for the web onboarding,
   and write an installation log (implemented, WP-I6).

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
