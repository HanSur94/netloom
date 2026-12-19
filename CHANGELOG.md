# Changelog

All notable changes to Netloom. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and versions follow [Semantic Versioning](https://semver.org/) (before 1.0, a minor version may change settings or APIs).

## [Unreleased]

## [0.6.2] - 2026-12-19

### Added
- `netloom ir_drop`: the voltage drop along one net's copper, from a source pad to the load
  pads, solved with ngspice. Drops above 2 % are flagged, with one track width that brings
  the worst one under the limit. `--deck-only` writes the ngspice deck without solving it.

## [0.6.1] - 2026-12-19

### Fixed
- The public repository now holds the whole source tree: 0.6.0 was missing the demo boards'
  fab files and `docs/design/`, which some tests read.

## [0.6.0] - 2026-12-17

The first public release.

### Added
- One-command install for macOS (Homebrew) and Linux / WSL (Docker):
  `curl -fsSL https://hansur94.github.io/netloom/install.sh | bash`. Rerun it, or run
  `netloom update`, to update; `netloom uninstall` removes Netloom and keeps your projects.
- The `netloom` command: open, status, logs, restart, update, uninstall, `netloom mcp` for
  external agents, and every CLI tool (`netloom kicad_erc ... --json`).
- Schematic, PCB, 3D and SPICE simulation editors in the browser, on KiCad 10 files.
- The in-app agent with review, small and all apply modes, Ask and Plan modes, Board run
  (seven stages with a gate after each), rewind, parallel threads, attachments and datasheets.
- Model providers: Claude through Claude Code, Codex CLI, OpenAI, OpenRouter, DeepSeek, Ollama,
  LM Studio and any OpenAI-compatible endpoint.
- JLCPCB / LCSC and DigiKey part search with import of symbol, footprint and 3D model.
- Return-path check for fast nets in the PCB view, and the fab job's Gerber layers drawn
  over the board.
- Fab package, Gerber viewer, Freerouting autoroute, autoplace, EAGLE / Altium / EasyEDA import,
  git version history, LAN session sharing, and the `netloom` MCP server.

[Unreleased]: https://github.com/HanSur94/netloom/compare/v0.6.2...HEAD
[0.6.2]: https://github.com/HanSur94/netloom/compare/v0.6.1...v0.6.2
[0.6.1]: https://github.com/HanSur94/netloom/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/HanSur94/netloom/releases/tag/v0.6.0
