<h1 align="center">Netloom</h1>

<p align="center">
  <b>A local KiCad workbench in your browser, with an AI agent that edits the design alongside you.</b><br>
  Schematic, PCB, 3D and SPICE on your real <code>.kicad_sch</code> and <code>.kicad_pcb</code> files. The agent proposes edits you can see, check and apply.
</p>

<p align="center">
  <a href="https://hansur94.github.io/netloom/">Website</a> &nbsp;/&nbsp;
  <a href="#install">Install</a> &nbsp;/&nbsp;
  <a href="docs/reference/manual.md">Manual</a> &nbsp;/&nbsp;
  <a href="CHANGELOG.md">Changelog</a>
</p>

<p align="center">
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-3b82f6"></a>
  <img alt="macOS, Linux, WSL" src="https://img.shields.io/badge/runs%20on-macOS%20%7C%20Linux%20%7C%20WSL-555">
  <img alt="KiCad 10" src="https://img.shields.io/badge/KiCad-10-314cb0">
  <a href="https://github.com/HanSur94/netloom/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/HanSur94/netloom/actions/workflows/ci.yml/badge.svg"></a>
</p>

![The Netloom agent reviewing a 555 blinker: it read the NE555 datasheet, staged eight edits as Apply / Dismiss cards, and flagged a floating RESET pin and a supply voltage below the part's minimum](docs/media/agent.jpg)

<p align="center"><sub>A real agent turn: asked to add the decoupling capacitors the NE555 datasheet recommends, it read the datasheet, staged the edits for review, and found two problems nobody asked about.</sub></p>

## Why Netloom

Chat assistants can talk about a circuit. Netloom's agent works **in** the circuit: it reads
your schematic and board, runs ERC and DRC, searches parts with live stock, reads datasheets,
and places parts and wires in the files you have open. Every edit shows up as a ghost on the
canvas first, and you decide what lands.

- **Local and yours.** Netloom runs on your machine at `http://127.0.0.1:8765`. Your projects stay
  KiCad files on your disk, under git if you want. No account, no cloud storage.
- **Real KiCad underneath.** Rendering, ERC, DRC, netlists, 3D and fab output go through
  `kicad-cli`, so the results match what KiCad itself says.
- **Bring your own model.** Use your Claude subscription through Claude Code (no API key), the
  Codex CLI, OpenAI, OpenRouter, DeepSeek, or a local model in Ollama or LM Studio.

## Install

One command on **macOS**. It installs what is missing with Homebrew (KiCad, ngspice, Node, uv),
sets up Python, the Freerouting autorouter and the web client, and adds a login item that keeps
Netloom running:

```bash
curl -fsSL https://hansur94.github.io/netloom/install.sh | bash
```

On **Linux** and **Windows (WSL)** the same command runs Netloom in Docker (install Docker first):

```bash
curl -fsSL https://hansur94.github.io/netloom/install.sh | bash
```

Then open <http://127.0.0.1:8765/>. Your projects live in `~/Netloom`.

| | |
|---|---|
| Update | `netloom update` (or run the install command again) |
| Remove | `netloom uninstall` (keeps your projects and settings) |
| Status, logs | `netloom status`, `netloom logs` |
| Try it first | add `-s -- --dry-run` after `bash` to print every step and change nothing |

<details>
<summary>Install from a clone instead</summary>

```bash
git clone https://github.com/HanSur94/netloom.git
cd netloom
scripts/install.sh                                  # macOS
docker compose -f docker/compose.yml up -d --build  # Linux, WSL, or macOS without Homebrew
```

`scripts/install.sh --dry-run` lists the steps. The container setup and its settings are in the
[manual](docs/reference/manual.md#running-in-a-container).
</details>

### Connect an agent

Open **Settings > Agent** in the app and pick a provider:

| Provider | What you need |
|---|---|
| Claude (your subscription) | [Claude Code](https://claude.com/claude-code) installed and signed in (`claude` once in a terminal). In Docker: `docker exec -it netloom claude auth login` |
| Codex | the OpenAI Codex CLI, signed in |
| OpenAI, OpenRouter, DeepSeek | an API key |
| Ollama, LM Studio | the local server running; no key |

The editors work without any agent.

## What's inside

<table>
<tr>
<td width="50%"><img src="docs/media/sch.jpg" alt="Schematic editor with a 555 blinker"><br><b>Schematic</b>: real KiCad symbols, wires, labels, buses, multi-unit parts, annotate, ERC.</td>
<td width="50%"><img src="docs/media/pcb.jpg" alt="PCB editor with a routed LED board"><br><b>PCB</b>: layers, ratsnest, an interactive router with live clearance, vias, DRC, autoroute with Freerouting.</td>
</tr>
<tr>
<td><img src="docs/media/3d.jpg" alt="The same board in 3D with component models"><br><b>3D</b>: the board as KiCad exports it, with component models; STEP and VRML export.</td>
<td><img src="docs/media/sim-run.jpg" alt="SPICE simulation of an RC low-pass with input and output waveforms"><br><b>Simulation</b>: draw a circuit, probe nets, run ngspice live (transient, AC, DC sweep, operating point).</td>
</tr>
</table>

**The agent**
- Three ways to apply: *review* stages every edit for Apply or Dismiss, *small* applies small edits and stages the rest, *all* applies everything. *Rewind* undoes a whole turn.
- *Ask* mode only reads and checks; *Plan* mode works out the steps first.
- *Board run*: one prompt builds a board in seven stages (plan, parts, schematic, ERC, board, DRC, outputs). Each stage has a hard exit test and waits for you to approve, revise or abort.
- Reads attached PNG, JPG and PDF files, downloads and cites datasheets, @-mentions parts and nets, asks you before decisions that change parts or board size, runs up to three threads per project.

**Parts and libraries**
- JLCPCB / LCSC search with stock, price breaks and Basic / Extended, imports symbol, footprint and 3D model. DigiKey with your own API credentials. The KiCad libraries.
- Tools for the project library: symbol and footprint editors, part generator, 3D model alignment.

**Getting a board made**
- Fab package (Gerbers, drill, positions, BOM) with a Gerber viewer, autoplace, stitching vias, thermal estimate, return-path check, enclosure export.
- Import from EAGLE, Altium or EasyEDA through KiCad's importers.

**Working with others**
- Git version history with automatic snapshots, a branch picker and diffs.
- Share a live session on your LAN with a PIN or QR code: view, comment or edit roles.

## Use it from your own agent

Every check is also a CLI tool with `--json` output and exit codes an agent can branch on
(ERC, DRC, netlist, BOM, fab, render, SPICE, HDL synthesis and simulation, SKiDL):

```bash
netloom kicad_erc ~/Netloom/my-board/my-board.kicad_sch --json
```

And the same tools the in-app agent uses are an MCP server, for Claude Code, Codex or any MCP client:

```bash
claude mcp add netloom -- netloom mcp --project ~/Netloom/my-board
```

The [tool guide](docs/netloom.md) and the [manual](docs/reference/manual.md#command-line-tools) list every tool.

## Privacy and safety

- Netloom listens on `127.0.0.1` only. It has no login, so do not expose the port to networks you do not trust. Session sharing opens a separate LAN listener with PINs and roles, without TLS.
- Your design goes only to the model provider you choose, and only when you send the agent a message. With Ollama or LM Studio nothing leaves your machine.
- The agent's file access is limited to the project folder and the folders in `NETLOOM_ROOTS`.

## Requirements

- macOS on Apple silicon or Intel with [Homebrew](https://brew.sh) (the installer offers to install it), or
  Linux / WSL with Docker. KiCad 10, which the installer brings along.
- About 3 GB of disk space for KiCad, its libraries and the tools.

## Status

Netloom is young and moves fast. The file formats are KiCad's own, so your designs are safe, but
the app's settings and APIs can still change between versions. Bug reports and ideas are welcome
in [Issues](https://github.com/HanSur94/netloom/issues).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the dev setup and how the tests run. Security issues:
see [SECURITY.md](SECURITY.md).

## Credits

Netloom stands on [KiCad](https://www.kicad.org), [ngspice](https://ngspice.sourceforge.io),
[Freerouting](https://github.com/freerouting/freerouting), [three.js](https://threejs.org),
[PDF.js](https://mozilla.github.io/pdf.js/), [Mermaid](https://mermaid.js.org),
[easyeda2kicad](https://github.com/uPesy/easyeda2kicad.py), [SKiDL](https://github.com/devbisme/skidl),
[kiutils](https://github.com/mvnmgrx/kiutils) and the IBM Plex typefaces. Netloom is not affiliated
with the KiCad project.

## License

[MIT](LICENSE). KiCad, ngspice and the other tools it runs keep their own licenses.
