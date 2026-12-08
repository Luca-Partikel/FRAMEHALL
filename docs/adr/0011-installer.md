# ADR-0011: Installer technology

- Status: Accepted (TUI framework); distribution format open (Installer WP-I1)
- Date: 2026-12-08
- Owner: Installer/DevOps

## Decision

- Python with Textual (MIT) for the interactive TUI; detection and planning
  logic is a plain library with unit tests, the TUI is a thin layer on top.
- The installer never overwrites existing configuration (Caddy, Docker,
  firewall) without explicit confirmation, writes a log of every action, and
  preserves media and backups on uninstall by default.
- The `curl -fsSL https://get.framehall.de | bash` bootstrap is planned only
  after signed releases exist; it verifies signatures and checksums before
  running anything. An inspect-before-run path (download, verify, read, run)
  is always documented.

## Alternatives considered

- Bash + whiptail/dialog: no dependencies, but hard to test and maintain.
- Go + Bubble Tea: single static binary, excellent UX; a second language in
  the project. Reconsider if Python packaging (WP-I1) proves fragile.
- Rust + Ratatui: same trade-off as Go with a steeper contributor curve.

## Consequences

The bootstrap must provide a suitable Python runtime or a packaged binary;
WP-I1 compares pipx/zipapp, PyInstaller/Nuitka builds and running the
installer from a container.
