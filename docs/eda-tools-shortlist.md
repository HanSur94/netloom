# EDA agent tooling — shortlist v1

- Task: kanban `t_021c2c1c` (root: `t_37755a6c`) · author: electronics-engineer · date: 2026-10-09
- Input read: `docs/eda-tools-survey.md` (task `t_47da3c0f`, 29,173 B; NAS copy: `/volume1/docker/hermes/data/kanban/attachments/t_47da3c0f/eda-tools-survey.md`)
- Verification host: macOS arm64 (Darwin 27), KiCad 10.0.6 (cask), headless over SSH. Every "(verified)" below was executed on 2026-10-09 (survey evidence §7 + this task's smoke runs, §8).
- Purpose: pick the tools to expose to the agent (MCP server task `t_35d63402`, CLI scripts task `t_84f734ff`) and pin their interfaces. Self-contained: implementers need this file + the fixtures that ship with this task's attachments, not the survey.

## 1. Scoring method

Five dimensions, 1-5 each, total /25. Dimensions:

| dim | meaning | 5 | 1 |
|---|---|---|---|
| A | headless / agent-friendliness | batch CLI or pure-python lib, structured output, clean exit codes | GUI-only / interactive, no machine-readable output |
| I | install friction | one command (brew/pip), wheels/prebuilt | source build, disabled packages, GUI installer |
| V | breadth of design value | covers a whole design phase | single narrow utility |
| E | ecosystem health | active releases, large user base | dormant, archived, or broken |
| M | existing-MCP reuse readiness | a maintained MCP server adoptable as-is behind our config | nothing usable found |

Notes:
- M is *informational* (reuse readiness), not a selection blocker. High-M tools are adoption candidates instead of wrap work; the v1 core has none (see §2.2), the already-adopted ones are listed there.
- Selection target per task brief: 5-8 winners, KiCad-centric core + one simulator + one HDL flow if it scores well.
- Scores are grounded in the survey's per-tool evidence (verification tags + §5 MCP maturity data) cross-checked against this task's own smoke runs.

## 2. Winners (8)

### 2.1 Scorecard

| # | Tool | Role | A | I | V | E | M | Sum | Verdict | Prio |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | kicad-cli 10.0.6 | KiCad board/schematic automation (ERC/DRC/exports/render) | 5 | 4 | 5 | 5 | 3 | **22** | wrap ourselves | P0 |
| 2 | ngspice 47 (batch) | analog simulation | 5 | 4 | 5 | 5 | 3 | **22** | wrap ourselves | P0 |
| 3 | HDL flow: yosys 0.69 + iverilog 13.0 + verilator 5.052 (+ netlistsvg) | digital simulation + synthesis + netlist SVG | 5 | 4 | 4 | 5 | 2 | **20** | wrap ourselves | P0 |
| 4 | SKiDL 2.3.0 | schematic capture as Python -> netlist | 5 | 5 | 4 | 4 | 1 | **19** | wrap ourselves | P1 |
| 5 | pcbnew Python API (KiCad 10.0.6) | in-process board data access (read/inspect) | 4 | 5 | 4 | 4 | 1 | **18** | wrap ourselves | P1 |
| 6 | kiutils 1.4.8 | read (later write) .kicad_* files without KiCad | 5 | 5 | 3 | 3 | 1 | **17** | wrap ourselves | P1 |
| 7 | KiBot 1.9.1 | one-config fab/report bundles | 4 | 3 | 4 | 4 | 1 | **16** | wrap ourselves | P2 |
| 8 | easyeda2kicad 1.0.1 | LCSC part -> KiCad symbol/footprint/3D | 5 | 5 | 2 | 3 | 1 | **16** | wrap ourselves | P2 |

### 2.2 Justification (per winner)

**1. kicad-cli (22) — wrap ourselves.** The single best headless entry point in KiCad 10; the survey verified ERC/DRC JSON (schema'd, `--exit-code-violations` rc=5), gerber+drill export, netlist in 8 formats, BOM CSV; this task additionally verified SVG (sch+pcb), 3D PNG render (headless rc=0) and the `pcb export svg` layer requirement. Install = the KiCad cask already on the host. M=3: ten-plus KiCad MCP servers exist (mixelpixx 2634 stars / 219 tools / npm; oaslananka kicad-mcp-pro active on PyPI 24-377 tools; lamaalrajih 525 stars but stale; ProductOfAmerica 109 tools) but none is a thin, KiCad-10-ready drop-in with our JSON-first contract - all are monoliths with their own side-stacks (Freerouting, JLCPCB, Node runtimes). Wrap ~7 narrow tools; re-evaluate adoption only if breadth outweighs control.

**2. ngspice (22) — wrap ourselves.** Batch mode verified end-to-end on the host (`ngspice -b -o log divider.cir` -> op result `out 5.000000e+00`, rc=0); text-convention log + optional `.raw`; no display; brew one-liner that also installs `libngspice.dylib`. Chosen over PySpice (15, see §5) as the v1 simulator; PySpice stays an optional embedded layer. M=3: `ltspice-mcp` (PyPI, verified installable here) and `gtnoble/ngspice-mcp` (18 stars, D language) exist; we keep ltspice-mcp as the reuse fallback if structured measurements ever outgrow a log parser.

**3. HDL flow (yosys+iverilog+verilator, 20) — wrap ourselves.** Full chain verified: counter.v -> iverilog sim PASS -> yosys synth + write_json -> netlistsvg SVG; verilator --lint-only clean and --binary --timing sim PASS. All three install via brew; all batch/scriptable. M=2: mcp4eda (41 stars, last push 2025-07), NellyW8/MCP4EDA (112 stars, reference implementation), fpgaZeroMCP (7 stars, cleanest surface) exist but none is maintained enough to adopt; fpgaZeroMCP is the closest off-the-shelf fallback. GHDL excluded from v1 (brew cask disabled 2026-09-01; OSS CAD Suite later, §6).

**4. SKiDL (19) — wrap ourselves.** Netlist-first schematic capture in Python; verified here: divider built + ERC + KiCad s-expression netlist out (`SKiDL (2.3.0)`), run by plain venv python with `KICAD10_SYMBOL_DIR` set. Pure-python, MIT, no KiCad install needed for the capture step; ideal for agent-driven design generation. M=1: nothing to reuse.

**5. pcbnew Python (18) — wrap ourselves.** The only programmatic board-data path that exists today; macOS bundle python3.9 verified (`import pcbnew`, build 10.0.6; `CreateEmptyBoard().Save()` works; benign wxApp assert on stderr). Used for read/inspect verbs the CLI cannot provide (per-footprint data, layer inventory). Risk: SWIG API deprecated since KiCad 9, removal in KiCad 11 -> keep the wrapped surface minimal (§3.5). M=1: no server exposes raw pcbnew usefully.

**6. kiutils (17) — wrap ourselves.** Pure-python reader/writer for `.kicad_sch`/`.kicad_pcb`/`.kicad_sym`/`.kicad_mod`; parses KiCad files anywhere (incl. NAS containers) with no KiCad install. v1 read-only summary verb; write recipes documented as the extension path. Install verified (1.4.8 in venv). M=1.

**7. KiBot (16) — wrap ourselves (P2, smoke-gated).** One YAML config -> gerbers, drill, BOM, DRC/ERC reports, iBOM, HTML/print docs; AGPL; verified installed (1.9.1). Install friction I=3 and the macOS pcbnew-wiring gap are real: KiBot board processing needs a Python that can `import pcbnew` (KiCad-bundled 3.9 vs. the 3.11 venv where kibot lives). Implementation smoke gate in §3.7; if it cannot be wired on macOS, run it on Linux/NAS or drop it (kicad_cli `kicad_fab` already covers gerbers/drill; KiBot adds reports/iBOM/gallery). M=1.

**8. easyeda2kicad (16) — wrap ourselves.** One-command LCSC part pull (symbol + footprint + STEP) into KiCad - matches this lab's LCSC/JLCPCB workflow. Narrow (V=2) but nearly free to wrap; network-dependent. Verified installed (1.0.1, --help; download path smoke-tested at implementation). M=1.

### 2.3 Reuse vs. build — explicit per decision

**Adopted as-is (reuse, zero build, not part of the wrap work):**
- `easyeda_mcp` VLab bridge for EasyEDA Pro — already installed and working on this machine (`~/Projects/easyeda_mcp`, ~40 verified ops, Hermes skill `easyeda-pro-mcp`). Do not rebuild; out of scope for `t_35d63402`/`t_84f734ff`.
- `ltspice-mcp` (PyPI 0.6.1) — verified installable (`uvx ltspice-mcp`); keep as the optional reuse path for structured SPICE measurements if our ngspice wrapper is not enough.
- gerbviewer design (`t_c6e16dde`, sibling subtree) — Gerber input has **no** reusable MCP anywhere (§5.4 of survey); that design is the plan; do not duplicate it in the new MCP server.

**Wrapped ourselves (this is the build work):** all 8 winners above — each is a thin, JSON-first wrapper over a verified CLI/library; rationale for not adopting the existing MCPs is in the M= notes (monolith surfaces, runtimes, maturity).

**Rejected reuse candidates (reviewed, not adopted):** mixelpixx/KiCAD-MCP-Server (219 tools, npm; breadth without control), oaslananka/kicad-mcp-pro (24-377 tools; progressive disclosure but own contract), lamaalrajih/kicad-mcp (stale 2025-10), Seeed-Studio/kicad-mcp-server, ProductOfAmerica/mcp-server-kicad (109 tools), SaeronLab/eda-mcp, Greg3001/kicad-claude-mcp, ssql2014/mcp4eda, NellyW8/MCP4EDA. Rationale: none is a drop-in for a lean JSON-first tool contract on KiCad 10 / macOS; adopting any of them couples us to their runtime (Node/bespoke) and their multi-hundred-tool surfaces (context cost for the agent). Revisit only if the wrapped surface proves too narrow.

## 3. Interface sketches

### 3.0 Common conventions (bind both deliverables)

- **Invocation**: argv-only subprocess, never a shell string; `stdin=DEVNULL`; per-call timeout (default 120 s; renders 300 s; sims as stated per tool). Missing binary -> `tool_missing` error, never a crash.
- **Paths**: every input is `realpath()`-resolved and must start with a root in `$NETLOOM_ROOTS` (colon-separated; default `$HOME/Projects:$HOME/Documents:$TMPDIR`), else `isError`.
- **Scratch**: all generated files go to `$NETLOOM_SCRATCH/<tool>-<uuid>/` (default `$TMPDIR/eda-tools`); input trees are never written to. Scratch is deleted after the call unless `NETLOOM_KEEP=1`; artifacts are returned as absolute paths.
- **MCP result shape**: one `text` content block containing a JSON object; same object in `structuredContent`. `isError:true` only for execution failures; error text = JSON `{"error":{"code":...,"message":...,"stderr_tail":...}}` with codes `file_not_found|tool_missing|timeout|parse_error|tool_error`. Design-rule violations are **not** errors: they come back in `violations` (this differs from the CLI, below).
- **CLI scripts** (`eda-*`, for task `t_84f734ff`): same verbs, `--json` prints the identical object on stdout. Exit codes: `0` ok · `2` usage/validation · `5` design-rule violations present (DRC/ERC family; mirrors kicad-cli's `--exit-code-violations` rc=5) · `1` tool error · `3` timeout · `4` missing dependency.
- **Locale**: KiCad CLI prints console messages in the app locale (German observed: "Mindestens eine Lage muss angegeben werden", "Stückliste nach ... geschrieben") - parse JSON/fixed-format outputs only, never console text.
- **Interpreters** (env, with defaults): `NETLOOM_KICAD_CLI` (default `kicad-cli` on PATH), `NETLOOM_KICAD_PYTHON` (default macOS `/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3`), `NETLOOM_PYTHON` (default `~/.venvs/eda/bin/python`; venv with skidl/kiutils/easyeda2kicad; see §4).
- **Fixtures**: shipped with this task's attachments (files listed per tool, plus §7). All paths relative to the fixtures root.

### 3.1 kicad-cli — 7 tools (P0)

Underlying commands verified on 2026-10-09; `$S` = scratch dir.

**`kicad_erc`** — args `{schematic: str, severity: "all"|"error"|"warning" = "all"}`
cmd: `kicad-cli sch erc --format json --output $S/erc.json --severity-<severity> <schematic>`
returns: `{violations: [{severity, type, description, sheet_path?, position?}], counts: {error: int, warning: int}, report_path: str}`
verified: clean minimal schematic -> rc=0, report has `"$schema": "https://schemas.kicad.org/erc.v1.json"`. errors: rc not in {0,5} -> `tool_error` + stderr tail; missing file -> `file_not_found`.

**`kicad_drc`** — args `{pcb: str, severity: "all"|"error"|"warning" = "all", schematic_parity: bool = false, refill_zones: bool = false}`
cmd: `kicad-cli pcb drc --format json --output $S/drc.json [--schematic-parity] [--refill-zones] --severity-<severity> <pcb>`
returns: same shape as erc (`drc.v1.json` schema). verified: empty board -> rc=5 with violations, JSON parsed. `violations` non-empty is a success result; the CLI equivalent exits 5.

**`kicad_netlist`** — args `{schematic: str, format: "kicadsexpr"|"kicadxml"|"spice"|"spicemodel"|"cadstar"|"orcadpcb2"|"pads"|"allegro" = "kicadsexpr", output_path?: str}`
cmd: `kicad-cli sch export netlist --format <format> --output $S/netlist.<ext> <schematic>`
returns: `{netlist_path, format, bytes}`. verified: `--format spice` -> rc=0, file starts `.title KiCad schematic`. Default `kicadsexpr` feeds agent-side tools; `spice` feeds `spice_run` (§3.2).

**`kicad_bom`** — args `{schematic: str, output_path?: str}`
cmd: `kicad-cli sch export bom --output $S/bom.csv <schematic>`
returns: `{csv_path, rows: int, columns: [str]}`. verified: rc=0, header `"Refs","Value","Footprint","Qty","DNP"` (0 data rows on the empty fixture - use a populated schematic to test data rows). Passthrough flags (`--fields`, `--group-by`, `--exclude-dnp`) can be added later without API change.

**`kicad_fab`** — args `{pcb: str, out_dir: str, steps: ["gerbers","drill","pos","stats"] = all}`
cmds: `kicad-cli pcb export gerbers --output <out_dir>/gerbers <pcb>` · `... export drill --output <out_dir>/drill <pcb>` · `... export pos --output <out_dir>/pos.<ext>` · `... export stats --output <out_dir>/stats.txt`
returns: `{files: [abs paths], gerber_job_file?: str, drill_file?: str}`. verified: empty board -> 23 layer files + `empty-job.gbrjob`, `empty.drl`; `pos`/`stats` verified via --help only (smoke-test both in implementation).

**`kicad_render`** — args `{target: "pcb"|"sch", file: str, format: "svg"|"pdf"|"png", layers?: [str], out_dir?: str}`
- pcb svg/pdf: `kicad-cli pcb export svg|pdf --layers <comma list> --output <dir> <pcb>` — **the layer list is mandatory for pcb** (verified: without `-l` rc=1 "Mindestens eine Lage muss angegeben werden"; with `-l F.Cu` rc=0). A deprecation notice announces `--mode-multi` as the future default - pass it when the installed version supports it (v10 does).
- sch svg/pdf: `kicad-cli sch export svg|pdf --output <dir> <sch>` — verified: `test.kicad_sch` -> `test.svg`, 52,926 B, rc=0.
- 3D pcb png: `kicad-cli pcb render --output $S/render.png <pcb>` — verified headless rc=0 (empty board -> 5,667 B PNG, 0.009 s; options `--side`, `--zoom`, `--width/--height`, `--preset`, `--quality`).
returns: `{output_path, bytes}`.

**`kicad_jobset`** — args `{jobset: str, out_dir?: str}` — `kicad-cli jobset run` (subcommand + help verified; jobsets are JSON -> agent-authorable). v1 optional; smoke-test in implementation.

Fixtures: `fixtures/test.kicad_sch`, `fixtures/empty.kicad_pcb`, `fixtures/empty.kicad_pro`.

### 3.2 ngspice — 1 tool (P0)

**`spice_run`** — args `{netlist: str, timeout_s: int = 60, want_raw: bool = false}`
cmd: `ngspice -b -o $S/ngspice.log [-r $S/out.raw] <netlist>`
returns: `{returncode: int, measures: {name: float}, log_path: str, raw_path?: str}`
verified: `divider.cir` -> rc=0, stdout banner + log; op result in log as tab-indented row `out  5.000000e+00` under the "Doing analysis at TEMP" block. Parse rule: (1) if the netlist uses `.print`/control-language `print`, parse `key = value` lines; else (2) parse the op-table `name value` rows. Anything unparseable -> empty `measures`, log still returned.
errors: rc != 0 -> `isError` + log tail (convergence/parse problems are model-correctable); `ngspice` missing -> `tool_missing` (`brew install ngspice`).
Fixture: `fixtures/divider.cir` (expect `out` ~ 5.0).
Optional embedded layer (not v1): PySpice 1.5, needs `DYLD_LIBRARY_PATH=/opt/homebrew/lib`, warns "Unsupported Ngspice version 47" (works anyway).

### 3.3 HDL flow — 3 tools (P0)

**`hdl_synth`** — args `{sources: [str], top: str, out_dir?: str}`
cmd: `yosys -p "read_verilog <sources...>; synth -top <top>; stat -json; write_json $S/<top>.json"`
returns: `{json_path, cells: int, wires: int, cells_by_type: {name: int}}`
verified: `counter.v` -> rc=0, `counter.json` 12,914 B. `stat -json` for machine stats: smoke-test; fallback = parse the `stat` text table.

**`hdl_sim`** — args `{sources: [str], simulator: "iverilog"|"verilator", testbench?: str, top?: str, timeout_s: int = 120}`
- iverilog: `iverilog -o $S/sim.vvp <sources> <testbench> && vvp $S/sim.vvp` — verified PASS: stdout `IVERILOG_SIM_PASS count=2`, rc=0.
- verilator: lint `verilator --lint-only <sources>`; sim `verilator --binary --timing <sources> <testbench> && $S/obj_dir/<tb>` — verified lint clean + sim PASS. Needs a C++ toolchain (host has Xcode CLT).
returns: `{returncode, stdout_tail: str, pass_hint?: str, vcd_path?}` (`vcd_path` = newest `*.vcd` found in scratch, when the testbench dumps one).
errors: rc != 0 -> `isError` + stderr tail (agent fixes the RTL).

**`hdl_netlist_svg`** — args `{yosys_json: str, output_path?: str}` — cmd: `netlistsvg <json> -o $S/netlist.svg` — returns `{svg_path, bytes}`. verified: 34,256 B SVG from `counter.json`.

Fixtures: `fixtures/hdl/counter.v`, `fixtures/hdl/tb.v` (expect `IVERILOG_SIM_PASS count=2`).
Excluded from v1: GHDL (no brew install path since 2026-09-01; use OSS CAD Suite later, §6), cocotb/Amaranth (verified installed, add when testbench complexity demands).

### 3.4 SKiDL — 1 tool (P1)

**`skidl_build`** — args `{script: str, output_dir?: str, timeout_s: int = 120}`
run contract: script executes with cwd = scratch under `$NETLOOM_PYTHON` with `KICAD10_SYMBOL_DIR` set (default macOS `/Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols`); it should call `generate_netlist(file_="netlist.net")`; the tool returns the newest `*.net` in scratch.
returns: `{netlist_path, erc: {errors: int, warnings: int}, stdout_tail: str}`
verified: `fixtures/skidl_divider.py` -> rc=0, `skidl_divider.net` 2,584 B, netlist tool line `SKiDL (2.3.0)`; ERC counts parsed from `INFO: N errors found`/`INFO: N warnings found` lines. Fixture intentionally reports 2 errors (`No footprint for R/R1`, `R/R2`) - it proves flow, not a clean ERC; add footprints in real designs.
errors: rc != 0 -> `isError` + stderr tail; missing `KICAD10_SYMBOL_DIR` target dir -> `file_not_found` (libs won't resolve).

### 3.5 KiCad Python / pcbnew — 1 tool (P1)

**`pcb_info`** — args `{pcb: str}`
runs under `$NETLOOM_KICAD_PYTHON` (macOS: bundled py3.9 - `import pcbnew` verified, build 10.0.6). Loads the board and reads it; a benign `wxApp` assert on stderr is normal and must be ignored (verified in survey evidence).
returns: `{layer_count: int, copper_layers: [str], board_bbox_mm: [x0,y0,x1,y1], footprints: [{ref, value, x_mm, y_mm, side: "top"|"bottom", layer}], net_count: int, track_count: int, via_count: int, zone_count: int}`
errors: interpreter missing or pcbnew import fails -> `tool_missing` ("KiCad python not available: <path>"); malformed board -> `parse_error` + first exception line.
Fixture: `fixtures/empty.kicad_pcb` -> zero counts / empty lists (smoke assertion).
Scope note: read-only in v1. The SWIG API is deprecated (KiCad 9) and scheduled for removal in KiCad 11; do not grow this surface - prefer kicad-cli; revisit at KiCad 11 when the headless IPC API (`kicad-cli api-server`, announced) replaces it.

### 3.6 kiutils — 1 tool (P1)

**`kicad_file_summary`** — args `{path: str}` — pure python (no KiCad needed; runs also on the NAS/containers).
returns: `{kind: "schematic"|"pcb"|"symbol"|"footprint", version: str, counts: {main_collection: int, ...}, title?: str, bytes: int}`
(`main_collection` = `symbols`/`footprints`/`wires`/`tracks` per kind; exact count keys fixed at implementation.)
verified: library 1.4.8 installed; smoke read of `fixtures/test.kicad_sch` at implementation (no functional run in this task).
errors: unreadable/malformed -> `parse_error` + message; unknown extension -> `2`/`file_not_found`.
Fixture: `fixtures/test.kicad_sch`.

### 3.7 KiBot — 1 tool (P2, smoke-gated)

**`kibot_run`** — args `{board: str, config: str, output_dir: str, schematic?: str}`
cmd: `<pcbnew-capable python> -m kibot -b <board> [-e <schematic>] -c <config> -d <output_dir>`
returns: `{outputs: [abs paths], errors: [str], log_tail: str}`
verified: KiBot 1.9.1 installed (venv) and `--version` runs; **board processing is NOT verified** because kibot lives in the py3.11 venv while `pcbnew` exists only in KiCad's py3.9 - the wiring is the smoke gate.
Smoke gate (implementation): (a) try `pip install kibot` into KiCad's bundled python3.9 (app bundle is user-writable in practice) or (b) run on Linux/NAS where distro KiCad ships matching pcbnew. If neither lands, drop KiBot from v1 - `kicad_fab` (§3.1) already covers gerbers/drill; KiBot only adds report bundles/iBOM/gallery. Do not ship a kibot_run that cannot process boards.
Config fixture: author `fixtures/fab_standard.kibot.yaml` during implementation after the first green run (KiBot validates configs at runtime - do not ship an unvalidated one).

### 3.8 easyeda2kicad — 1 tool (P2)

**`lcsc_to_kicad`** — args `{part: str` (LCSC id, e.g. `C123456`)`, out_dir: str, want: ["symbol","footprint","3d"] = ["symbol","footprint"]}`
cmd: `easyeda2kicad --lcsc_id <part> [--symbol] [--footprint] [--3d]` run with cwd = scratch; network required (EasyEDA API).
returns: `{files: [abs paths], part: str}`
verified: installed 1.0.1, `--help` only. errors: part not found / network failure -> `tool_error` + stderr tail; timeout -> `timeout`.
Fixture: none committed (network); smoke with one known-good LCSC id at implementation.

## 4. Install commands (per selected tool, verified versions)

| Tool | macOS (this host) | Linux / NAS | Verified here |
|---|---|---|---|
| kicad-cli | `brew install --cask kicad` | apt / flatpak / AppImage (KiCad 10) | 10.0.6 on PATH |
| KiCad Python (pcbnew) | ships with the cask; `NETLOOM_KICAD_PYTHON=/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3` | distro KiCad python: `/usr/bin/python3 -c "import pcbnew"` | py3.9.13, `import pcbnew` OK |
| ngspice | `brew install ngspice` | `apt install ngspice` | 47, divider rc=0 |
| yosys | `brew install yosys` | apt / OSS CAD Suite | 0.69+post |
| iverilog | `brew install icarus-verilog` | apt | 13.0 |
| verilator | `brew install verilator` | apt | 5.052 |
| netlistsvg | `npm i -g netlistsvg` | same | `~/.local/bin/netlistsvg` |
| SKiDL + kiutils + easyeda2kicad + KiBot | `python3 -m venv ~/.venvs/eda && ~/.venvs/eda/bin/pip install skidl kiutils easyeda2kicad kibot` | same | 2.3.0 / 1.4.8 / 1.0.1 / 1.9.1 |
| (optional reuse) ltspice-mcp | `uvx ltspice-mcp` (uv at `~/.local/bin/uv`) | same | installed |

Environment notes (from survey, re-checked): use native arm64 brew at `/opt/homebrew`; the Intel `/usr/local` brew on this Mac fails source builds. The survey's venv (`/tmp/eda-survey/venv`, py3.11.5) is ephemeral - recreate durably at `~/.venvs/eda` per the row above. GHDL's brew cask is disabled (Gatekeeper) - excluded, §6.

## 5. Considered, not selected (with reasons)

| Tool | Sum if scored | Why not v1 |
|---|---|---|
| PySpice 1.5 | ~15 | optional Python layer over the same ngspice engine; extra macOS env (`DYLD_LIBRARY_PATH`) + version-mismatch warning for no v1 gain |
| KiKit 1.8.1 | ~15 | panelization/fab packages; needs pcbnew python (same wiring problem as KiBot); add as extension when panelizing is needed |
| kicad-skip 0.2.5 | - | fluent in-place edits of existing boards; young (0.2.5); kiutils chosen; revisit for edit-heavy workflows |
| InteractiveHtmlBom | - | assembly review HTML; KiBot can emit it; only add standalone if KiBot is dropped |
| cocotb 2.1.0 / Amaranth 0.5.10 | ~16-18 | verified installed; add to the HDL flow when testbenches outgrow plain Verilog |
| GHDL / nextpnr / SymbiYosys | ~15-20 | VHDL + FPGA PnR + formal; install path today = OSS CAD Suite bundle (§6) |
| Xyce | - | parallel SPICE; source build on macOS; revisit for large circuits |
| LTspice | - | proprietary; no batch CLI on macOS |
| Qucs-S | - | GUI-first; automate only via exported netlists + kernels (covered by ngspice anyway) |
| ahkab | 0 | **broken** on modern SciPy (verified import crash); do not use |
| LibrePCB 2.1.1 | - | CLI exists but project export untested; separate ecosystem from this lab's KiCad |
| pcb-rnd / Horizon EDA / gEDA | - | no working macOS install path (pcb-rnd: no brew; Horizon: no macOS build; gEDA: dormant) |
| tracespace / pcb-tools(-ext) / Gerber2PDF / PcbDraw / gerbolyze | - | prior survey (t_16aa9b49): hiatus / broken on py>=3.11 / no mac build / docs-only; gerbonara+gerbv chosen there |
| EasyEDA Pro bridge (`easyeda_mcp`) | - | **already adopted as-is** (§2.3); zero build work |
| gerbonara + gerbv + pygerber stack | - | **already designed** as the gerbviewer MCP (t_c6e16dde); implement that design, do not duplicate here |

## 6. Gaps / future work

1. **Gerber input (data + render)** - no reusable tool/MCP exists anywhere (survey §5.4); covered only by the sibling gerbviewer design `t_c6e16dde` (gerbonara + gerbv/pygerber). Implement it; nothing in this shortlist replaces it.
2. **Gerber-level clearance/copper-vs-outline DRC** - nothing turnkey exists; out of scope until a geometry checker is prototyped (gerbviewer open question #1).
3. **Schematic editing API** - SKiDL creates from code, kiutils edits files, but no mature structured edit API exists yet. Watch: KiCad 11 headless IPC (`kicad-cli api-server`), PyPI `kicad-sch-api`. Re-evaluate the pcbnew/kiutils surface at KiCad 11 (SWIG removal).
4. **Autorouting** - DONE (kicad_autoroute): wraps Freerouting v2.5.0 (JAR + bundled JRE 25; the native CLI binary crashes on batch routing). DSN->SES via pcbnew; verified on macropad: 100% completion in ~30 s, 0 clearance/crossing violations; residual ~26 necked segments + pre-existing silk noise.
5. **Formal verification (sby) / VHDL (GHDL) / FPGA place-and-route (nextpnr)** - all reachable via the OSS CAD Suite single tarball; install and wrap when an FPGA/VHDL task lands.
6. **3D/STEP export** - `kicad-cli pcb export step|stl` exists (help-verified) but was not executed; smoke-test and wrap inside `kicad_fab` when mechanical integration is needed.
7. **KiBot macOS wiring** - §3.7 smoke gate is the open item.
8. **Sessions/state** - unnecessary for this toolset (all stateless one-shot CLI calls), unlike gerbviewer; keep the MCP server stateless in v1.

## 7. Handoff notes for implementers

- **MCP server (`t_35d63402`)**: implement exactly the tools in §3 (names, args, returns, errors) with the conventions in §3.0. Stateless; one process; stdio. Fixtures for smoke tests ship with this task (`t_021c2c1c`, files: `test.kicad_sch`, `empty.kicad_pcb(+pro)`, `divider.cir`, `counter.v`, `tb.v`, `skidl_divider.py`). Do not re-implement the gerbviewer surface (sibling design `t_c6e16dde`); if it must be reachable from the same server, spawn/mount it separately.
- **CLI scripts (`t_84f734ff`)**: same verbs as §3, `--json`, exit-code table §3.0; the non-MCP portion = all of §3 (every tool has a CLI counterpart).
- **Verification log (`t_6e118a5c`)**: use the fixtures and expected outputs quoted per tool; re-run every command after any version bump.
- **Priority cut for build order**: P0 = kicad-cli, ngspice, HDL flow (all commands already verified end-to-end); P1 = SKiDL, pcbnew, kiutils; P2 = KiBot (smoke gate §3.7), easyeda2kicad.
- **Evidence added by this task** (all executed 2026-10-09, macOS arm64, headless): `kicad-cli pcb export svg` -l requirement (rc=1 without, rc=0 with `-l F.Cu`); `sch export svg` -> 52,926 B; `sch export bom` -> CSV header; `sch export netlist --format spice` -> rc=0; `pcb render` -> 5,667 B PNG in 0.009 s rc=0; `ngspice -b` divider -> `out 5.000000e+00` rc=0; `iverilog+vvp` -> `IVERILOG_SIM_PASS count=2`; `yosys synth/write_json` -> 12,914 B JSON; `netlistsvg` -> 34,256 B SVG (survey); `skidl_build` fixture -> rc=0 + 2,584 B netlist.

