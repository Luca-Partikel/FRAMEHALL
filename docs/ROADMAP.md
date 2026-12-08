# Roadmap

Phases overlap where dependencies allow; the CTO sequences work by
dependency, not strictly by phase number. Detailed work packages, owners and
acceptance criteria: [TASKS.md](TASKS.md).

| Phase | Deliverable | Status | Workstreams |
| --- | --- | --- | --- |
| 0 – Analysis and foundation | Architecture, ADRs, policy and enforcement, engineering rules, Core skeleton, CI | DONE | CTO |
| 1 – Core | Database, authentication, users, roles, profiles, API, WebSockets, server settings, health, job framework | PLANNED | Backend, Security, QA |
| 2 – Media management | Libraries, import, analysis, metadata, artwork, collections, search, duplicates | PLANNED (analysis work starts in parallel) | Backend, Media Engine |
| 3 – Media engine | Direct Play, Direct Stream, HLS, transcoding, subtitles, audio tracks, progress | PLANNED (decision engine and command builder start in parallel) | Media Engine |
| 4 – Source Manager | Providers, YouTube, playlists, channels, Mediathek providers, downloads, automations | PLANNED (research and provider interface start in parallel) | Source Manager |
| 5 – Studio | Dashboard, users, media, Source Manager UI, server management | PLANNED (scaffold and design system start in parallel) | Frontend |
| 6 – Installer | Detection, TUI, deployment, HTTPS, updates, repair, backup and restore | PLANNED (images and detection start in parallel) | Installer/DevOps |
| 7 – iOS/iPadOS | Native app with offline downloads | BACKLOG | Apple |
| 8 – tvOS | Native Apple TV app | BACKLOG | Apple |
| 9 – Plugins | Plugin API, permissions, management | BACKLOG | Backend, Security |
| 10 – Release | Security review, licensing, docs, CI/CD, TestFlight, website | BACKLOG | All |

## Milestones

| Milestone | Definition | Target dependencies |
| --- | --- | --- |
| M0 Foundation | Policy enforced, architecture accepted, Core skeleton green in CI | Phase 0 |
| M1 Server core | Setup, login, users, profiles, sessions, events, jobs tested end to end | B1–B8, SEC3, Q2 |
| M2 Library | Folder import with analysis and metadata visible through the API | B9–B14, M1–M2, M6 |
| M3 Playback | Direct Play and HLS transcode from the web player | M3–M8, F-player |
| M4 Sources | YouTube channel subscription imports new videos automatically | S1–S7 |
| M5 Studio | Administration of users, libraries, sources and server | F1–F6+ |
| M6 Installer | Fresh Debian VM to working FRAMEHALL through the TUI | I1–I7 |
| M7/M8 Apple | iOS and tvOS apps playing from a self-hosted server | A-series |
| M9 Plugins | Metadata and source providers as plugins | Phase 9 |
| M10 1.0 | Release criteria met | Phase 10 |

## Parallel wave 1 (starts when the foundation is merged)

Backend B1 → B2; Media Engine M1 → M2 → M3; Source Manager S1 and S2;
Frontend F1 → F2; Installer/DevOps I1, I2, I4; Security SEC1, SEC2; QA Q1.
