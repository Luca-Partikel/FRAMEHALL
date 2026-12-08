<h1>
  <img src="docs/assets/readme/banner.jpg" width="100%" alt="FRAMEHALL. Your Personal Cinema.">
</h1>

FRAMEHALL is a free, open-source, self-hosted media and streaming platform.
You run it on your own server, keep your own data, and use it without any
mandatory cloud service, account or subscription.

> **Status: early development.** FRAMEHALL installs from source and has no
> release yet ([docs/INSTALLATION.md](docs/INSTALLATION.md)); use a machine you
> can set up again. See [docs/ROADMAP.md](docs/ROADMAP.md) for what exists and
> what is planned.

## What it is built for

<table>
  <tr>
    <td width="33%" valign="top">
      <img src="docs/assets/readme/server.jpg" width="100%" alt="A small black computer in a lit niche of a concrete wall.">
      <p><strong>Your server</strong><br>
      Runs on your own hardware with Docker Compose. Your library, accounts and
      watch history stay with you.</p>
    </td>
    <td width="33%" valign="top">
      <img src="docs/assets/readme/library.jpg" width="100%" alt="A row of film canisters in a recess of a concrete wall.">
      <p><strong>Your library</strong><br>
      Films and series from your own storage, with metadata, profiles and
      watch progress in one place.</p>
    </td>
    <td width="33%" valign="top">
      <img src="docs/assets/readme/screens.jpg" width="100%" alt="Three lit openings of different sizes in a dark concrete wall.">
      <p><strong>Every screen</strong><br>
      Studio in the browser and native apps for iPhone, iPad and Apple TV, with
      Direct Play or HLS streaming.</p>
    </td>
  </tr>
</table>

## Planned components

| Component | Purpose |
| --- | --- |
| FRAMEHALL Core | Server: users, profiles, libraries, metadata, streaming, API |
| FRAMEHALL Studio | Web administration and management interface |
| FRAMEHALL Media Engine | Media analysis, Direct Play, HLS streaming, transcoding |
| FRAMEHALL Source Manager | Providers, subscriptions, monitoring and download management |
| FRAMEHALL Installer | Interactive Linux TUI installer for Debian with Docker Compose |
| FRAMEHALL iOS / TV | Native iPhone, iPad and Apple TV applications |
| FRAMEHALL Plugins | Extension system with a permission model |

## Documentation

- [Architecture](docs/ARCHITECTURE.md) – components, data flows and design principles
- [Roadmap](docs/ROADMAP.md) – phases, milestones and status
- [Tasks](docs/TASKS.md) – workstreams, ownership and acceptance criteria
- [Decisions](docs/DECISIONS.md) – architecture decision records
- [API](docs/API.md) – API conventions and implemented endpoints
- [Development](docs/development/DEVELOPMENT.md) – setting up a development environment
- [Contributing](CONTRIBUTING.md) – how to contribute
- [Security](SECURITY.md) – how to report vulnerabilities

## License

FRAMEHALL is free software licensed under the
[GNU Affero General Public License v3](LICENSE) (see
[ADR-0013](docs/adr/0013-license.md); the choice between "v3 only" and
"v3 or later" is pending legal review). If you run a modified version for
users over a network, the AGPL requires you to offer them its source code.

The FRAMEHALL name and logo are not covered by the software license.

## Links

- Website: https://framehall.de
- Documentation: https://doc.framehall.de
- API reference: https://api.framehall.de
- Repository: https://github.com/Luca-Partikel/FRAMEHALL
