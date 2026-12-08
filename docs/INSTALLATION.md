# Installing FRAMEHALL

> **Status: installs from source; not released.** FRAMEHALL has no release
> yet, so there is no published image and no signed installer. From a source
> checkout the installer checks the system, installs Docker when it is
> missing and deploys FRAMEHALL with an image built locally (see
> [Installing from source](#installing-from-source)). Backups, restores,
> updates with automatic rollback, repair, diagnostics and uninstall run on
> the command line ([Maintaining an installation](#maintaining-an-installation)).
> The production stack can also be set up by hand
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
Docker Engine 28.0 and Compose 2.26, 1 GiB of memory (2 GiB recommended), and
5 GiB free for the data directory without media (20 GiB recommended).

Docker Engine 28.0 is the first that keeps containers on FRAMEHALL's internal
networks away from services on the server, so the installer refuses an older
Engine; so do `update` and `repair`, because an older Engine would start the
new version with the networks open to the server again. Debian 13's own `docker.io` package (26.1) is older: remove it
(`apt remove docker.io`) and run the installer again, which then installs the
current Docker Engine from Docker's APT repository, as it does on a system
without Docker.

## Installing from source

Until the first release, the installer runs from a checkout and installs an
image built from the same checkout. Use a machine you can reinstall: the
installer is new and only tested on disposable systems so far.

```sh
git clone https://github.com/Luca-Partikel/FRAMEHALL.git
cd FRAMEHALL
docker build --tag framehall-core:local --file core/Dockerfile .   # needs Docker; see below
cd installer
uv sync                                         # https://docs.astral.sh/uv/
sudo .venv/bin/framehall-installer
```

The screens need Textual, which `uv sync` installs; the unattended mode
([below](#without-the-interface)) runs with the system's `python3` alone.
Without Docker, start the installer first: it installs Docker Engine and the
Compose plugin from Docker's APT repository (the repository's signing key is
part of the installer). Build the image afterwards and choose **Continue the
installation**. For later versions, see
[Updating an installation from source](#updating-an-installation-from-source).

- **Install FRAMEHALL** uses the recommended settings: data in
  `/srv/framehall`, HTTPS through FRAMEHALL's Caddy with its own certificate
  authority, the host name and every LAN address of the server
  ([ADR-0015](adr/0015-https-by-default.md)).
- **Custom installation** adds a storage step (data directory, separate
  media directory such as a NAS share) and a network step (public
  certificate for a domain, ports, or the direct port mode behind your own
  reverse proxy or with plain HTTP as an explicit opt-in).
- **Check this system** only shows what the installer found.

Both kinds of installation then ask about movie and show details: the
optional TMDB key, the language of titles and descriptions and the country
whose age ratings apply. Language and country are proposed from the locale
the installer runs in (`de_DE.UTF-8` gives `de-DE` and `DE`). TVmaze covers
shows without a key; TMDB, for movies, needs one, free with an account at
themoviedb.org under Settings, API. Paste the **API read access token** (the
long one that starts with `eyJ`; the 32-character API key works too). The
field hides what you type; leave it empty to add the key later with
[`tmdb-key`](#maintaining-an-installation).

The review lists every finding: errors (with the fix) block the
installation, warnings need attention. `F1` opens help for the current
screen, `Escape` goes back and `Ctrl+Q` quits.

The installer runs the same checks as `detect`, asks for the settings, shows
the complete plan and asks once more before it changes anything. Then it:

1. installs Docker when it is missing,
2. prepares the data directory with `deploy/scripts/init-data-root.sh`
   (directories with their owners, generated database and Valkey passwords)
   and creates `Downloads/` in the media directory, the one media folder
   FRAMEHALL writes: finished downloads land there (owner uid 10001, mode
   0750). A media directory elsewhere must already exist; on a read-only
   share, or one that cannot give the folder to uid 10001, create
   `Downloads/` on the share for that uid first. Group or others may not
   write to it: mount an SMB share with `uid=10001,dir_mode=0750`. An existing `Downloads/`
   that belongs to someone else stops the installation: rename it if it
   holds your own files. A TMDB key goes to `config/secrets/tmdb_api_key`
   (owner uid 10001, mode 0400: only Core and the metadata worker read it;
   it is never shown or logged),
3. writes the Compose project to `<data>/config/compose` (the files from
   `deploy/` and a `.env` from the settings),
4. downloads the missing images (pinned by digest),
5. starts the stack with `docker compose up --wait` (migrations run first),
6. checks `/health/ready` the way clients reach FRAMEHALL: over HTTPS with the
   configured name, verified against the internal certificate authority.

At the end it shows the addresses, the root certificate that devices need to
trust with its SHA-256 fingerprint and the fingerprint's short form, its
first 16 hex digits in groups of four such as `E87D 050C D078 2259`
(FRAMEHALL's apps download the root from
`https://<address>/.well-known/framehall/root-ca.crt` and show the same
fingerprint, on a TV the short form: accept it only if they match), and the
one-time **setup token**
for creating the first administrator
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
  has it), not for a group that other accounts belong to. If another user
  could change it and you trust its content, copy it to a directory of your
  own and pass `--deploy-dir` with the copy: changing its owner or mode is not
  enough, because a program that opened a file while it was writable can keep
  writing to it.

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
the same data directory is refused. Change it with the
[maintenance commands](#maintaining-an-installation) instead.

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
sudo .venv/bin/framehall-installer install --yes --tmdb-key-file /root/tmdb-token \
    --metadata-language de --metadata-country AT
sudo .venv/bin/framehall-installer install --help   # every option
```

Exit codes: 0 installed, 1 failed (see the log), 3 not started because of
error findings.

The output of unattended runs often ends up in logs (cloud-init,
configuration management, CI), so it names the file with the setup token
(`Setup token: in <data>/config/core/setup-token (root only)`) instead of
printing the token. `--show-setup-token` prints the token itself.

`--frontend-subnet CIDR` and `--gateway-subnet CIDR` change FRAMEHALL's two
networks with fixed addresses: the one between Caddy and Core (default
`10.217.37.0/28`), from which alone Core accepts forwarded client addresses,
and the one between the downloader and its egress gateway (default
`10.217.38.0/28`). Each must be a `/16` to `/29` inside 10.0.0.0/8,
172.16.0.0/12 or 192.168.0.0/16. The installer refuses subnets that overlap
each other or a network of the server, Docker's bridges included, and names
the clash; a custom installation shows both fields on its network screen.

In direct mode, a reverse proxy on the same server reaches Core from the
first address of the network between Caddy and Core (`10.217.37.1` by
default), not from `127.0.0.1`: give that address to `--trusted-proxy`, and
`--core-bind 127.0.0.1` so that other machines cannot go around the proxy and
its TLS. The installer warns about a loopback address there.

`--tmdb-key-file FILE` reads the TMDB key from a file (one line), so it stays
out of the command line and the shell history; the installer checks it
before it changes anything and never prints it. Delete the file afterwards.

### Previewing

`--preview` walks through the plan and logs what each step would do without
changing anything; it needs no root:

```sh
.venv/bin/framehall-installer install --preview
```

## Maintaining an installation

The maintenance commands act on the installation recorded in
`/var/lib/framehall-installer/state.json`, with its saved settings. They need
root, the deployment bundle (`--deploy-dir`, default `deploy/` of the
checkout) and the same ownership as an installation: if another user could
change the data directory or the bundle, they refuse. Every run is logged to
`/var/log/framehall-installer.log`. Commands that stop FRAMEHALL or replace
data first show what they will do; add `--yes` to go ahead (exit code 3
means "shown, not run").

| Command | What it does |
| --- | --- |
| `backup` | Backs up the database, `config/`, `metadata/` and `profiles/` to `<data>/backups/` (FRAMEHALL keeps running) |
| `backups` | Lists the backups with their reason, size and image |
| `restore BACKUP` | Puts a backup's data back; the installed version stays |
| `update [--image IMAGE]` | Updates to this bundle and image; backs up first and rolls back by itself if the new version does not become ready |
| `rollback [BACKUP]` | Goes back to the version and data of a before-update backup (the latest by default) |
| `repair` | Runs the installation again with the saved settings; keeps the data and the version |
| `diagnose [--output FILE]` | Checks the installation and says what is wrong and what to do (read-only) |
| `tmdb-key [--file FILE \| --remove]` | Stores a new TMDB key, asked for without showing it (or from a file or standard input), or removes it; restarts Core and the metadata worker, which read it only when they start. Use the prompt or `--file`: `echo <key> \|` would leave the key in the shell history |
| `uninstall` | Removes the containers and forgets the installation; `--remove-data` also deletes the data except media, downloads and backups |

```sh
sudo .venv/bin/framehall-installer backup
sudo .venv/bin/framehall-installer backups
sudo .venv/bin/framehall-installer update --image ghcr.io/example/framehall-core:1.1.0 --yes
sudo .venv/bin/framehall-installer diagnose --output /root/framehall-report.txt
sudo .venv/bin/framehall-installer tmdb-key --yes
```

`tmdb-key` needs an installation with the metadata worker; after an
installation from before it, run `update` with this installer first.

### Backups and restores

A backup is a directory `framehall-<time>-<reason>` in `<data>/backups/`
(root only) with `database.dump` (`pg_dump`, custom format), `config.tar`
(the Compose project, secrets, Core's configuration and Caddy's certificate
authority, with owners and modes), `metadata.tar`, `profiles.tar` (profile
pictures) and `manifest.json` (format, time, reason, settings, image, schema
revision, PostgreSQL version and a SHA-256 for every file). Backups of
format 1, from installers before `profiles/`, have no `profiles.tar` and
still restore. Media and downloads are not included: back them up
with your usual tools. The reasons are `manual`, `before-update`,
`before-restore`, `before-uninstall`. A backup holds the database and
Valkey passwords and the private key of FRAMEHALL's certificate authority:
keep every copy as safe as the server itself. If one leaks, replace the
root certificate as [DEPLOYMENT.md](DEPLOYMENT.md#access-modes) describes
under "If the root's key leaks".

A backup is written under a hidden name and renamed when complete, so a
listed backup is always whole. The backups directory shares a disk with the
database, so a backup that would leave less than 2 GiB free is refused
before it starts. Old backups are not deleted automatically: remove the
ones you no longer need by hand.

`restore` first checks the backup: only root can change it or any
directory above it, every file in it is a regular file of root's that group
and others cannot write, and every checksum matches. It keeps the checked
files open and reads only from them, so replacing a file afterwards changes
nothing. Then it makes a safety backup (`--no-safety-backup` skips it), stops
FRAMEHALL, swaps `config/`, `metadata/` and `profiles/` for the backup's
(the current Compose project stays), prepares the data directory for the
installed version as `repair` does, replaces the database in one transaction
and starts FRAMEHALL again. A backup of format 1 keeps its profile pictures
in `metadata/avatars/`: `profiles/` starts empty and the pictures move there
(see [DEPLOYMENT.md](DEPLOYMENT.md#data-root-and-secrets)); `rollback` leaves them
where the older version looks for them. If any step fails, the previous directories and the safety
backup's database come back. A restore keeps Caddy's certificate authority
from the backup, so devices that trusted it keep working.

To move FRAMEHALL to a new machine, or back after `uninstall --remove-data`:
install with the same data directory (`--reuse-data` when a `backups/`
directory is already there), copy the backup directory as root into
`<data>/backups/` (`sudo cp -r BACKUP /srv/framehall/backups/`; the copy
belongs to root) and `restore` it. A backup in a place where another user
could have changed it, such as a transfer directory, a USB drive or a
network share, is refused. Restore it only if you trust its content, and
only from such a copy: changing the owner with `chown` is not enough,
because a program of the previous owner that still holds a file open can
keep writing to it.

### Updates and rollback

`update` writes the new Compose project next to the running one and
downloads its images while FRAMEHALL keeps running. Then it stops
FRAMEHALL, makes a `before-update` backup, switches to the new project,
starts the new version (which migrates the database) and checks readiness.
If the new version does not become ready, the update rolls back by itself:
`config/`, `metadata/`, `profiles/` and the database come back from the backup and the
previous version starts again. Without `--image` the image stays and only
the Compose files of the bundle change; if nothing would change, `update`
says so and stops. The new `.env` keeps every line that sets a variable the
installer does not manage, such as `FRAMEHALL_SEARCH_LOOKUPS=false`; without
`--yes`, `update` names these variables (not their values), because such a
line wins over the bundle, for example `FRAMEHALL_POSTGRES_IMAGE` over the
image the bundle pins by digest.

`rollback` goes back later by hand, to the version and data of a
`before-update` backup (the latest unless one is named). Changes made since
that backup are replaced; the safety backup keeps them.

#### Updating an installation from source

Build every new version under a tag of its own, for example the commit it
comes from, and pass that tag to `update`. Do not build the new version as
`framehall-core:local` again: the old and the new version would then have
the same name, so `update` cannot tell them apart (it finds nothing to
update unless the Compose files changed), and a rollback would start the
new version with the old database.

```sh
cd FRAMEHALL
git pull                                        # the new code and deploy/ bundle
tag="framehall-core:$(git rev-parse --short=12 HEAD)"
sudo docker build --tag "$tag" --file core/Dockerfile .
cd installer
uv sync
sudo .venv/bin/framehall-installer update --image "$tag"
```

The update uses the `deploy/` bundle of the same checkout. Keep the previous
image until you no longer need to roll back to it (`backups` lists the image
of each backup); then remove it with `sudo docker image rm <tag>`.

### Repair and diagnostics

`diagnose` reports the installation state, Docker (an Engine older than
28.0 is a problem), free space, the data directory (with a
`.profiles-moving/` left by an interrupted move of profile pictures) and the
media directory's `Downloads/` import root, each
container's health, readiness, the root certificate's
fingerprint and its short form, backups and leftovers of earlier restores; it exits with 1 when
it finds a problem. `--output FILE`
also writes recent container and installer logs to a new root-only file for
a bug report; it contains paths and addresses but no passwords.

`repair` runs the installation's steps again with the saved settings:
it installs Docker if it went missing, recreates missing directories,
rewrites changed Compose files (keeping the edited version as
`<file>.previous`), downloads missing images and recreates the containers.
Data and version stay. While profile pictures still wait in
`metadata/avatars/` for their move to `profiles/`, it stops the metadata
worker before preparing the data directory and starts it again with the rest.

### Uninstalling

`uninstall` removes FRAMEHALL's containers and networks
(`--remove-images` also its images) and forgets the installation. The data
directory stays, and installing again with `install --yes --reuse-data`
continues with it. `uninstall --remove-data` first makes a
`before-uninstall` backup (`--no-backup` skips it), then deletes `config/`,
`database/`, `metadata/`, `profiles/`, `cache/`, `transcode/`, `sources/` and
`logs/`. It keeps
`media/`, `downloads/`, `backups/` and a media directory elsewhere, also
when the data directory is reached through a link. The installer refuses a
media directory inside one of the deleted directories. Docker stays
installed.

### Testing the installer

The installer changes the system, so its end-to-end test runs only on a
machine that can be thrown away: a fresh VM or a CI runner.
[`installer/tests/e2e/install-on-this-machine.sh`](../installer/tests/e2e/install-on-this-machine.sh)
installs FRAMEHALL with HTTPS and checks it with `curl` against the internal
certificate authority, checks that a second installation is refused,
interrupts and resumes an installation, installs again in direct mode with an
existing media directory, and removes everything at the end.
[`maintain-on-this-machine.sh`](../installer/tests/e2e/maintain-on-this-machine.sh)
runs every maintenance command against a real installation: backup and
restore, an update, an update to a version that cannot start (it rolls back
by itself), a rollback by hand, diagnose and repair of a broken
installation, uninstall and installing again on the kept data, and
uninstall with data removal followed by a restore into a new installation.
Both refuse to run unless `FRAMEHALL_E2E_DISPOSABLE=yes` is set and stop if
an installation already exists.

On a VM (Debian 12, Debian 13 or Ubuntu 24.04, amd64 or arm64, 2 GiB of
memory, 20 GiB of disk; for example from the distribution's cloud image):

```sh
sudo apt-get install -y git curl python3 ca-certificates
git clone https://github.com/Luca-Partikel/FRAMEHALL.git && cd FRAMEHALL
# Docker: let the installer add it (and continue after building the image),
# or install it from Docker's repository first. Then:
sudo docker build --tag framehall-core:local --file core/Dockerfile .
sudo env FRAMEHALL_E2E_DISPOSABLE=yes installer/tests/e2e/install-on-this-machine.sh
sudo env FRAMEHALL_E2E_DISPOSABLE=yes installer/tests/e2e/maintain-on-this-machine.sh
```

Delete the VM afterwards. CI runs the same scripts on its runner in the
`Installer` workflow (job "Install, maintain and remove on the runner") and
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
   Docker server, update, repair, backup, restore, diagnostics, uninstall
   (the maintenance modes run on the command line, WP-I7; in the interactive
   installer they are planned).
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
