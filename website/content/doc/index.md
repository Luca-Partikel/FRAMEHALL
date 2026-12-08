# FRAMEHALL documentation

FRAMEHALL is a free, open-source media and streaming platform that you run on
your own server. These pages explain how to install and run it, how the
library and the apps work, how it is secured, and how to take part.

> **Early version.** FRAMEHALL installs from source and has no release yet.
> Use a machine you can set up again, and keep a copy of your media.

## Start here

- [Quick start](quick-start.md): from an empty Debian server to your first
  library, in one page. Auf Deutsch: [Schnellstart](de/schnellstart.md).
- [Installation](/docs/INSTALLATION.md): the installer, its options, backups,
  updates with rollback, repair and uninstalling.
- [Deployment and configuration](/docs/DEPLOYMENT.md): the services, access
  modes, HTTPS, the data directory and every setting.

## Your library

- [Naming your files](/docs/metadata/NAMING.md): folder and file layouts that
  FRAMEHALL recognises, `.nfo` files and subtitles next to the video.
- [Metadata providers](/docs/metadata/PROVIDERS.md): TMDB, TVmaze and IMDb
  ratings, what they receive and how to turn them off.
- [Search](/docs/metadata/SEARCH.md) and
  [intro and credits markers](/docs/metadata/MARKERS.md).

## Apps

- [iPhone, iPad and Apple TV](/apple/README.md): what the native apps do and
  how to build them.
- [Studio](/studio/README.md): the web interface for setup and administration.

## Source Manager

- [Providers](/docs/sources/PROVIDERS.md): which sources FRAMEHALL supports and
  on which legal basis, including [MediathekView](/docs/sources/MEDIATHEKVIEW.md)
  and [YouTube](/docs/sources/YOUTUBE.md).
- [Downloads](/docs/sources/DOWNLOADS.md) and
  [subscriptions](/docs/sources/SUBSCRIPTIONS.md).

## Security

- [Security policy](/SECURITY.md): supported versions and how to report a
  vulnerability privately.
- [Threat model](/docs/security/THREAT_MODEL.md) and
  [authentication requirements](/docs/security/AUTH_REQUIREMENTS.md).

## Developers

- [API reference](api:): every endpoint of FRAMEHALL Core, rendered from its
  OpenAPI document, and the [API guide](/docs/API.md) with authentication,
  errors, pagination and live events.
- [Architecture](/docs/ARCHITECTURE.md) and the
  [decision records](/docs/DECISIONS.md).
- [How to contribute](/CONTRIBUTING.md) and the
  [development setup](/docs/development/DEVELOPMENT.md).
