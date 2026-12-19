# EDA agent tools — usage guide

How an agent uses this lab's EDA tooling: the **`eda-mcp` MCP server** (15 tools, stdio),
the **`scripts/netloom` CLI wrappers** (14 tools + `common.py`), and the raw
`kicad-cli` / `ngspice` / `gerbv` commands they wrap. Self-contained.

> Rev 2026-10-10b: the MCP `kicad_file_summary` KiCad-10 pad-net gap found in
> the original validation is fixed (see §7, item 1).

Verified 2026-10-10 on macOS arm64 (MacBook, headless over SSH):
kicad-cli 10.0.6 (cask) · ngspice-47 · yosys · iverilog 13 · verilator 5.052 ·
netlistsvg · gerbv 4.0 · skidl 2.3.0 / kiutils 1.4.8 / easyeda2kicad 1.0.1 /
kibot 1.9.1 (in `~/.venvs/eda`, kibot also in KiCad's bundled py3.9) ·
python3 3.14.8 (homebrew) / 3.11.5 (anaconda) · mcp SDK 1.30 client.

Validation: the full flow ran on the demo design **`Macropad 3x3 (ESP32-S3)`**
(38 parts, 76.25 × 95.3 mm) through BOTH surfaces — 26 CLI steps + 24 MCP
calls, all commands/timings logged. The demo tree used below lives at
`/private/tmp/eda-validate/` (Mac) so every command in this document is
re-runnable as written; durable copies in `evidence2/` (§8).

Pinned revisions: `eda_mcp` tool modules sha256 → `evidence2/eda_mcp_hashes.txt`
(validated state 2026-10-10 00:04; the t_6a040df9 reconcile pass was finishing
its README at that time — tool names below are the live 15-tool surface);
CLI scripts = commit `b14e7fb` of `~/Documents/10_Projects/eda-agent-tools`.

---

## 1. The two surfaces

### 1.1 MCP server `eda-mcp` (stdio, 15 tools)
Path: `~/tools/eda_mcp`. Client config (verified from a neutral cwd):

```yaml
mcp_servers:
  eda:
    command: ~/.local/bin/uv
    args: [run, --directory, ~/tools/eda_mcp, python, -m, eda_mcp]
    timeout: 300
```

Every tool returns one `text` content block = a JSON object (also in
`structuredContent`). **`isError:true` only for execution failures** (missing
file, missing binary, timeout, parse error, tool error) — design-rule
violations come back as normal result data.

### 1.2 CLI wrappers `scripts/netloom` (14 tools)
Path: `~/netloom`. Run as
`python3 scripts/netloom/<tool>.py ...` from the repo root. Every tool takes
`--json` (prints ONE JSON object on stdout). Errors go to stderr as
`{"error":{"code","message","stderr_tail"}}` with `--json`, plain text
otherwise. Same verbs and result objects as the MCP tools.

### 1.3 Sandbox + scratch (both surfaces)
- Inputs are `realpath()`-resolved and must live under a root in `$NETLOOM_ROOTS`
  (colon-separated; default `$HOME/Projects:$HOME/Documents:$TMPDIR`). macOS
  pitfall: `/tmp` is NOT under `$TMPDIR` after realpath (`/private/tmp`) — set
  `NETLOOM_ROOTS="...:/private/tmp/eda-validate"` (what the validation runs did).
- Intermediate files go to `$NETLOOM_SCRATCH/<tool>-<uuid>/` and are DELETED after
  the call unless `NETLOOM_KEEP=1`. Keep anything you need: pass `-o` /
  `output_dir` explicitly, or `export NETLOOM_KEEP=1`.
- Env overrides: `NETLOOM_KICAD_CLI`, `NETLOOM_KICAD_PYTHON`, `NETLOOM_PYTHON`,
  `NETLOOM_NGSPICE`, `NETLOOM_YOSYS`, `NETLOOM_IVERILOG`, `NETLOOM_VERILATOR`,
  `NETLOOM_NETLISTSVG`, `NETLOOM_SCRATCH`, `NETLOOM_KEEP`, `NETLOOM_ROOTS`.

## 2. When to use which tool

| Want | Use | Output |
|---|---|---|
| Schematic rule check | MCP `kicad_erc` / CLI `kicad_erc.py` | violations JSON, counts |
| Board rule check | MCP `kicad_drc` / CLI `kicad_drc.py` | violations JSON, counts |
| Connectivity netlist | MCP `kicad_netlist` / CLI `kicad_netlist.py` (`--format kicadxml`) | netlist file |
| SPICE view of schematic | same, `--format spice` | .cir stub (IC pins as `__U3` stubs) |
| Part list / sourcing | MCP `kicad_bom` / CLI `kicad_bom.py` | CSV + row count |
| Fab package (gerbers+drill+pos+stats) | MCP `kicad_fab` / CLI `kicad_fab.py` | bundle under out dir |
| Look at schematic/board (image) | MCP `kicad_render` / CLI `kicad_render.py` | SVG/PDF/PNG (3D for pcb png) |
| Render the *exported gerbers* (fab sanity) | raw `gerbv` (not wrapped) | PNG |
| One-config fab/report bundle | MCP `kibot_run` | gerbers/drill/pdf per YAML |
| Analog sim of a subcircuit | MCP `spice_run` / CLI `spice_run.py` | `.meas`/op values JSON |
| Verilog synth stats | MCP `hdl_synth` / CLI `hdl_synth.py` | cell/wire stats + JSON |
| Verilog sim / lint | MCP `hdl_sim` / CLI `hdl_sim.py` | pass hint, VCD |
| Netlist drawing | MCP `hdl_netlist_svg` / CLI `hdl_netlist_svg.py` | SVG |
| Build netlist from Python (SKiDL) | MCP `skidl_build` / CLI `skidl_build.py` | .net + ERC counts |
| Board data read-out (pcbnew) | MCP `pcb_info` / CLI `pcb_info.py` | structured board data |
| Auto-place unplaced parts in outline | CLI `pcb_autoplace.py` | placed/overflow JSON, `place-overflow` gate |
| File summary w/o KiCad (kiutils) | MCP `kicad_file_summary` / CLI `kicad_file_summary.py` (KiCad-10 pad-net gap fixed 2026-10-10, §7) | counts JSON |
| LCSC/EasyEDA part → KiCad libs | MCP `lcsc_to_kicad` (network) / CLI `part_fetch.py` | .kicad_sym/.kicad_mod + project lib tables |
| Run a script under KiCad's python | CLI `kicad_python.py run -` | script stdout |
| Anything neither wrapper covers | raw `kicad-cli` (§6) | native outputs |

## 3. Install prerequisites (macOS, versions verified on this host)

| Tool | Install | Needed by |
|---|---|---|
| kicad-cli | `brew install --cask kicad` (10.0.6) | all kicad_* tools |
| KiCad bundled python (pcbnew) | ships with cask; `NETLOOM_KICAD_PYTHON` overrides | `pcb_info`, `kicad_python`, `kibot_run` |
| ngspice | `brew install ngspice` (47) | `spice_run` |
| yosys | `brew install yosys` | `hdl_synth` |
| iverilog + vvp | `brew install icarus-verilog` (13) | `hdl_sim` default |
| verilator | `brew install verilator` (5.052) | `hdl_sim --simulator verilator` |
| netlistsvg | `npm i -g netlistsvg` (→ `~/.local/bin`) | `hdl_netlist_svg` |
| venv with skidl/kiutils/easyeda2kicad/kibot | `python3 -m venv ~/.venvs/eda && ~/.venvs/eda/bin/pip install skidl kiutils easyeda2kicad kibot` | `skidl_build`, `kicad_file_summary` |
| kibot + wxPython in KiCad py3.9 | `…/KiCad.app/…/python3 -m pip install --no-compile kibot wxpython` (`--no-compile` REQUIRED) | `kibot_run` |
| gerbv | `brew install gerbv` (4.0) | raw fab render check |
| labwired | release binary from <https://github.com/w1ne/labwired-core/releases> on `PATH`; `NETLOOM_LABWIRED` overrides (§3.1) | firmware run |
| uv | `~/.local/bin/uv` (already present) | running the MCP server |

### 3.1 Firmware run with LabWired (optional)

A firmware run executes a microcontroller's firmware in LabWired and couples it
to the circuit of the schematic. Install it by downloading a release binary from
<https://github.com/w1ne/labwired-core/releases> and either putting `labwired`
on `PATH` or setting `NETLOOM_LABWIRED` to its full path (the variable wins over
`PATH`). Without it the firmware run reports `tool_missing`; everything else
keeps working.

Per coupling step (default 10 µs) the MCU firmware and a built-in analog solver
exchange values: driven pins set the circuit's nets, ADC channels read nets back.
Not simulated: subcircuits and vendor models, digital peripherals, timing finer
than the coupling step, and anything that downloads or uses hosted services.
The end-to-end check against a real LabWired is `tests/test_firmware_run_labwired.py`
(skipped when LabWired is missing).

Environment notes (all hit during validation):
- Non-login shells may not have `/opt/homebrew/bin` on PATH — export it first.
- The default `brew` on PATH is Intel `/usr/local` (broken source builds here);
  use `/opt/homebrew/bin/brew`.
- kiutils/skidl/easyeda2kicad resolve via `~/.venvs/eda/bin/python` (default
  `NETLOOM_PYTHON`); the MCP server keeps its own venv dependency-thin.

## 4. Exit codes & error contracts

CLI (`--json` gives the JSON report on stdout; errors as JSON on stderr):

| rc | meaning | observed example |
|---|---|---|
| 0 | ok (clean ERC on `samples/rc_led` → rc=0) | 23/26 |
| 1 | tool error (subprocess failed / output unparseable) | — |
| 2 | usage/validation (bad args, missing file, outside NETLOOM_ROOTS) | `kicad_erc.py out2/nope.kicad_sch --json` → rc=2, stderr `{"error":{"code":"file_not_found",...}}` |
| 3 | timeout | — |
| 4 | missing dependency (binary/interpreter absent) | `NETLOOM_KICAD_CLI=/nonexistent/kicad-cli …` → rc=4, `{"error":{"code":"tool_missing",...}}` |
| 5 | design-rule violations present (ERC/DRC family only) | macropad ERC (1 warning) → rc=5; broken fixture → rc=5 |

MCP: no exit codes. Execution failures → `isError:true` + `{"error":{"code":
"file_not_found|tool_missing|timeout|parse_error|tool_error","message",...}}`.
Observed: missing file → `file_not_found`; kiutils choke → `parse_error`.
Violations are success results. Per-call timeouts are enforced server-side
(default 120 s, renders 300 s).

## 5. Capability reference (observed on the macropad demo)

Demo paths used below:
`D=/private/tmp/eda-validate/demo/macropad`, CLI repo
`~/Documents/10_Projects/eda-agent-tools` (cwd for CLI commands).

### 5.1 ERC — `kicad_erc`
- MCP: `kicad_erc(schematic, severity="all")`
- CLI: `python3 scripts/netloom/kicad_erc.py $D/macropad.kicad_sch --json` (rc=5, 0.96 s)
- Returns: `{violations:[{severity,type,description,sheet_path,position}], counts:{error,warning}, report_path}`.
- Observed: 1 warning `lib_symbol_mismatch` (U2), 0 errors. `--severity error|warning` narrows; rc=0 when nothing matches (clean sample → rc=0, 0.80 s).
- Errors: rc=1 unparseable, rc=4 kicad-cli missing. `description` may be localized (German) — branch on `type`/`severity`.

### 5.2 DRC — `kicad_drc`
- MCP: `kicad_drc(pcb, severity="all", schematic_parity=False, refill_zones=False)`
- CLI: `python3 scripts/netloom/kicad_drc.py $D/macropad.kicad_pcb --json` (rc=5, 1.26 s)
- Returns: same shape as ERC. Observed: 24 violations (16 error / 8 warning; clearance + tracks_crossing) — the demo board really has them (rc=5 path demo, not tooling).
- `--schematic-parity`, `--refill-zones` (CLI flags; MCP args) map to kicad-cli.

### 5.3 Netlist — `kicad_netlist`
- MCP: `kicad_netlist(schematic, format="kicadsexpr", output_path?)`
- CLI: `python3 scripts/netloom/kicad_netlist.py $D/macropad.kicad_sch --format kicadxml -o /private/tmp/eda-validate/out2/net.kicadxml --json` (rc=0, 0.51 s; 63,957 B)
- Formats: kicadsexpr (default), kicadxml, spice, spicemodel, cadstar, orcadpcb2, pads, allegro.
- `--format spice` → flat element list (ICs/diodes as `__U3` stubs) for ngspice testbenches (rc=0, 0.52 s).
- Always pass `-o`/`output_path` — default output is scratch (deleted).

### 5.4 BOM — `kicad_bom`
- MCP: `kicad_bom(schematic, output_path?)` → `{csv_path, rows, columns}`
- CLI: `python3 scripts/netloom/kicad_bom.py $D/macropad.kicad_sch -o /private/tmp/eda-validate/out2/bom.csv --json` (rc=0, 0.51 s)
- Observed: 34 rows. Columns naming differs by surface: CLI reports the raw kicad-cli header (`Reference,Value,Footprint,QUANTITY,DNP`), MCP normalizes to `Refs,Value,Footprint,Qty,DNP` — cosmetic.
- `--fields`, `--group-by`, `--exclude-dnp` passthrough (CLI).

### 5.5 Fab package — `kicad_fab`
- MCP: `kicad_fab(pcb, out_dir, steps?)`; CLI: `python3 scripts/netloom/kicad_fab.py $D/macropad.kicad_pcb -o /private/tmp/eda-validate/out2/fab --json` (rc=0, 2.15 s / 2.06 s MCP)
- Layout: `fab/gerbers/` (incl. `*-job.gbrjob`), `fab/drill/*.drl`, `fab/pos.csv`, `fab/stats.json`; returns file list + `gerber_job_file` + `drill_file`.
- Observed: 28 files, drill `macropad.drl`. Always pass `-o`/`out_dir`.

### 5.6 Renders — `kicad_render`
- MCP: `kicad_render(target="sch"|"pcb", file, format="svg"|"pdf"|"png", layers?, out_dir?)`
- CLI: `python3 scripts/netloom/kicad_render.py <file> -o <out dir/file> [--format svg|pdf|png] [--layers …] --json`
- Observed commands:
  - sch svg: `kicad_render.py $D/macropad.kicad_sch -o /private/tmp/eda-validate/out2/sch-svg --json` → 1,947,055 B (0.56 s)
  - sch pdf: `… -o /private/tmp/eda-validate/out2/sch.pdf --format pdf --json` → 140,277 B (0.54 s)
  - pcb 3D png: `… $D/macropad.kicad_pcb -o /private/tmp/eda-validate/out2/pcb-top.png --format png --json` → 78,339 B (1.06 s); MCP named it `render.png` in the given dir; visually verified (USB-C port, 3×3 key matrix, ESP32 module, mounting holes all visible)
  - pcb per-layer svg: `… -o /private/tmp/eda-validate/out2/pcb-svg --layers F.Cu,Edge.Cuts --json` → 2 files (0.64 s)
- pcb svg requires `--layers` (defaults to `F.Cu,Edge.Cuts` in the CLI; MCP requires them for pcb svg); `--mode-multi` is applied automatically. pdf output is a single file.

### 5.7 SPICE — `spice_run`
- MCP: `spice_run(netlist, timeout_s=60, want_raw=False)`; CLI: `python3 scripts/netloom/spice_run.py /private/tmp/eda-validate/sim/en_rc.cir --json` (rc=0, 0.14 s)
- Returns: `{returncode, measures:{name:float}, log_path, errors?}`.
- Observed (macropad EN-net RC testbench, R3 10k / C4 1u): `t63=0.00999722` s (expected R·C = 10 ms, −0.03 %) and `v_at_10ms=2.08594`. LED branch op-point: `i(v1)=-0.00168763` A (≈1.69 mA), `v(led_a)=1.612365` V (0.11 s).
- `.meas` lines win; else op-table node voltages. A failed `.meas` lands in `extra.errors` with rc=0. `--want-raw` disables `.meas` on ngspice-47 (expected). Use PULSE sources for transient `.meas` — a DC source gives "out of interval".

### 5.7a Rail voltage drop — `ir_drop.py` (CLI only)
- `python3 scripts/netloom/ir_drop.py BOARD.kicad_pcb --net NET --source PAD --volts V --load PAD=AMPS [--load ...] [--deck-only] [--json]`; `PAD` is `REF.NUMBER` (e.g. `J1.1`).
- Builds the copper resistor network of one net (tracks rho·L/(w·t), via barrels over the annulus area with the wall thickness t = copper thickness, pads/vias as nodes), drives the source pad with `--volts`, draws `--load` currents at the load pads and solves the DC operating point with ngspice (`.options klu`, `.op`).
- Report: voltage and drop per load, loads over 2 % of `--volts` flagged, the worst load, the track with the highest current density, and the smallest width (0.05 mm steps, max 10 mm) that brings the worst drop under the limit as a `set-track-width` operation (`args: ids=[track uuid], width`); its new drop comes from a fresh solve. If no width up to 10 mm is enough the report holds a note instead of a suggestion. The operation is only suggested, never applied.
- Copper thickness comes from the board stackup; without one 35 µm is used and marked `FALLBACK` (`copper.source` in `--json`). `--json` prints the whole report (`loads`, `worst_load`, `highest_current_density`, `correction`, `copper`, `notes`). Importable: `ir_drop.solve(pcb, net, source, volts, {pad: amps})`.
- `--deck-only` prints the ngspice deck and needs no ngspice. A full run needs ngspice (`brew install ngspice`); without it the tool exits 4.
- Limits: copper zones are not part of the network (note "zones not included: the drop shown is an upper bound"); a load without a track/via path to the source is rejected.

### 5.8 HDL — `hdl_synth` / `hdl_sim` / `hdl_netlist_svg`
- CLI (from repo root): `python3 scripts/netloom/hdl_synth.py samples/hdl/counter.v --top counter -o /private/tmp/eda-validate/out2/hdl --json` (rc=0, 0.18 s) → `{json_path, cells:22, wires:11, cells_by_type:{…}}` (13,684 B JSON)
- `python3 scripts/netloom/hdl_sim.py samples/hdl/counter.v --testbench samples/hdl/tb.v --json` (rc=0, 0.12 s) → `pass_hint:"IVERILOG_SIM_PASS count=2"`; verilator lint: `… --simulator verilator --json` (rc=0, 0.16 s, 5.052).
- `python3 scripts/netloom/hdl_netlist_svg.py /private/tmp/eda-validate/out2/hdl/counter.json -o /private/tmp/eda-validate/out2/hdl/counter.svg --json` (rc=0, 0.56 s; 34,256 B — matches shortlist expectation).
- MCP args: `hdl_synth(sources[], top, out_dir?)`, `hdl_sim(sources[], simulator, testbench?, top?, timeout_s)`, `hdl_netlist_svg(yosys_json, output_path?)`.
- Exit 0 = toolchain ran; check `pass_hint` for the testbench verdict. rc≠0 → isError + stderr (fix the RTL).

### 5.9 SKiDL — `skidl_build`
- MCP: `skidl_build(script, output_dir?, timeout_s=120)`; CLI: `python3 scripts/netloom/skidl_build.py samples/skidl/skidl_divider.py -o /private/tmp/eda-validate/out2/skidl --json` (rc=0, 0.97 s)
- Returns `{netlist_path, erc:{errors,warnings}, stdout_tail}`. Observed: netlist 2,696 B, erc 2 errors / 5 warnings (fixture deliberately lacks footprints).
- Runs under `~/.venvs/eda/bin/python` with `KICAD10_SYMBOL_DIR` set; the `KICAD8_SYMBOL_DIR` warning in stdout is benign.

### 5.10 Board read-out — `pcb_info`
- MCP: `pcb_info(pcb)`; CLI: `python3 scripts/netloom/pcb_info.py $D/macropad.kicad_pcb --json` (rc=0, 0.53 s)
- Observed: 2 copper layers, bbox `[-0.05,-0.05,76.25,95.3]` mm, 38 footprints (ref/value/x/y/side/layer), 29 nets, 131 tracks, 41 vias, 2 zones.
- Runs under KiCad's bundled python3.9; a **benign wxApp assert on stderr is normal** — ignore it. Missing KiCad python → rc=4 / `tool_missing`.
- Scope: read-only (SWIG pcbnew is deprecated, removal in KiCad 11 — keep this surface minimal).

### 5.11 File summary — `kicad_file_summary`
- CLI: `python3 scripts/netloom/kicad_file_summary.py $D/macropad.kicad_sch --json` (rc=0, 0.15 s) → `{kind:"schematic", version, counts, title:"Macropad 3x3 (ESP32-S3)", bytes}`
- CLI on the board: `… $D/macropad.kicad_pcb --json` (rc=0, 0.20 s) → footprints 38, tracks 172, zones 2, nets 0, graphicItems 8.
- MCP: `kicad_file_summary(path)`. The KiCad-10 pad-net gap found here was fixed 2026-10-10 (eda_mcp commit b5973cc, kiutils shim ported from the CLI helper); re-verified on this exact board: footprints 38 / tracks 172 / zones 2. Works for schematics and simple boards (fixture `empty.kicad_pcb` → zeroed counts, rc=0).

### 5.12 LCSC part import — `lcsc_to_kicad` (MCP) / `part_fetch.py` (CLI)
- MCP: `lcsc_to_kicad(part="C25804", out_dir)` (1.28 s) → `{files:[easyeda2kicad.kicad_sym, easyeda2kicad.pretty/R0603.kicad_mod], part}`
- CLI: `part_fetch.py --lcsc_id C2040 --project DIR` → `local-parts/parts.{kicad_sym,pretty,3dshapes}`, `local-parts/parts-index.json`, and one `parts` entry each in the project `sym-lib-table`/`fp-lib-table` (idempotent; `--register-only` for just the tables). `kicad_bom.py --join <parts-index.json>` adds the LCSC column for JLCPCB.
- SKiDL: `Part('parts', '<symbol>')` works via `skidl_build.py` (project `local-parts/*.kicad_sym` is copied into the run scratch).
- Network required (EasyEDA API); timeout/failure → `tool_error`/`timeout`.

### 5.13 KiBot bundle — `kibot_run` (MCP only)
- MCP: `kibot_run(board, config, output_dir, schematic?)` (1.77 s) → `{outputs:[…gerbers/drill/pdf…], errors, log_tail}`
- Observed: macropad + `tests/fixtures/kibot/fab_standard.kibot.yaml` → gerbers + Excellon + PDF under `output_dir`.
- Requires kibot+wxPython installed into KiCad's bundled py3.9 (`--no-compile`). No CLI counterpart (§7).

### 5.14 Scripts under KiCad python — `kicad_python` (CLI only)
- `python3 scripts/netloom/kicad_python.py --check` → `/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3`
- `python3 scripts/netloom/kicad_python.py run FILE.py [args…]` (or `run - ` reading stdin) executes the script under that interpreter with pcbnew importable. Prints the script's stdout/stderr; exit code = script's.

## 6. Raw fallback (kicad-cli / ngspice / gerbv directly)

When you need a flag no wrapper exposes (e.g. `jobset`, custom `--fields`, zone
refills, IPC later), call the binaries directly. Representative commands from
the baseline run (evidence/timeline.tsv):

```bash
export PATH=/opt/homebrew/bin:$PATH
kicad-cli sch erc --format json --severity-all --exit-code-violations -o out/erc-macropad.json $D/macropad.kicad_sch   # rc=5, 0.96 s
kicad-cli pcb drc --format json --severity-all --refill-zones --save-board --exit-code-violations -o out/drc-macropad.json $D/macropad.kicad_pcb  # rc=5
kicad-cli sch export netlist --format kicadxml -o out/macropad.net.xml $D/macropad.kicad_sch   # rc=0, 0.47 s
kicad-cli sch export bom -o out/macropad-bom.csv $D/macropad.kicad_sch                        # rc=0, 0.45 s
kicad-cli pcb export gerbers -o out/gerbers/ $D/macropad.kicad_pcb                            # rc=0, 0.61 s
kicad-cli pcb export drill -o out/gerbers/ --generate-report --report-path out/drill-report.txt $D/macropad.kicad_pcb  # rc=0, 0.53 s
kicad-cli pcb render --side top --width 1200 --height 900 -o out/macropad-3d-top.png $D/macropad.kicad_pcb  # rc=0, 1.90 s
kicad-cli pcb export svg --mode-multi -l F.Cu,F.SilkS,F.Mask,Edge.Cuts -o out/pcb-svg/ $D/macropad.kicad_pcb  # per-layer SVGs (v10 needs --mode-multi)
kicad-cli pcb export pos --format csv -o out/macropad-pos.csv $D/macropad.kicad_pcb            # rc=0, 0.51 s
kicad-cli pcb export stats -o out/macropad-stats.rpt $D/macropad.kicad_pcb                     # rc=0, 0.52 s
gerbv --export=png --output=out/gerbv-F_Cu.png --dpi=600 --border=1 out/gerbers/macropad-F_Cu.gtl  # independent fab render check, 0.17 s
ngspice -b /private/tmp/eda-validate/sim/en_rc.cir                                             # raw ngspice run
```

kicad-cli exit codes: 0 ok, 5 violations (only with `--exit-code-violations`;
respects `--severity-*` filters), 2 tool/IO error, 1 usage (e.g. `pcb export
svg` without `-l`). Console chatter is localized — parse JSON only.

## 7. Known gaps / not yet wrapped

Deviations found by this validation:
1. ~~**`kicad_file_summary` (MCP) fails on complex KiCad-10 boards**~~ —
   **fixed 2026-10-10** (eda_mcp commit b5973cc): the kiutils pad-net shim is
   ported into the MCP helper; regression fixture `kicad10_pad_net.kicad_pcb`
   + smoke case added. Re-verified on `macropad.kicad_pcb`: 38 footprints /
   172 tracks / 2 zones, matching the CLI. Reported on t_6a040df9.
2. **CLI surface lacks `kibot_run`, `kicad_jobset`** (MCP-only or
   unimplemented; `lcsc_to_kicad` CLI gap covered by `part_fetch.py` 2026-10-17);
   **MCP surface lacks `kicad_python`** (CLI-only extra).
3. `kicad_jobset` (shortlist §3.1, "v1 optional") — not implemented on either
   surface; use raw `kicad-cli jobset run`.
4. BOM column labels differ CLI vs MCP (raw header vs normalized) — cosmetic.
5. `kicad_render` MCP returns a single `output_path`+`bytes` (first file)
   where the CLI returns a `files[]` list; pcb svg writes one file per layer.

Not wrapped at all (shortlist §6, survey §§): gerbviewer MCP (Gerber input —
design exists, t_c6e16dde, not implemented), Gerber-level clearance DRC,
schematic edit API, autorouting (Freerouting), formal/VHDL/FPGA (OSS CAD
Suite), STEP/STL export (kicad-cli supports it; not wrapped), KiCad 11 headless
IPC watch item.

Considered, not selected (shortlist §5, condensed): PySpice (optional layer),
KiKit (panelization; same pcbnew wiring issue), kicad-skip, standalone iBOM
(KiBot can emit), cocotb/Amaranth, GHDL/nextpnr/sby, Xyce, LTspice, Qucs-S,
ahkab (broken), LibrePCB, pcb-rnd/Horizon/gEDA, tracespace/pcb-tools family.
Adopted as-is (not part of this wrap): `easyeda_mcp` bridge (EasyEDA Pro),
`ltspice-mcp` as optional SPICE fallback.

## 8. Evidence map

Mac live dir (re-runnable transcripts): `/private/tmp/eda-validate/`
Durable copies + this guide: NAS kanban workspace
`/volume1/docker/hermes/data/kanban/workspaces/t_6e118a5c/`
(`= /opt/data/kanban/workspaces/t_6e118a5c/` from the gateway container).

| artifact | path (relative to workspace) |
|---|---|
| CLI validation, 26 steps + rc + wall time | `evidence2/timeline2.tsv` |
| per-step CLI logs (JSON stdout/stderr) | `evidence2/*.log` |
| MCP validation summaries (21 calls) | `evidence2/mcp_validation*.json`, raw replies `evidence2/mcp_*.txt`, `mcpx_*.txt` |
| validated eda_mcp revision (sha256) | `evidence2/eda_mcp_hashes.txt` |
| client scripts used (SDK) | `evidence2/refs_scripts/mcp_validate*.py` |
| baseline run 1 (raw kicad-cli, timeline) | `evidence/timeline.tsv`, `evidence/*.log`, `run_baseline.sh` |
| rendered outputs (validated, incl. 3D PNG) | `out2/` (sch svg/pdf, pcb 3D png + per-layer svg, fab bundle, gerbv png, hdl svg) |
| SPICE testbenches | `sim/en_rc.cir`, `sim/led_branch.cir` → see `sim/` |
| shortlist spec + survey referenced above | `evidence2/refs_scripts/netloom-tools-shortlist.md`, `.../eda-tools-survey.md` |
