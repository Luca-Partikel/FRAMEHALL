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
