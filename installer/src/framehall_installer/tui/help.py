"""Help texts, one per screen, shown with F1."""

from __future__ import annotations

KEYS = """
## Keys

| Key | Action |
| --- | --- |
| Tab, Shift+Tab | Next or previous field |
| Enter, Space | Press the focused button, choose an option |
| Escape | Back to the previous step |
| F1 | This help |
| Ctrl+Q | Quit (asks first) |
"""

WELCOME = """
# FRAMEHALL Installer

The installer sets up FRAMEHALL with Docker on this server. It first checks
the system, then asks for your choices, shows the complete plan and only then
makes changes.

- **Install FRAMEHALL** uses recommended settings: data in `/srv/framehall`,
  HTTPS with FRAMEHALL's own certificate authority, every address of this
  server.
- **Custom installation** lets you choose the storage, the network access and
  the certificates.
- **Check this system** only shows what the installer found.

The installer never overwrites an existing installation or configuration.
"""

SYSTEM = """
# System check

What the installer found on this server. It only read the system; nothing
was changed.

- **✗ Errors** block the installation. The line below each error says how to
  fix it.
- **! Warnings** need your attention but do not block.
- **i Notes** explain what the installer will do.
"""

STORAGE = """
# Storage

**Data directory:** configuration, database, metadata, caches, downloads,
backups and logs. Use a local disk with enough space; the database does not
work reliably on a network share.

**Media directory (optional):** your existing library, for example a mounted
NAS share. FRAMEHALL only reads it. Leave it empty to use `media/` inside the
data directory.

Existing files are never changed or deleted.
"""

NETWORK = """
# Network access

**HTTPS through FRAMEHALL's Caddy (recommended).** Passwords and sessions are
encrypted, also on your home network.

- *Own certificate authority:* for a server on your local network. Each
  device trusts the authority's root certificate once; the installer shows
  where to find it.
- *Public certificate:* for a domain name that points to this server, with
  ports 80 and 443 reachable from the internet.

Enter every host name and IP address that devices use for this server.
Devices that connect by IP address get the certificate named under
"Certificate for access by IP address".

**Direct port.** Core listens on a port without TLS. Use it behind a reverse
proxy you already run (enter its address), or allow plain HTTP. Plain HTTP
sends passwords unencrypted: anyone on the same network can read them. A
proxy on this server reaches Core from 10.217.37.1, the first address of the
network between Caddy and Core, not from 127.0.0.1: enter that address, and
let Core listen on 127.0.0.1 so that other machines cannot go around the proxy.

**Internal networks.** Two small private networks have fixed addresses:
the one between Caddy and Core (10.217.37.0/28), from which alone Core
accepts forwarded client addresses, and the one between the downloader and
FRAMEHALL's egress gateway (10.217.38.0/28), its only way to the internet.
Change them only if your network already uses these addresses: the
installer says so when it finds a clash. Any free private /28 works, such as
10.217.39.0/28.
"""

METADATA = """
# Movie and show details

FRAMEHALL looks up titles, descriptions, cast and covers for your movies and
shows. **TVmaze** answers for shows without a key. **TMDB** answers for movies
and shows and needs a key, free with an account at themoviedb.org: under
Settings, API, copy the **API read access token** (a long text that starts
with `eyJ`). The 32-character API key works too.

The key is stored in `config/secrets/tmdb_api_key`, readable only by Core and
the metadata worker. It is never shown, logged or saved with the settings.
Leave it empty to add it later with `sudo framehall-installer tmdb-key --yes`.

**Language** of titles and descriptions, such as `de` or `de-DE`, and the
**country** whose age ratings apply, such as `DE` for FSK ratings. They start
from this system's locale.
"""

REVIEW = """
# Review the plan

Every step the installer will take, in order, and the settings file it
writes. Secrets are generated on this server and never shown.

The install button stays disabled while errors are listed. Go back to change
the settings, or fix the problem on the system and start the installer again.
"""

PROGRESS = """
# Installation

The live log shows each step as it runs. **Abort** stops before the next
step; a step that already started finishes first.
"""


def with_keys(text: str) -> str:
    return text.strip() + "\n" + KEYS
