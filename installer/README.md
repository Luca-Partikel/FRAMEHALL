# FRAMEHALL Installer

The guided installer for a FRAMEHALL server on Debian
([ADR-0011](../docs/adr/0011-installer.md), [INSTALLATION.md](../docs/INSTALLATION.md)).
Package `framehall_installer`, Python 3.11 or newer (the `python3` of
Debian 12).

## Status

| Part | Work package | Maturity |
| --- | --- | --- |
| System detection library and `framehall-installer detect` | WP-I4 | implemented, tested on recorded systems |
| Interactive installer (Textual): checks, settings, plan review, live log | WP-I5 | implemented, tested with screen snapshots |
| Deployment executor: Docker, data root, project, images, start, readiness, setup token; unattended and resumable | WP-I6 | implemented, unit tests plus real installations in CI and on disposable machines |
| Maintenance: backup, restore, update with automatic rollback, rollback, repair, diagnose, uninstall (command line) | WP-I7 | implemented, unit tests plus a real run of every command in CI and on disposable machines |

No release yet: the installer installs an image built from source
([INSTALLATION.md](../docs/INSTALLATION.md#installing-from-source)).

## Interactive installer

```sh
sudo framehall-installer                        # same as: framehall-installer install
sudo framehall-installer install --resume       # continue an interrupted installation
sudo framehall-installer install --yes ...      # unattended; see --help
framehall-installer install --preview           # changes nothing, no root needed
framehall-installer install --replay system.json   # preview on a recorded system
```

From a source checkout: `sudo .venv/bin/framehall-installer` after `uv sync`
in this directory. The deployment bundle (the Compose files) is `deploy/` of
the checkout, or `--deploy-dir`.

Flow: start screen (install with recommended settings, custom installation,
or only check the system) → system check → storage and network (custom
installation only) → review of every step and the `.env` file →
confirmation → live log → result with the addresses and the setup token.
`F1` shows help for the current screen, `Escape` goes back, `Ctrl+Q` quits
after asking. Errors from the checks disable the install button; the line
below each error says how to fix it.

The defaults follow [DEPLOYMENT.md](../docs/DEPLOYMENT.md#production-compose):
data in `/srv/framehall`, HTTPS through FRAMEHALL's Caddy with its own
certificate authority, every LAN address and the host name as site
addresses (ADR-0015). Custom installations can choose a separate media
directory, a public certificate, other ports, or the direct port mode
(behind an existing reverse proxy, or plain HTTP as an explicit opt-in).

Code layout: `plan/` holds the settings, the checks, the plan, the runners
and the executor as plain Python without user interface code; `tui/` only
renders that state and collects choices; `unattended.py` prints the same
events without a terminal UI. The executor (`plan/executor.py`) runs system
commands through `plan/commands.py` (fixed argument lists, no shell, a time
limit, a clean environment) and records progress in
`/var/lib/framehall-installer/state.json`. Before the first step it checks,
with `plan/ownership.py`, that no one but root (and, for the bundle, the
administrator using sudo) can change the data directory or the deployment
bundle. Tests replace the commands with
fakes (`tests/test_executor.py`); `tests/e2e/install-on-this-machine.sh`
installs for real on a disposable machine.

## Maintenance

```sh
sudo framehall-installer backup                 # database, config/, metadata/
sudo framehall-installer backups                # list them
sudo framehall-installer restore BACKUP --yes   # data back, version stays
sudo framehall-installer update --image IMAGE --yes   # backs up, rolls back on failure
sudo framehall-installer rollback --yes         # version and data before the last update
sudo framehall-installer repair --yes           # run the installation again, keep data
sudo framehall-installer diagnose               # read-only report
sudo framehall-installer uninstall --yes        # keeps the data; --remove-data deletes it
```

What each command does and keeps:
[INSTALLATION.md](../docs/INSTALLATION.md#maintaining-an-installation).

Code layout: `manage/` holds the operations. Each is a list of tasks
(`manage/operation.py`) that reports the same events and log lines as an
installation and, when a task fails, a `recover` step that puts back what
it can (an update rolls back). `manage/backup.py` makes, checks and lists
backups and unpacks archives without following links or writing outside
their directory; `manage/restore.py` restores and rolls back;
`manage/update.py` updates; `manage/maintenance.py` repairs and uninstalls;
`manage/diagnose.py` reports. They reuse the executor's steps
(`DeployRunner.run_step`). Tests run them against fake commands and steps
(`tests/test_manage_*.py`); `tests/e2e/maintain-on-this-machine.sh` runs
every command against a real installation on a disposable machine.

## System detection

Detection is **read-only**: it reads files under `/etc`, `/proc` and `/sys`,
lists directories and runs informational commands (`lsblk`, `findmnt`, `ip`,
`ss`, `docker version`, `dpkg-query`, ...) without a shell. It never changes
the system. Run it as root for complete results (process names of listening
ports, Docker access).

```sh
framehall-installer detect                      # summary
framehall-installer detect --json               # full report
framehall-installer detect --data-root /mnt/data/framehall --port 8096
framehall-installer detect --record system.json # also save everything that was read
framehall-installer detect --replay system.json # report for a recorded system
```

From a source checkout without installing: `PYTHONPATH=src python3 -m framehall_installer detect`.

| Section | Sources | Notes |
| --- | --- | --- |
| Operating system | `/etc/os-release`, `uname -srm`, `dpkg --print-architecture`, `systemd-detect-virt` | Support level: Debian 12 and 13 supported; Ubuntu LTS 22.04+ and Debian derivatives best effort; amd64 and arm64 only. The userland architecture decides (a 64-bit kernel with a 32-bit userland is armhf) |
| CPU, memory | `/proc/cpuinfo`, `/proc/meminfo` | x86 and ARM formats; physical cores where the kernel reports them |
| Disks | `lsblk --json --bytes` | Numbers and flags are read in both the string and the number form older util-linux versions print |
| Filesystems, free space | `findmnt --json --list --bytes`, free space at the nearest existing parent of the data directory | Pseudo, container and snap mounts are left out; network filesystems and filesystems without Unix permissions are flagged |
| Network | `ip -json address`, `ip -json route`; without iproute2 `/sys/class/net`, `/proc/net/{route,fib_trie,if_inet6}` | LAN addresses exclude loopback, link-local, container bridges and VPN interfaces |
| Ports | `ss -Htlnp`; without iproute2 `/proc/net/tcp{,6}` | Conflicts for 80, 443 and 8080 by default. Any listener on a port counts as a conflict |
| Docker | `docker version`, `docker info` (selected fields), `docker compose version`, `docker-compose version`, `dpkg-query` | States: not installed, daemon unreachable, permission denied, running. Package source (Docker's repository, distribution, Podman). Minimums: Engine 28.0 (isolated internal networks, Security GW-7), Compose 2.26 |
| Caddy and services | `caddy version`, `/etc/caddy/Caddyfile`, `systemctl is-active` | Existing web servers on 80/443 also show up as port conflicts |
| GPUs | `/sys/class/drm/card*/device`, `nvidia-smi` | Devices to pass to the worker container and candidate APIs (QSV, VA-API, NVENC). Which codecs work is tested by the Media Engine (WP-M5) |
| Existing installation | Standard directories under the data root, containers and volumes of the Compose project `framehall` | |

A section that cannot be read (missing tool, unexpected output) appears in
the report's `errors` list; the other sections are still reported.

### Recordings

`--record FILE` saves every file, directory listing and command output the
detection used, as JSON. `--replay FILE` runs the same detection against such
a recording. Recordings are the test fixtures in
[`tests/fixtures/systems/`](tests/fixtures/systems/) and can be attached to
bug reports. They contain the host name, network and MAC addresses, disk
models and installed software: review them before sharing.

## Development

```sh
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest
```

The screen tests run the app headless on a recorded Debian 12 system at
100x34 characters and compare each screen with a text snapshot in
[`tests/snapshots/`](tests/snapshots/). After an intended change to a screen,
update the snapshots and review the diff:

```sh
FRAMEHALL_UPDATE_SNAPSHOTS=1 uv run pytest tests/test_tui_snapshots.py
git diff tests/snapshots/
```

Runtime dependencies must stay pure Python (ADR-0011). Detection and
planning use the standard library only, so `detect` also works with a
`python3` that has no Textual.

CI runs these checks on Python 3.11 and 3.13
([`.github/workflows/ci-installer.yml`](../.github/workflows/ci-installer.yml))
and runs `detect` inside Debian 12, Debian 13 and Ubuntu 24.04 containers.
