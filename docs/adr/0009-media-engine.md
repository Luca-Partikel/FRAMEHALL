# ADR-0009: Media engine

- Status: Accepted (baseline)
- Date: 2026-12-08
- Owner: Media Engine

## Decision

- FFprobe (JSON output) for analysis; FFmpeg for remux and transcode. Both
  are invoked as argument lists (never through a shell) with timeouts, and
  their versions are recorded in diagnostics.
- A pure, unit-tested **playback decision** function maps (media streams,
  client capabilities, user/server limits) to one of: Direct Play, Direct
  Stream (remux into a supported container, codecs copied), Transcode (video
  and/or audio), with reasons. Direct Play is preferred whenever supported.
- Direct Play is served by Core with HTTP range requests on the original file
  (read-only, path validated against library roots).
- Adaptive streaming uses HLS with fMP4 segments; transcode sessions are jobs
  on the `transcode` queue, segments are written to the transcode cache and
  cleaned up after the session ends.
- Hardware acceleration (Intel QSV, VAAPI, NVIDIA NVENC) is detected by
  probing devices and running a short test encode; it is opt-in per server,
  falls back to CPU, and never installs drivers.
- Test media is generated with FFmpeg `lavfi` sources in fixtures instead of
  committing large binaries.

## Consequences

The decision engine and command builders are testable without media files or
GPUs; hardware paths need a dedicated test matrix (self-hosted runner or
documented manual runs).
