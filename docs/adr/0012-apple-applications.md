# ADR-0012: Apple applications

- Status: Accepted (baseline)
- Date: 2026-12-08
- Owner: Apple

## Decision

- Native SwiftUI apps: one iOS/iPadOS app and one tvOS app (separate UI, not
  an enlarged phone UI), in one Xcode workspace under `apple/`.
- A shared Swift package (`FramehallKit`) holds the API client (types
  generated from or checked against `core/openapi.json`), models, auth and
  Keychain storage, offline store and playback helpers.
- Playback with AVFoundation/AVKit (AirPlay, Picture in Picture, subtitles,
  audio tracks); offline downloads with background `URLSession`; offline
  metadata stored locally so downloaded media plays without the server.
- Minimum OS versions are chosen in Apple WP-A1 (current and previous major
  release as the starting point).
- Builds and tests need macOS and Xcode; they run on the owner's Mac (Remote
  Control) or a macOS CI runner, not in Linux containers.
- CarPlay: audio only, subject to Apple's entitlement rules; no video.

## Consequences

The Apple workstream starts after Phase 1 auth and library endpoints exist,
but the package skeleton and design work can start earlier.

## Decisions in WP-A1 (2026-12-08)

- Minimum OS: iOS, iPadOS and tvOS 26.0 (the previous major release; Xcode 27.2
  builds with the 27 SDKs). This allows Swift 6 strict concurrency, Observation,
  the `Tab` API and typed throws without fallbacks.
- One plain Xcode project with folders that Xcode keeps in sync, inside
  `apple/Framehall.xcworkspace`; no project generator. `FramehallKit` is a local
  package with two libraries: `FramehallKit` (Foundation only, tested on Linux in
  CI) and `FramehallUI` (the Amethyst design system for SwiftUI).
- The API types are written by hand and checked against `core/openapi.json` by
  contract tests instead of generated code, so a Core change that breaks the apps
  fails the Apple CI job.
- Server trust: HTTPS by default; a certificate the system doesn't trust is shown
  with its fingerprint and, once confirmed, used as an extra trust anchor for that
  server only. Plain HTTP only for local-network hosts (ADR-0015).
- Offline downloads only on iPhone and iPad. tvOS gives apps no lasting local
  storage beyond a small amount; larger files can only go to Caches, which the
  system empties when it needs space. Downloads there would vanish without warning,
  so the Apple TV app streams only.
