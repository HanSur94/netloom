# Netloom reference

The full manual: every view, tool, file and setting. Start with the [README](../../README.md) for what Netloom is and how to install it.

A local KiCad workbench in the browser (schematic, PCB, 3D, simulation) with
an agent that edits alongside you, plus the scriptable CLI tools it uses.

> **Renamed from eda-view / eda-agent-tools.** An existing install is carried
> over in place, by rename only (`netloomcore/legacy.py`): `EDA_*` environment
> variables are still read when the `NETLOOM_*` name is unset, `~/.eda-view`
> becomes `~/.netloom` on first start, a project's `.eda-*` files are renamed
> and moved below the project's `.netloom/` folder when it is opened (chat,
> ghosts, inbox, workflow gates and the like end up as entries inside
> `.netloom/`, not as top-level `.netloom-*` files), and the browser's saved preferences move to
> the `netloom.*` keys. `scripts/eda` is a symlink to `scripts/netloom`, so
> paths in external configs keep working. The MCP server is now called
> `netloom` (tools `mcp__netloom__*`); a server you registered under the old
> name keeps that name until you re-add it.

## Command-line tools

Standalone, scriptable CLI utilities that automate EDA workflows for agents,
directly usable from a shell - no GUI/X11 required. Same verbs and result
objects as the eda-mcp MCP server (spec: eda-tools-shortlist.md, sections
3 and 3.0).

Every tool is an argparse CLI with a `--json` flag and exit codes an agent
can branch on.

## Requirements

| tool | install (macOS, verified versions) | used by |
|---|---|---|
| kicad-cli | `brew install --cask kicad` (10.0.6 verified) | kicad_erc, kicad_drc, kicad_netlist, kicad_bom, kicad_fab, kicad_render, netloom |
| KiCad bundled python3 (pcbnew) | ships with the cask; `NETLOOM_KICAD_PYTHON` overrides | pcb_info |
| ngspice | `brew install ngspice` (ngspice-47 verified) | spice_run |
| yosys | `brew install yosys` | hdl_synth |
| iverilog + vvp | `brew install icarus-verilog` | hdl_sim (default) |
| verilator | `brew install verilator` | hdl_sim `--simulator verilator` |
| netlistsvg | `npm i -g netlistsvg` | hdl_netlist_svg |
| skidl + kiutils venv | `python3 -m venv ~/.venvs/eda && ~/.venvs/eda/bin/pip install skidl kiutils` | skidl_build, kicad_file_summary |
| labwired (optional, firmware run) | release binary on `PATH`, or `NETLOOM_LABWIRED`; see [docs/netloom.md §3.1](../netloom.md) | firmware run |
| freerouting (JAR wrapper) | `~/bin/freerouting/freerouting` (v2.5.0 JAR + bundled JRE 25); `NETLOOM_FREEROUTING` overrides | kicad_autoroute |

A missing binary/dependency exits `4` (`tool_missing`) - never a crash.

## One-command install (macOS)

`scripts/install.sh` sets up everything above in one go (Homebrew must already
be installed): `brew bundle` from the root `Brewfile` (KiCad, ngspice, node,
uv), the Python 3.12 venv `~/.venvs/netloom`, Freerouting 2.5.0 (sha256-checked
jar + a JRE under `~/bin/freerouting/`, plus the `~/bin/freerouting/freerouting`
wrapper listed in the Requirements table), the web client build, `~/Netloom`,
and a LaunchAgent (`com.netloom.server`) that serves Netloom on the fixed port
8765 and opens <http://127.0.0.1:8765/>. Finished steps are skipped on a rerun.

```
scripts/install.sh --dry-run   # print the steps and the LaunchAgent plist, change nothing
scripts/install.sh
```

On Linux the script exits with a pointer to `docker/` - see
[Running in a container](#running-in-a-container).

## Running the CI checks locally

The CI runs two jobs, `python` and `web`. Run the same commands locally:

```
# python (Python 3.12), from the repository root
pip install -r requirements-test.txt
pytest -q -n auto

# web, in web/
npm ci
npm run typecheck
npm test
npm run build
```

The CI runner has no kicad-cli, ngspice, KiCad libraries, KiCad python (pcbnew) or
DeepAgents/langchain. Tests that need one of them are skipped with a reason naming what
is missing (`pytest -q -rs` lists them); with the tools installed the same tests run.

## Conventions (shortlist section 3.0)

Exit codes:

    0  ok
    1  tool error (subprocess failed / output unparseable)
    2  usage or validation error (bad args, missing file, outside NETLOOM_ROOTS)
    3  timeout
    4  missing dependency (binary or interpreter not found)
    5  design-rule violations present (ERC/DRC family)

`--json` prints ONE JSON object on stdout. On errors, stderr carries
`{"error": {"code", "message", "stderr_tail"}}` (JSON when `--json` is on,
plain text otherwise) with codes `file_not_found | tool_missing | timeout |
parse_error | tool_error`.

Inputs are `realpath()`-resolved and must live under a root in `$NETLOOM_ROOTS`
(colon-separated; default `~/Projects:~/Documents:$TMPDIR`), else exit 2.

Scratch: tool-generated files go to `$NETLOOM_SCRATCH/<tool>-<uuid>/` (default
`$TMPDIR/netloom-tools`) and are DELETED after the call unless `NETLOOM_KEEP=1`.
Explicit `-o` destinations are yours and are kept. Rule of thumb: pass `-o`
for anything you want to keep, or set `NETLOOM_KEEP=1`.

Env overrides: `NETLOOM_KICAD_CLI`, `NETLOOM_KICAD_PYTHON`, `NETLOOM_PYTHON`,
`NETLOOM_NGSPICE`, `NETLOOM_YOSYS`, `NETLOOM_IVERILOG`, `NETLOOM_VERILATOR`,
`NETLOOM_NETLISTSVG`, `NETLOOM_KICAD10_SYMBOL_DIR` (skidl; uses `KICAD10_SYMBOL_DIR`),
`NETLOOM_SCRATCH`, `NETLOOM_KEEP`, `NETLOOM_ROOTS`, `NETLOOM_FREEROUTING`, `NETLOOM_CLAUDE_CLI`, `NETLOOM_CODEX_CLI`, `NETLOOM_VIEW_HOSTS`
(netloom: extra host names it answers to, comma-separated).

Run everything as `python3 scripts/netloom/<tool>.py ...` (executables with
shebangs; symlink into PATH if you like).

## Tools

### kicad_erc - ERC, violations as JSON
    python3 scripts/netloom/kicad_erc.py design.kicad_sch --json
    {"violations": [{"type","severity","description","sheet_path","position","items"}],
     "counts": {"error": N, "warning": N}, "report_path": "..."}
Clean schematic -> exit 0. Violations -> exit 5 and they are listed.
`--severity all|error|warning` selects `--severity-all/-error/-warning`
(default all).

### kicad_drc - DRC, violations as JSON
    python3 scripts/netloom/kicad_drc.py board.kicad_pcb --json
    same shape as kicad_erc; "group" is violation|unconnected_items|schematic_parity
Options: `--schematic-parity`, `--refill-zones`, `--all-track-errors`.
Clean -> 0, violations -> 5.

### kicad_netlist - netlist export
    python3 scripts/netloom/kicad_netlist.py design.kicad_sch --format spice -o out.cir --json
    {"netlist_path": "...", "format": "spice", "bytes": N}
Formats: kicadsexpr (default), kicadxml, spice, spicemodel, cadstar,
orcadpcb2, pads, allegro. Output: `-o` or scratch. Default output goes to
scratch (deleted unless NETLOOM_KEEP=1) - pass `-o`.

### kicad_bom - BOM CSV
    python3 scripts/netloom/kicad_bom.py design.kicad_sch -o bom.csv --json
    {"csv_path": "...", "rows": N, "columns": ["Reference", "Value", ...]}
`--fields`, `--group-by`, `--exclude-dnp` pass through to kicad-cli.

### kicad_fab - Gerbers + drill + pos + stats
    python3 scripts/netloom/kicad_fab.py board.kicad_pcb -o fab/ --json
    {"files": [...], "gerber_job_file": "....gbrjob", "drill_file": "....drl"}
Layout: `fab/gerbers/` (*.gbrjob inside), `fab/drill/` (*.drl),
`fab/pos.csv` (mm), `fab/stats.json`. `--steps gerbers,drill,pos,stats`
to subset. Always pass `-o` (default is scratch).

### kicad_render - schematic/PCB to SVG/PDF/PNG
    python3 scripts/netloom/kicad_render.py design.kicad_sch -o out/ --json
    python3 scripts/netloom/kicad_render.py board.kicad_pcb -o out/ --layers F.Cu,Edge.Cuts --json
    python3 scripts/netloom/kicad_render.py board.kicad_pcb -o out/ --format png --json   # 3D
    {"output_dir": "...", "format": "svg", "files": [{"path": "...", "bytes": N}]}
`--format svg|pdf|png`. pcb svg uses `--mode-multi` (one SVG per layer);
`--layers` is mandatory for pcb exports (default F.Cu,Edge.Cuts). png for
pcb = 3D render; png for sch = svg + rasterize (rsvg-convert/qlmanage/magick).

### netloom - live design view (localhost, one project)
    python3 scripts/netloom/netloom.py PROJECT_DIR [PORT]      # PORT default 8765
Watches PROJECT_DIR and re-renders the newest `*.kicad_pcb` / `*.kicad_sch`
through kicad_render (png) whenever they change, serving a self-refreshing
status page on `http://localhost:PORT` (bound to 127.0.0.1 only, port
auto-increments past busy ones). State lives in `~/.netloom/PORT/` (`pcb.png`,
`sch.png`, `status.json`, `index.html`, `viewer.log`); the chosen port is also
written to `~/.netloom/last-port`.

The page polls `status.json` every 2 s (and reloads both images with a
cache-busting param, keeping the old frame until the new one decodes):

    {"project": "rc_led", "port": 8766, "empty": false,
     "stage": {"n": 3, "name": "Routing", "file_mtime": "14:32:07", "age": "2 min ago",
               "notes": "...", "ladder": [{"n": 0, "name": "Setup", "state": "done"}, ...]},
     "running": [{"pid": 48211, "label": "Autorouting", "tool": "freerouting", "elapsed": 134}],
     "events":  [{"ts": "16:58:12", "kind": "Board saved", "file": "rc_led.kicad_pcb", "agent": false}],
     "images":  {"pcb_mtime": "16:58:13", "sch_mtime": null}}

* `stage` comes from `PROJECT_DIR/DESIGN-STATE.md`, line `STAGE: N NAME`
  (0 Setup, 1 Spec, 2 Placement, 3 Routing, 4 Validation, 5 Fab); `notes` is
  the tail of the text below that line. Missing file or no `STAGE:` line ->
  `stage: null` (page shows the "no state file" state).
* `running` is a `ps` scan for freerouting, kicad-cli, pcbnew and python3
  running `scripts/netloom/*.py`: `kicad_drc.py` -> "Design rule check",
  `kicad_autoroute.py` -> "Autorouting pipeline", `kicad_render.py` ->
  "Rendering", `kicad_fab.py` -> "Fabrication export", `kicad_erc.py` ->
  "Electrical rule check", `pcb_autoplace.py` -> "Auto-place", any
  other script keeps its file name.
* `events` is the rolling last 50 project-file changes, classified by type
  (.dsn, .ses, .kicad_pcb, .kicad_sch, gerbers/drill, DESIGN-STATE.md, other
  .json), merged with agent-reported lines from the optional
  `PROJECT_DIR/.netloom/activity.jsonl` (`{"ts", "tool", "detail"}` -> the line is
  shown with an `AGENT` tag).

This one is a long-running server, not a `--json` CLI: exit 2 = usage (bad
args, missing PROJECT_DIR), exit 4 = `kicad_render.py` missing, 0 = clean stop
on Ctrl-C/SIGTERM. Render failures never stop the viewer, they are appended to
`~/.netloom/PORT/viewer.log`. Renders go through kicad_render, so PROJECT_DIR
must live under `$NETLOOM_ROOTS` or they fail with exit 2 (visible in that log).

#### The editor - `/` and `/api/v1`
The rebuild described in `docs/design/netloom-v6-architecture.md`: a schematic
editor, a PCB editor with a 3D view, a SPICE workspace and a parts search,
all on the `netloomcore` document model, plus live agent presence.

    npm --prefix web install && npm --prefix web run build   # once, writes web/dist
    python3 scripts/netloom/netloom.py PROJECT_DIR 8797          # then open http://localhost:8797/

The editor is the page at `/`. Links that still carry the old `/v6/` prefix keep working.

* **Schematic** (key 1): real symbols, pins and nets; click / shift-click /
  box select, drag (attached wires re-route at 90°, junctions kept), R rotate,
  X / Y mirror, clipboard / duplicate / delete, W wire, L local label,
  G / H global / hierarchical labels, Q no-connect, P ground (other rails
  in the Power menu), B bus, E bus entry, A add part, ⌘Z / ⇧⌘Z undo / redo,
  ERC through kicad-cli. Multi-unit placement continues through the remaining
  units with one reference (U picks a unit); Annotate numbers unplaced refs
  (Shift-click re-annotates all). Text / Draw / Image tools create notes,
  shapes and embedded PNGs; the inspector edits text, fields, paper and the
  title block. Right-drag pans.
* **PCB** (2): layers panel, ratsnest, the same selection model (box,
  shift-click, ⌘A, drag together), R rotate (a selection around its
  centre), F flip, L lock, U select the net's copper, ⌘C ⌘V ⌘D, ⌫ delete
  (footprints too), X interactive router (45° postures, live 0.2 mm
  clearance preview, V drops a via and changes side), V via, DRC; the
  inspector edits reference, value, X / Y / angle and the lock.
* **Return path** (PCB toolbar button *Return path*, also Menu > Design >
  *Return-path check*; it sits before *Run DRC*): checks fast nets that run
  over a gap in their reference plane. The findings appear in the Checks
  panel under the kind *Return path*. When the board has nothing to analyse,
  the panel says so (*nothing checked*) instead of reporting a clean result.
  Endpoint: `POST /api/v1/pcb/return-path` (`scripts/netloom/return_path.py`).
* **3D** (3): the board exported by `kicad-cli pcb export glb` (with
  component models, copper, mask, silk), cached per revision. Model paths
  are resolved before the export (older `${KICADn_3DMODEL_DIR}`, `.wrl`
  names for KiCad 10's STEP-only library, `${KIPRJMOD}`, the plugin
  manager's 3rdparty folder); parts whose model file really is missing get
  an amber stand-in box and are listed with the reason. Imported LCSC parts
  name their model through `${KIPRJMOD}`.
* **Docked layout**: nothing floats over the drawing. The tools sit in a
  row above the canvas, check results (ERC / DRC) in a full-width panel
  below it, and one column on the right is shared by three tabs in the top
  bar - **Properties**, **Parts** and **Agent**. On the board the layer
  list sits in that column under the properties. Zoom and Fit are in the
  status bar. Below 900 px the column lies over the canvas and starts
  folded.
* **@-mentions** (Agent tab): typing `@` in the composer lists the parts and
  nets of the open schematic or board; a pick becomes a token. The in-app
  agent receives the mentioned names and the ids of their items after the
  selection; a name that is gone from the document stays plain text.
* **Menu** (top bar): every command in one list, grouped, with its
  shortcut; it presses the same controls the toolbars and keys do.
* **Design** (left pane, next to Project): the parts and nets of the open
  schematic or board; a click selects the part or highlights the net.
* **History** (left pane): the git snapshots the viewer takes a few seconds
  after every change, newest first, plus the Git panel (see *Git panel*).
* **Bill of materials** (Menu > Design): the open schematic's parts grouped
  by value and footprint, DNP lines last. Each line shows its LCSC code (the
  symbol's `LCSC Part` / `LCSC` / `JLCPCB Part` field), a unit price and a
  line total in USD: the catalog price comes from LCSC's price ladder at the
  quantity that *Boards* (default 10) needs, cached per project for 7 days in
  `.netloom/prices.json` (`↻` fetches one line again); a *manual* price typed
  into a line wins and is stored there too. The header shows the board total
  and says when lines without a price make it incomplete. *Alternatives* asks
  the in-app agent - read-only, in a thread of its own - for other parts and
  shows the answer under the line; *Apply an alternative* sets value and
  footprint on every symbol of the line as one undo step. Export: *Combined*
  (with prices) or *LCSC / JLCPCB* (`Comment, Designator, Footprint, LCSC
  Part #`), copied or saved as CSV.
* **Library** (view 5): three tools for the project library `local-parts/`
  (KiCad library `parts`).
  *Part generator*: a part name plus a datasheet link, a PDF or a pinout
  image. The configured model reads the pin table and the package
  (`part_extract.py`; the same provider and key as the agent, pages picked
  from the PDF text, an image sent as it is); the steps show as a log. The
  pin table and the package fields are editable, the symbol and footprint
  preview follows every edit, and findings are listed: errors (schema,
  duplicate pin numbers) block *Save*, warnings (pin count against pad
  count, a supply pin not typed as power) do not. Common JEDEC names
  (SOIC, SOP, TSSOP, DIP, QFN) bring standard land-pattern values
  (`part_packages.py`); other packages use the datasheet's dimensions.
  The data format is `scripts/netloom/part_schema.json`. Command line:
  `part_gen.py --project DIR --mpn NAME --datasheet URL|FILE`.
  *Symbol editor*: pins (electrical type, graphic style, direction),
  rectangles and polylines per unit, unit tabs, a pin table and the checks
  (duplicate numbers, pins off the 1.27 mm grid, pins on one point, a power
  symbol without a power pin). Arcs, circles and texts of an opened symbol
  are kept as they are. *Footprint editor*: pads (type, shape, drill,
  fabrication property, zone connection, layers), a package generator
  (chip 0201–2512, SOIC narrow/wide, BGA), pad arrays (grid with JEDEC row
  letters without I O Q S X Z, or circular) and the checks (no courtyard,
  overlapping pads, silkscreen on pads). Both editors open a part of any
  library and always save into the project library; the previous file is
  kept as `.bak`. Checks never block saving. API: `/api/v1/parts/gen/*`,
  `/api/v1/libedit/*`.
* **Schematic helpers** (schematic toolbar): *Connect* proposes pin pairs of
  the selected parts whose names match (VCC, GND, SDA, SCL, TX↔RX) as a wire,
  a net label or a power symbol; *Cleanup* lists dangling wires, labels used
  once, stray no-connects and unconnected power symbols by category and can
  join collinear wire pieces. Both show a tick list next to a ghost on the
  canvas and write the ticked rows as one undo step
  (`sch_autoconnect.py`, `view_cleanup.py`; the agent's `cleanup-dangling`
  uses the same finder). *Section* puts a named box around the selected
  parts, with the title at one of six places; the box is a KiCad rectangle
  plus a text, so KiCad shows it, and moving the box moves its parts. The
  agent groups by function with `model.sch.add-section`. Alt-drag is a
  lasso in both editors. *Quick-place keys* start placing a common part at
  the cursor: R, Shift+C (plain C opens the agent chat), Shift+L, D,
  Shift+D for an LED, N for GND, V for +3V3; Settings edits the table.
* **Comments** (schematic toolbar): threads anchored to the selected items,
  shown as numbered pins and in a panel, with reply, resolve and reopen.
  They are stored in the `.kicad_sch` file as hidden text off the sheet, so
  KiCad keeps them. The agent reads them with `design.comments` and answers
  with `design.comment-reply` when asked.
* **Measure and origins** (PCB toolbar): *Measure* (M) drags a ruler that
  snaps to pads, vias, track ends and the board outline and shows distance,
  dx and dy. *Origin* sets the grid origin (view only) and the drill / place
  origin, which is saved in the board setup and used by the Gerber and drill
  exports.
* **3D model alignment** (3D view > *Model…*, or *Align 3D model…* in the PCB
  inspector): offset, rotation and scale of a footprint's 3D model, shown on
  the exported board while you type and saved into the footprint.
  *Auto-align* puts the model's bottom on the board and centres it on the
  pads.
* **Import part files** (Parts drawer > *Import file…*): a `.zip` part
  package (SnapEDA, Ultra Librarian), `.kicad_sym`, `.kicad_mod`, legacy
  `.lib` / `.mod` (converted with kicad-cli) or a 3D model. The server
  unpacks the upload into a scratch folder with size and count limits and
  refuses entries that would leave it; a review dialog lists what was found
  with previews, and only the ticked items go to `local-parts/`
  (`part_archive.py`).
* **Version history** (left pane > *History*): every save of a schematic or
  board is a version, marked *You* or *AI*, the last 50 are kept in
  `.netloom/history/`. *Preview* shows a version read-only with what a
  restore would change marked; *Restore* makes it the file again as a new
  version (undo does not reach past a restore). API: `/api/v1/history*`.
* **Git panel** (same pane): the current branch with a picker to switch
  branches, a name field to create a branch (and switch to it), and a picker
  with *Merge* for another local branch. Changed files are listed in a
  *Staged* and an *Unstaged* group with their state (modified, added,
  deleted, untracked, conflicted); *Stage* / *Unstage* on a row moves that
  file to the other group. *Commit* needs a message and something staged;
  if not, or if git refuses, the reason shows under the button and the
  panel stays usable. The newest commit is the first row of the log, and
  *Diff* on a commit draws what it changed in a schematic or board. Merge
  conflicts in KiCad files are listed as conflicted with a note that they
  must be resolved by hand (nothing is resolved automatically); *abort the
  merge* stays available. Without a repository the panel offers *Initialise
  repository*. *Automatic snapshots* is the old behaviour (the viewer
  commits every change a few seconds later, and the panel says so); switch
  it off to stage and commit yourself. The panel re-reads git when the tab
  is shown, after each action and when the document changes. Netloom's own
  working files (`.netloom/`) stay out of commits (`view_git.py`,
  `/api/v1/git/*`).
* **Autosave and recovery**: schematic and board edits are written with
  every command, so they are never unsaved. Text and drawings still being
  edited before Save (a simulation deck, a symbol or footprint in the
  Library view) are stored as drafts in `.netloom/autosave/` a few seconds
  after each change. After a crash or restart the app offers the drafts that
  are newer than their file: *Restore* or *Discard* (`view_autosave.py`).
* **Import from EAGLE, Altium or EasyEDA** (Menu > App): pick the board and
  schematic files or name a path; KiCad converts them into a new
  `<name>-kicad/` folder next to the source and the dialog shows KiCad's
  report before the copy is opened as a project. What converts depends on
  the installed KiCad: 10.0 imports boards through kicad-cli, schematics
  only where kicad-cli has a schematic importer (`foreign_import.py`,
  `docs/foreign-import.md`).
* **Share a session** (top bar > *Share*): guests on your local network join
  with a PIN, a link or a QR code and get a role: view, comment or edit.
  Sharing opens a second listener on one LAN address; the viewer itself
  stays on 127.0.0.1. Guests reach an allowlist only (the design, the event
  stream, presence, by role the edit commands), never settings, the agent
  chat, other projects, git or imports; roles are checked on the server for
  every request, wrong PINs lock an address out, and the share ends after
  its time limit or when you stop it. There is no TLS, so share only on a
  network you trust. Everyone in the session can follow someone else's view
  (`share.py`, `tests/test_share.py`).
* **Board run** (Agent panel, mode *Board run*): one prompt builds a board in
  seven stages — plan, parts, schematic, ERC, board, DRC, outputs
  (`board_run.py`). Each stage is its own agent turn with only that stage's
  tools and a deterministic exit test (plan filled; every part chosen with
  an LCSC number that is in stock; every schematic part with a footprint;
  ERC without errors; outline, all parts and an empty ratsnest; DRC without
  errors; fab package and BOM written). A failed test is retried once with
  the reason, then you decide. After every stage the run waits at a gate:
  *approve*, *revise* (with a comment) or *abort*. Stage turns apply their
  edits directly; undo still reverts them. The state is
  `.netloom/workflow/run.json`, so an open gate survives a viewer restart
  and a stage that was cut off can be resumed. With Claude Code or Codex the
  stage's tool set goes to the MCP server as `--tools`.
* **Fabrication output** (Menu > Design): *Generate* runs one job on the
  server - Gerbers, drill and positions of the board, the BOM of the root
  schematic, both in JLCPCB's upload format, then the readiness audit - and
  shows its three steps while it runs. Done, it lists every file with a
  download link, one ZIP of all of them, and one row per part with a problem:
  missing LCSC part number, a rotation offset that was applied (from / to) or
  must be checked by hand, DNP. The files live under `~/.netloom/fab/<job>/`,
  not in the project. JLCPCB is the only fab house so far. In the finished
  dialog, *Show over board* draws the job's Gerber layers over the board in
  the PCB view, in a *Gerber overlay* panel at the top right of the canvas.
  Each layer has a checkbox to switch it on or off, and *Hide* removes the
  panel and the overlay. If the layers cannot be loaded, the dialog shows
  the reason next to the button; a job without Gerber files shows the panel
  with a hint and no layers.
* **Send fab package to fab house quote** (Menu > Design): a hand-off, not an
  upload. With the fab choice *other* (Settings, the default) Netloom talks
  to no fab house's API and sends nothing over the network. The entry reveals the project's `fab/<board>-fab.zip` (written by
  `run.export-fab`) in Finder (macOS only) and opens the *Fab house quote
  page* from Settings in your browser, so you drag the ZIP into the quote
  form yourself. Without a ZIP or a URL it says what is missing. Which fab
  house you use is up to you: JLCPCB (the format of the package; its
  instant-quote page), PCBWay, NextPCB, Aisler, OSH Park, Eurocircuits and
  others all take Gerber ZIPs on a web form, but none has an upload
  integration here. Why a hand-off: no documented public upload API, and no
  deep link that carries a file, was identified for these houses (a URL
  cannot carry a ZIP; their quote and order flows run in a signed-in web
  session), so the viewer reveals the ZIP and opens the page and the user
  drags the file in. This was a desk review of what the houses publish, not
  a test against their services; if one of them documents an upload API, it
  can replace the drag step. The package is the newest one made by Menu >
  Design > Fabrication output (kept in `~/.netloom/fab/<job>/` until the
  viewer restarts), else `fab/<board>-fab.zip` from `run.export-fab`. Only JLCPCB's file layout (BOM/positions) is
  produced. Endpoints: `GET /api/v1/fab/package`,
  `POST /api/v1/fab/send-to-quote`.
  With the fab choice *OSH Park* (`fab_choice` in Settings) the package
  response also carries a price estimate worked out locally from OSH Park's
  published prices ($5 per square inch per set of 3 boards for 2 copper
  layers, $10 for 4; the area is the bounding box of the outline; no price for
  other layer counts), and `POST /api/v1/fab/send-to-oshpark` uploads the fab
  ZIP, and only that, to OSH Park's import call (`<base>/import.json`,
  unauthenticated, 60 s timeout) and returns the project link it answers
  with. The base is fixed in code (`https://oshpark.com`); only the
  environment variable `NETLOOM_OSHPARK_BASE`, read once at server start,
  changes it, never a request. The import returns no fab audit, so Netloom's
  own DRC is the check.
* **Board tools** (PCB toolbar and Menu > Design): *Outline* draws a preset
  (rectangle, rounded rectangle, circle, polygon) or imports a DXF layer -
  the dialog lists the file's layers and previews the loops, the size and
  the mounting-hole candidates before anything is written; small circles can
  become non-plated holes. An ASCII DXF is read without extra packages
  (`requirements-dxf.txt` adds `ezdxf` for the rest). *Autoplace* moves the
  parts outside the outline in; its options (▾) pick the side, the effort
  (packing attempts), decoupling capacitors at their IC's power pin,
  connectors on the nearest edge and *only the selected parts*, and offer to
  grow a rectangular board when parts do not fit. *Setup* edits the
  design-rule minimums (with conservative JLCPCB / PCBWay presets - the fab's
  own page decides), the net classes with their nets, the copper layer count
  (2, 4, 6 or 8), stackup, mask and paste. Rules and net classes are written to the
  `.kicad_pro` (its previous text is kept as `.kicad_pro.bak`), layers and
  stackup to the board as one undo step. *Autoroute* opens the autorouter
  panel: five presets (1-layer, fast or balanced 2-layer, multilayer with
  planes, aggressive reroute), a layer choice, the router's output live, and
  *Stop* with *Keep* or *Discard*. A run routes a copy; its copper waits as
  a ghost to *Apply* (one undo step) or *Dismiss*. The router uses the
  project's net classes.
* **Log** (status bar): every notice, error and agent edit of the session
  in order, docked above the status bar; the button turns red when an
  error arrived while it was closed.
* **Agent progress**: a strip above the transcript says where the request
  stands - Asked, Agent works, Your turn (a question or edits to review),
  Done.
* **Properties** (all editors): a summary of the sheet / board / circuit
  when nothing is selected; clicking the tab again folds the column away
  (remembered per editor). Texts left far from their part by older edits
  are flagged there with a one-click "Re-place them".
* **Simulation** (4): draw a circuit like in the schematic editor - a
  palette of KiCad `Simulation_SPICE` parts and R/C/L, wires, labels,
  ground (G) - in a `sim/<name>.kicad_sch` (New, or the RC low-pass
  example). The Probe tool (P) puts a wire's voltage or a part's current on
  the plot; probed nets take the trace colour and call-outs show the value
  under the plot cursor; a plain click on a wire adds its net's trace too.
  The Results tab shows the run's rail / source summary, and `.` repeats the
  last analysis of the session with the settings it ran with. The inspector edits values and source parameters
  (amplitude, frequency, pulse timing ...). Transient / AC (Bode, phase) /
  DC sweep / OP (values land on the wires) / the file's own directives;
  "live" re-runs after every edit, also an agent's. Plain `.cir` decks
  still open in a text editor. Every part needs a model before ngspice
  starts: a part listed in `spice_models/models.json` (1N4148, 1N5819, LEDs,
  2N3904/06, BSS138, AO3400, LM358, a generic op-amp, AMS1117-3.3, PC817 - all
  behavioural models written for Netloom) gets its built-in model wired in;
  for any other part without a model *Run* first asks per part: an ideal
  stand-in of its kind (diode, transistor, MOSFET, op-amp, fixed regulator,
  optocoupler; kept for the session) or exclude it from the simulation (the
  part's flag, one undo). The Results tab says which parts ran with a
  built-in model, a stand-in, or were left out.
* **Parts** (Parts tab, A): JLCPCB / LCSC catalogue (imports symbol, footprint
  and 3D through EasyEDA / `part_fetch.py`), DigiKey (set
  `DIGIKEY_CLIENT_ID` / `DIGIKEY_CLIENT_SECRET`), and the KiCad libraries.
  The selected result is previewed beside the list: product photos, the
  schematic symbol and footprint (EasyEDA drawings, proxied as real SVG
  images; KiCad parts drawn from the library), attributes, LCSC + JLCPCB
  price breaks and stock, Basic / Extended, datasheet and shop links.
  "Add" puts the part on the cursor for placement.
* **Find** (/): searches every schematic and board of the project as you
  type — references, values, library ids, footprints, any field (MPN,
  LCSC, …), nets, labels, sheets, text — ↑ ↓ ⏎ jumps to the hit in its
  file and workspace.
* **Schematic → board**: F8 (or Update PCB in either toolbar) opens Update
  PCB from Schematic — footprint assignments (each opens the footprint
  browser, narrowed by the symbol's filters and pin count, with a drawing),
  then every change the update would make: footprints added from the
  library, replaced, updated (values, fields, nets) or removed. One undo
  step. The board DRC includes the schematic-parity check. Selecting parts
  or a net in one editor selects them in the other (Show in PCB / Show in
  schematic switch over).
* **Welcome workbench** (first visit, or the netloom brand): every project
  under `NETLOOM_ROOTS` as cards, plus an agent composer with editable examples.
  Opening a card switches projects; Continue closes the welcome. The first-visit
  choice is remembered, and the brand reopens it any time.
* **Project pane** (☰, left): the project's schematics, boards and
  simulations, and the other KiCad projects under `NETLOOM_ROOTS` — click one
  to switch the viewer (all open tabs follow).
* **Agent chat** (Agent tab, C): the project transcript (`.netloom/chat.jsonl`,
  threads in `.netloom/chats/`). *Hermes* mode writes `.netloom/inbox/<id>.json` and
  dispatches it to the Hermes kanban (as the v5 page did; Hermes answers in
  the transcript, "✓ with Hermes" once picked up). *In-app* mode runs the
  built-in tool loop (needs `OPENROUTER_API_KEY` or `OPENAI_API_KEY`); its
  edits come back as Apply / Dismiss cards. The send body's `apply_mode`
  (`review` | `small` | `all`; anything else is a 400) sets what the agent may
  write: `review` stages every edit, `small` applies small edits and stages
  the rest (the old `auto_apply: true`), `all` applies every valid edit
  directly, one undo step each and attributed to the agent; edits to locked
  PCB footprints are still staged. Without `apply_mode`, `auto_apply` true
  means `small`, false or missing `review`. Workflow gate questions
  (`.netloom/workflow/gate.json`) are answered in the panel. Messages carry the
  open file and selection as context. `NETLOOM_NO_DISPATCH=1` keeps a viewer
  from dispatching (test servers).
  **Model provider** (⚙ Settings → Provider): *Claude (your subscription)*,
  DeepSeek, OpenRouter, OpenAI, or any other OpenAI-compatible endpoint. A
  preset fills in the base URL and suggests models; a saved key is dropped
  when the base URL moves to another host, so one provider's key is never
  sent to another.
  **Model and effort per thread:** every chat thread may carry its own model
  and effort (chosen in the chat panel). A turn reads them once, when it
  starts, and keeps them to its end, so threads running at the same time each
  use their own and later changes do not move a running turn. A thread without
  its own value uses the global one from the settings. Effort is only sent
  where it is understood: to Claude Code as `--effort` when the installed CLI
  offers that flag, and to the OpenAI and OpenRouter providers as
  `reasoning_effort`; for any other provider it is left out. Every agent row
  of the transcript records the model that wrote it (`model`; older rows
  without it display as before). When a Claude turn falls back to the native
  loop, that loop uses the model of the Model provider settings, never the
  Claude model.
  The **Claude** provider needs no API key and stores none: each turn runs
  through Claude Code (`scripts/netloom/agent_claude.py`, `claude -p`) with the
  login of whoever started the viewer, so it uses that Claude subscription.
  The dialog shows whether Claude Code is signed in and on which plan
  (`claude auth status`; the account's e-mail is not read out), and *Test*
  checks this without spending tokens. The project's MCP server is the only
  tool set (`--tools ""`, `--strict-mcp-config`, `--allowedTools
  mcp__netloom`). Tool calls show up in the transcript and the activity
  strip; edits are staged as ghosts (in `all` mode only those to locked parts)
  and the server runs with `--no-apply`, so Apply / Dismiss stay your click.
  The chosen mode goes to it as `--apply-mode`. `NETLOOM_CLAUDE_CLI` names the executable
  when `claude` is not on `PATH`; the optional *Claude model* (`fable`,
  `opus`, `sonnet`, `haiku` or a full model id) is passed as `--model`. One
  turn counts against your Claude usage like any other Claude Code session.
  **Usage limit.** A Claude Code turn that nears the limit is wrapped up, not
  cut off. The CLI reports limits only inside a running turn, as stream-json
  `rate_limit_event`s: `rate_limit_info` with `status` (`allowed`,
  `allowed_warning`, `rejected`), `utilization` and `surpassedThreshold` (the
  share of the window used; up to 1 a fraction, above 1 a percentage) and
  `resetsAt`. Without such an event the turn's tokens are summed from the
  `usage` of the `assistant` events (`input_tokens`, `output_tokens`,
  `cache_creation_input_tokens`, once per message id). `claude auth status`
  only says whether you are signed in and on which plan: no usage, no
  remaining quota, no reset time. At the agent setting `limit_threshold`
  (percent, default 90) or, when the CLI sent no utilization, `token_budget`
  (tokens per run, default 2,000,000, 0 = off), the turn lets the tool call in
  progress finish plus at most one more, asks the model for handoff notes in
  one short follow-up turn, stores them in `.netloom/notes.md` through
  `plan.update` and ends as "paused at limit" (a transcript row with
  `paused: "limit"`), not as an error. Other harnesses never pause.
  The **Codex** provider works the same way with the OpenAI Codex CLI
  (`scripts/netloom/agent_codex.py`, `codex exec --json`): your own Codex
  login, no key stored. The project's MCP server is passed for this run only
  as `-c mcp_servers.netloom.*` overrides and is the only tool set: Codex's
  shell, file and web tools are off, the sandbox is read-only, and a turn
  that still uses a foreign tool is stopped. `~/.codex` is not written
  (`--ephemeral`, `--ignore-user-config`). Every edit is staged — the chat's
  apply modes do not apply to Codex. `NETLOOM_CODEX_CLI` names the
  executable when `codex` is not on `PATH`.
  The key providers run the native loop or DeepAgents (`.venv-deepagents`),
  chosen under *Harness*. With a local server (Ollama, LM Studio) the native
  loop sends one one-tool probe request per base URL and model and warns in
  the transcript when the model answers in plain text instead of calling the
  tool; local turns stop after 5 tool-call round trips (hosted: 8), and a
  known context of at most 8192 tokens (`context_length` in the agent
  settings) gets a shorter system prompt.
* **Asking you (`agent.ask`)**: for a decision that changes parts, board size
  or cost (regulator, connector, 2, 4, 6 or 8 layers) the agent asks with options
  and a recommended one; the question shows as a gate card with one button
  per option. Setting `questions` (`ask` default, `auto`; via
  `POST /api/v1/settings`): in `auto` the agent takes its recommendation at
  once and logs it in `.netloom/activity.jsonl`.
  In `ask` mode the turn ends (`waiting`) with the question in the transcript;
  your answer (`POST /api/v1/chat/answer`) is added as a user line and starts a
  new turn with the chosen option. A new message instead withdraws the question.
* **Design plan**: what the design has settled lives in the project
  (`.netloom/plan.json`: blocks, parts with the chosen one and the ruled-out
  ones with the reason, decisions, next steps; `.netloom/notes.md`). The agent
  reads and writes it with `plan.read` / `plan.update`, every turn starts with
  a summary of it in the system prompt (so a new thread or another model does
  not search for a part again), and the chat panel pins it as a card you can
  collapse and edit. See `docs/designs/agent-plan.md`.
* **Stock-aware part choice**: the catalogue searches (`design.search-parts`,
  `GET /api/v1/parts/search`, `GET /parts`, `part_search.py`) take `min_stock`,
  `package`, `manufacturer` and `basic_only`; the agent is told to prefer a
  basic part that is in stock and to record 1-2 alternatives in the plan. The
  parts drawer has the same filters as chips and shows the price ladder when
  you hover a price.
* **Attachments**: the composer takes png, jpg and pdf files (paperclip or
  drop, up to 10 MB each); they are stored per thread in
  `.netloom/attachments/<thread>/`. The agent reads a PDF page by page with
  `doc.search {file, query}` and `doc.read {file, pages}` (text is extracted
  once per file with pypdf or `pdftotext`, no OCR) and looks at an image with
  `doc.view-image`; the native loop also sends attached images to the model as
  image parts and falls back to text when the model refuses them.
* **Datasheets**: `parts.datasheet {mpn|lcsc}` downloads a part's datasheet
  once into `.netloom/datasheets/` (http(s) to a public host only, 50 MB cap,
  must be a PDF) and the same `doc.search` / `doc.read` work on it. The agent
  cites page and table as `[page 7, Table 3](datasheet:NE555DR#page=7)`; that
  link, the Datasheet button of the parts drawer, or the agent's
  `parts.show-datasheet` open the in-app datasheet view (search over the page
  text, outline, zoom, the part's facts beside it). The pages are drawn with
  pdf.js (`pdfjs-dist`, pinned in `web/package.json`), bundled with its worker,
  fonts and decoders into the client and loaded only when a datasheet is opened.
* **Schematic review**: *Review* next to *ERC* lists findings per part: rule
  checks (`sch_review.py`: decoupling, pull-ups, floating inputs, LED without
  resistor, regulator caps, single-pin nets) and, with a model key, one
  read-only question per IC to the model, whose answer is accepted only as
  valid JSON. Each finding has Fix (sends its fix prompt to the agent),
  Discuss (new thread) and Dismiss (kept in `.netloom/review.json`). The
  review changes no design file.
* **Parallel threads**: up to three agent turns per project run at the same
  time, further ones wait in order (the thread picker shows working / queued).
  A proposed edit remembers the file state it was built on: when the file has
  changed since, Apply checks it again and an edit that no longer fits becomes
  *stale* with a Re-run button instead of being written.
* **Rewind**: *Rewind* on one of your messages undoes every edit the agent
  made since then, across schematic and board (byte for byte where no other
  edit lies on top), and puts the message back into the composer; sending it
  again makes a new version, and `‹ 2 / 3 ›` switches between versions with
  the design following. Edits made by you or another thread in between are
  shown first, with the choice to keep them or undo them too. The transcript
  is never shortened (`.netloom/chat-versions/`), the ledger entries of a turn
  carry its thread and message id. See `docs/designs/agent-rewind.md`.
* **Agent tools, from an empty project to a board**: *New project* writes an
  empty `.kicad_pro`, `.kicad_sch` and `.kicad_pcb`; in a folder without them
  the agent creates them with `design.new-files`. `design.place-symbol`
  (optional `value`, `footprint`) and `model.sch.add-power` snap to the
  1.27 mm grid, take the symbol from the installed KiCad library (so a
  `PWR_FLAG` drives its net instead of naming one) and number it (`#PWR01`,
  `#FLG01`). `model.sch.add-section {name, refs}` groups parts by function
  into a titled box (Power, Timer, Output ...); `model.list-items` lists the
  sections with their members, and moving a section's id moves its parts. The result lists each pin's position; `model.list-items` adds the
  pins and nets of the whole sheet, and `run.netlist` (kicadsexpr) returns the
  nets. `design.search-footprints` and `model.sch.set-footprint` assign
  footprints, `design.update-pcb` (with `preview`) is Update PCB from
  Schematic. A library used for the first time is added to the project's
  `sym-lib-table` / `fp-lib-table`, which ERC needs on a KiCad install that
  has no global table yet. `design.run-spice` returns the operating point of
  an `.op` run.
  Eight schematic edits work on pins, nets and parts instead of points
  (`sch_ops.py`): `model.sch.connect-pins {a, b}` (pins as `R1.2`; a wire when
  near, the same label or power symbol when far), `disconnect-pin {pin}`,
  `insert-series {net_at, ref_value}` (cuts a wire and puts a 2-pin part in),
  `rename-net {from, to}`, `delete-part {ref, with_helpers, rejoin}`,
  `swap-symbol {ref, lib_id}` (same pins, wiring kept), `add-no-connect {at}`
  and `cleanup-dangling`. Each is planned, checked on a copy (which pins share
  a net afterwards) and applied as one undo step; one that would connect or
  split something else is refused. Only `connect-pins` and `add-no-connect`
  count as small edits, the others always wait for your Apply.
  On the board, `design.board-outline` draws an Edge.Cuts outline when there
  is none: a rectangle (given `width` / `height`, or fitted to the parts), or
  with `shape` a `rounded` rectangle (`width`, `height`, `corner_radius`), a
  `circle` (`diameter`) or a `polygon` (`points`, `[[x, y], ...]`, 3 or more);
  `design.autoplace` packs the parts lying outside it into its free space, and
  `design.autoroute` runs Freerouting on a copy and adds the new tracks and
  vias. `design.mounting-holes` (`size` M2, M2.5 or M3) puts four library
  `MountingHole` footprints in the corners, 4 mm from the edges (further in
  along the diagonal on rounded corners); it places all four or none, and the
  PCB command `add-mounting-holes` does the same. Each is one undo step; none
  changes an existing outline, a placed part or routed copper.
  `design.place-group` places named parts (`refs`) by
  intent and stages the whole group as one pending ghost (one Apply, one
  undo; never applied directly): `mode` `region` (a rect `[x0, y0, x1, y1]`
  in mm or `left` / `right` / `top` / `bottom` third of the outline), `edge`
  (each part onto that outline edge, its connector side - the pad with the
  most connections outside the group - facing out), `row` and `ring` (even
  `pitch`, `angle` = part rotation, a row along an `edge` or in a `region`)
  and `cluster` (like `design.autoplace` for just those parts); `side`
  `B.Cu` flips them. Locked parts are refused; bad input or no room is an
  error with a `code`, and nothing is staged. A model that writes tool arguments that are not JSON
  shows as one short chat line per slip, and the turn stops after
  six in a row (`scripts/netloom/agent_claude.py`).
  One turn may make up to 200 tool calls (a 15-part schematic takes about
  70). `design.autoplace` puts each part next to what it connects to,
  `design.autoroute` never leaves a track narrower than its net's width, and
  Board setup before routing: `design.board-setup` reads the design-rule
  minimums, net classes, layer count and stackup; `design.set-netclass {name,
  clearance, width, via_diameter, via_drill, nets[]}`, `design.set-layers
  {count: 2|4}`, `design.set-rules {preset | rules}`,
  `design.set-diff-pairs {pairs?[]}` (differential pairs, detected from the net
  names when none are given) and `design.set-stackup {rows[{layer, thickness,
  material}]}` change them, each
  staged as a ghost (Apply writes the `.kicad_pro` / the board).
  `design.autoplace` takes `only` (refs), `side` (front / back / both),
  `effort`, and puts connectors on the nearest edge and decoupling capacitors
  within 3 mm of their IC's power pin unless told not to; parts that do not
  fit come back with a `suggested_size` for the outline.
  `design.ground-plane` pours and fills GND over the routed board.
  `design.stitch-vias {net, mode: grid|edge, pitch, inset}` stitches the pours
  of a net together with vias: each via is DRC-checked on a scratch copy, the
  survivors are written as one undoable step, and the pours need
  `design.refill-zones` afterwards. Power
  symbols hide their `#PWR` reference. `design.run-spice` takes `step` /
  `stop` for a transient run and `models: ["ne555"]` for the behavioural 555
  in `scripts/netloom/spice_models/`; schematic and board renders go to
  `renders/<name>/sch` and `renders/<name>/pcb`.
* **Theme**: auto (follows the OS) / light / dark, remembered per browser.

**Agents** are visible while they work. Edits sent as
`POST /api/v1/{sch,pcb}/commands {"file", "actor": "Hermes", "commands": [...]}`
are attributed to that actor: open tabs flash the changed items, fly a
named cursor there and log the change ("Hermes moved R1"). Edits written
straight to the files show up the same way as "external" (or with the name
from a fresh `.netloom/activity.jsonl` line). To show where an agent is looking
before it edits:

    python3 scripts/netloom/netloom_presence.py --actor Hermes --file board.kicad_pcb --at 110,105 --note "routing GND"

API: `GET /api/v1/project`, `GET /api/v1/{sch,pcb}?file=`,
`POST /api/v1/{sch,pcb}/commands`, `POST /api/v1/sch/erc`,
`POST /api/v1/pcb/drc`, `GET /api/v1/pcb/3d?file=`, `GET /api/v1/pcb/3d-info?file=`,
`GET /api/v1/lib/search?q=`, `GET /api/v1/lib/symbol?lib_id=`,
`GET /api/v1/parts/search?q=&source=jlcpcb|digikey|kicad`,
`POST /api/v1/parts/import {lcsc}`, `GET|POST /api/v1/sim/...`
(`POST /api/v1/sim/new {name, template: empty|rc}`,
`POST /api/v1/sim/schematic-run {file, analysis: {type: tran|ac|dc|op|deck, ...}, currents: [ref]}`),
`GET /api/v1/search?q=`, `GET /api/v1/projects`, `POST /api/v1/project/open {path}`,
`GET /api/v1/chat?channel=`, `POST /api/v1/chat/{send,answer,ghost,thread}` (send: `apply_mode` review|small|all; `thread {channel?, model?, effort?}` sets a thread's own model/effort, `''` clears; `GET /chat` reports them as `thread`),
`GET /api/v1/parts/detail?lcsc=`, `GET /api/v1/parts/svg?lcsc=&kind=symbol|footprint`,
`GET /api/v1/fp/search?q=&lib=&filters=&pins=`, `GET /api/v1/fp/libs`, `GET /api/v1/fp/footprint?id=`,
`POST /api/v1/pcb/sync-preview {file, delete_extra?, replace?}`,
`POST /api/v1/presence`, `GET /api/v1/events` (SSE). Command ops — sch:
`place-symbol {unit?, reference?}, move-symbol, rotate-symbol, delete, add-wire, add-label {kind?, shape?},
add-no-connect, add-drawing, set-text, set-page, annotate,
set-fields {uuid, fields: {name: value | null}}, reset-fields {uuid}, move-items {uuids, dx, dy},
rotate-items {uuids, center, angle}, mirror-items {uuids, center, axis}, duplicate {uuids, dx, dy},
paste {from_file, uuids, dx, dy}, set-props {uuid, reference?, flags?}, undo, redo`; pcb: `move-footprint, rotate-footprint, flip-footprint,
move-items, rotate-items, duplicate, paste, set-footprint-props {uuid, at?, rot?, locked?,
reference?, value?}, set-footprint-model {uuid, offset?, rotate?, scale?}, add-track, add-via, delete, update-from-schematic {delete_extra?, replace?},
undo, redo` — locked footprints refuse to
move / turn / flip / delete unless `force` (validated in
`scripts/netloom/view_commands.py`).

For client work, `npm --prefix web run dev` serves the client with hot
reload and proxies `/api` to `NETLOOM_VIEW_URL` (default `http://127.0.0.1:8797`).
Checks: `python3 -m pytest tests` (schematic nets vs `kicad-cli` netlists,
board airwires vs `kicad-cli` DRC), `npm --prefix web test` (client units)
and the Playwright end-to-end suite, which drives every workspace in Google
Chrome against a throwaway copy of `samples/rc_led`:

    npm --prefix web run build && npm --prefix web run e2e

### spice_run - ngspice batch + parsed measurements
    python3 scripts/netloom/spice_run.py netlist.cir --json
    {"returncode": 0, "measures": {"out": 5.0}, "log_path": "...", "errors": []}
`measures` come from `name = value` lines (.meas) if present, else from the
operating-point `Node Voltage` table. Non-fatal ngspice complaints (e.g. a
failed .meas) land in `errors`; ngspice rc != 0 -> exit 1 + log tail.
`--want-raw` runs ngspice with `-r`, adds `raw_path` to the JSON and keeps the
run dir so the `.raw` survives (copy it into `<project>/sim/` for the viewer
SIM pane).

### hdl_synth - yosys synthesis stats
    python3 scripts/netloom/hdl_synth.py counter.v --top counter -o out/ --json
    {"json_path": "...", "cells": 22, "wires": 11, "cells_by_type": {"$_DFF_PP0_": 3, ...}}

### hdl_sim - iverilog/verilator sim or lint
    python3 scripts/netloom/hdl_sim.py counter.v --testbench tb.v --json
    {"returncode": 0, "stdout_tail": "...", "pass_hint": "IVERILOG_SIM_PASS count=2", "vcd_path": null}
`--simulator iverilog|verilator`; verilator without `--testbench` = lint only.
Runs in scratch cwd, so VCD dumps are found and reported in `vcd_path`.
Exit 0 means the toolchain ran - check `pass_hint` for the testbench verdict.

### hdl_netlist_svg - yosys JSON -> SVG
    python3 scripts/netloom/hdl_netlist_svg.py counter.json -o counter.svg --json
    {"svg_path": "...", "bytes": N}

### pcb_info - board readout via KiCad's bundled pcbnew
    python3 scripts/netloom/pcb_info.py board.kicad_pcb --json
    {"layer_count": 2, "copper_layers": ["F.Cu","B.Cu"], "board_bbox_mm": [x0,y0,x1,y1],
     "footprints": [{"ref","value","x_mm","y_mm","side","layer"}],
     "net_count": 4, "track_count": 8, "via_count": 0, "zone_count": 0}
KiCad prints a benign wxApp assert on stderr - ignore it. Missing KiCad
python -> exit 4 ("KiCad python not available").

### kicad_autoroute - route a board with Freerouting (headless)
    python3 scripts/netloom/kicad_autoroute.py board.kicad_pcb -o routed.kicad_pcb --json
    {"board": "...", "routed_board": "...",
     "before"/"after": {"tracks","vias","unconnected"},
     "routing_seconds": 30.1, "freerouting_tail": "..."}
Pipeline: Specctra DSN export (pcbnew) -> freerouting (JAR) -> SES -> import
(pcbnew). `-o` may equal the input path (route in place); default is scratch.
Exit 0 = fully routed, 5 = connections left unconnected (DRC-family rc).
Defaults: single-thread optimizer (multi-thread is upstream-flagged as
violation-prone), automatic neckdown OFF (keeps netclass width; opt in with
`--allow-neckdown`). `--edge-clearance-um 500` matches a 0.5 mm board rule
(KiCad's DSN export omits copper-to-edge clearance).
Freerouting engine: `~/bin/freerouting/freerouting` (v2.5.0 JAR + bundled
JRE 25 in `~/bin/freerouting/jre25`). Use the JAR - the v2.5.0 native CLI
binary crashes in batch routing (GraalVM serialization of ComponentOutline).
Verified on macropad (29 nets, 2 layers): 100% completion, 0 unconnected,
~30 s, 0 clearance/tracks_crossing violations; residuals: ~26/381 segments
necked to 0.15 mm + 1 copper-to-edge + pre-existing silk/courtyard noise.


`--preset` takes `1-layer`, `fast-2-layer`, `balanced-2-layer`,
`multilayer-planes` or `aggressive-reroute` (`--list-presets` prints the table
as JSON); `--layers F.Cu,B.Cu` overrides the preset's layers. Both reach
Freerouting as a generated rules file (via costs, rip-up costs, one
`layer_rule` per copper layer), so no new copper lands on a layer that is
switched off; `--passes` and the other flags win over the preset. While the
router runs its lines are passed on on stderr. On SIGTERM the router is
stopped and, if it left a session file, that partial result is imported
(`"stopped": true, "partial": true`).

### pcb_autoplace - auto-place unplaced parts in the outline
    python3 scripts/netloom/pcb_autoplace.py board.kicad_pcb --json
    {"status": "ok"|"overflow", "placed": N, "overflow": M,
     "needed_area": mm2, "outline_area": mm2, "positions": [...]}
Grid-packs UNPLACED footprints (at the origin) row-by-row inside the
Edge.Cuts outline bbox with `--spacing` gaps and `--margin` edge
clearance, rotating 90 degrees when that fits better. Existing
placements are never moved and their area stays blocked; Edge.Cuts is
never modified. Overflow: places what fits, writes a `place-overflow`
gate to `<project>/.netloom/workflow/gate.json` (choices `keep size (place
what fits)` / `enlarge board`), rc 5. `--enlarge` (started only after
the `enlarge board` answer) writes a bigger Edge.Cuts rectangle and
places the rest. `-o` may equal the input path (place in place).

### skidl_build - SKiDL script -> netlist
    python3 scripts/netloom/skidl_build.py skidl_divider.py -o out/ --json
    {"netlist_path": "...", "erc": {"errors": N, "warnings": N}, "stdout_tail": "..."}
Runs the script with cwd = scratch under `NETLOOM_PYTHON` with
`KICAD10_SYMBOL_DIR` set; returns the newest `*.net`. `erc` counts prefer
the netlist-generation pass (falls back to the ERC() pass).

### kicad_file_summary - kiutils file summary (no KiCad app needed)
    python3 scripts/netloom/kicad_file_summary.py design.kicad_sch --json
    {"kind": "schematic", "version": "20250114",
     "counts": {"symbols": 8, "graphicalItems": 7, "labels": 1, "junctions": 6, "noConnects": 0, "sheets": 0},
     "title": null, "bytes": 23347}
Kinds: schematic | pcb | symbol (.kicad_sym) | footprint (.kicad_mod).
Note: kiutils 1.4.8 needs a shim for KiCad 10 pads with empty net names
(applied here); boards beyond kiutils' parser -> `parse_error` (use
pcb_info then).

## What Netloom writes into a project folder

Everything Netloom keeps for a project lives in one hidden folder,
`<project>/.netloom/`. Nothing else is written into a project folder, except
a `.git` directory when you agreed to a version history (see below). The
entries, as named in `netloomcore/legacy.py` (`state_paths()`) and the
modules that own them:

| Path in `.netloom/` | Holds |
|---|---|
| `chat.jsonl` | the project chat transcript (main channel) |
| `chat-thread.json` | the agent session of the main channel |
| `chats/` | one transcript and thread file per further chat channel |
| `ghosts.json` | agent edits proposed as ghosts, waiting for Apply / Dismiss |
| `workflow/` | workflow gate and run data: `gate.json`, `verify.json`, `answer.json`, `run.json` |
| `lock` | the lock that keeps two viewers off one project |
| `<name>.kicad_pcb.bak`, `<name>.kicad_sch.bak`, `<name>.kicad_pro.bak` | backups of a design file before an edit (other files: relative path with `/` written as `__`, plus `.bak`) |
| `inbox/` | chat messages for Hermes mode, one `<id>.json` each |
| `attachments/` | files attached to a chat, one folder per thread |
| `diagrams/` | diagrams rendered for the agent |
| `history/` | the saved versions of a schematic or board (left pane > *History*) |
| `autosave/` | drafts of text and drawings still being edited |
| `git.json` | the version-history answer and the automatic-snapshots switch |
| `freshness.json` | which derived results are up to date |
| `prices.json` | fetched part prices |
| `plan.json`, `notes.md` | the agent's project plan and its notes |
| `review.json` | dismissed review findings |
| `datasheets/` | datasheets fetched for the agent |
| `chat-versions/` | per chat channel, the rewound and resent versions of messages (`<channel>.json`) |
| `activity.jsonl` | one line per tool run, shown as activity |

Some further caches live there too: `skills/`, `sim-results/`, `drc/` and
`web/`.

**Version history.** The first time a project is opened, Netloom asks once
whether to keep a version history. *Yes* creates a git repository (`.git`)
in the project folder and saves snapshots of your changes automatically;
*No* leaves the folder as it is. The choice is stored in `.netloom/git.json`
and can be changed later with the *Automatic snapshots* switch in the
*History* view (left pane). `.netloom/` is excluded from snapshot commits.

## Samples

- `samples/rc_led/` - clean R/C/LED/J1 project: ERC and DRC both exit 0
- `samples/broken/erc_fail.kicad_sch` - pin_not_connected + label_dangling (ERC exit 5)
- `samples/broken/drc_fail.kicad_pcb` - tracks_crossing + track_dangling (DRC exit 5)
- `samples/spice/divider.cir` - op point, `measures.out = 5.0`
- `samples/spice/rc_lowpass.cir` - tran + .meas, `trise = tau*ln(9) = 219.7 us`
- `samples/hdl/counter.v` + `tb.v` - `IVERILOG_SIM_PASS count=2`
- `samples/skidl/skidl_divider.py` - SKiDL netlist (2 generation errors: no footprints)
- `samples/generators/gen_samples.py` - regenerates the KiCad sample files

## Working examples (verified)

    # ERC on a clean schematic -> exit 0
    python3 scripts/netloom/kicad_erc.py samples/rc_led/rc_led.kicad_sch --json
    # ERC on the broken fixture -> exit 5, violations in JSON
    python3 scripts/netloom/kicad_erc.py samples/broken/erc_fail.kicad_sch --json; echo "exit=$?"
    # full fab package
    python3 scripts/netloom/kicad_fab.py samples/rc_led/rc_led.kicad_pcb -o /tmp/fab --json
    # schematic + per-layer PCB SVG
    python3 scripts/netloom/kicad_render.py samples/rc_led/rc_led.kicad_sch -o /tmp/r1 --json
    python3 scripts/netloom/kicad_render.py samples/rc_led/rc_led.kicad_pcb -o /tmp/r2 --layers F.Cu,Edge.Cuts --json
    # spice op point
    python3 scripts/netloom/spice_run.py samples/spice/divider.cir --json
    # live design view on samples/rc_led (long-running; Ctrl-C stops it cleanly)
    python3 scripts/netloom/netloom.py samples/rc_led 8791

## Gotchas (all verified on macOS arm64, KiCad 10.0.6, ngspice-47, 2026-10-09, headless)

- kicad-cli prints console messages in the app locale (German observed:
  "Mindestens eine Lage muss angegeben werden") - always parse its JSON
  output; these tools do.
- `kicad-cli pcb export svg` needs `--layers` (exit 1 without) and
  `--mode-multi` for one file per layer (v10; future default).
- `kicad-cli pcb|sch export pdf` takes a FILE path for `-o` (svg takes a
  directory).
- Power-symbol pin taps on a wire need junction dots or ERC reports
  dangling/pin errors - see the sample generator.
- Every KiCad project dir should have sym-lib-table/fp-lib-table or ERC
  grows library warnings.
- ngspice decks: first line is the title (a `* comment` works); `.meas`
  needs a real transition - use `pulse(...)`, not a DC source, or you get
  "out of interval".
- ngspice-47 batch + `-r` (raw file) disables `.measure` completely
  ("No .measure possible in batch mode") - with `--want-raw`, measures
  will be empty; that is expected.
- A failed `.meas` (rc still 0) shows up in `errors`, exit stays 0.
- sch png goes through rsvg-convert / qlmanage / ImageMagick; macOS
  qlmanage writes `<name>.svg.png`.
- KiCad's bundled python (pcbnew) emits a benign wxApp assert on stderr.
- On macOS, `/tmp` is NOT under `$TMPDIR` after realpath (`/private/tmp`):
  keep inputs under `$TMPDIR` (~/Projects, ~/Documents) or set `NETLOOM_ROOTS`.
- kiutils 1.4.8 cannot parse KiCad 10 pads with empty net names without a
  shim (kicad_file_summary applies one); anything else it chokes on is
  reported as `parse_error`.
- netloom is bound to 127.0.0.1 and writes only under `~/.netloom/PORT/`;
  its render children run in their own process group so stopping the viewer
  (Ctrl-C/SIGTERM) never leaves kicad_render/kicad-cli orphans behind.

- Freerouting native CLI (v2.5.0, macos-arm64): batch routing dies with
  `UnsupportedFeatureError` (serialization: `ComponentOutline`) right after
  "Job started" and the process hangs - use the JAR wrapper instead.
- pcbnew snippets that delete many items print dozens of "swig/python
  detected a memory leak" lines - benign noise, ignore.
- Autoroute runs are seed-random by default; never A/B flags on single runs.
## End-to-end check

    python3 tests/e2e_check.py

Runs every tool against the committed samples (clean + broken fixtures,
all exports, spice assertions, exit-code semantics) and prints PASS/FAIL
per check. Exit 0 = all green. The two venv checks are skipped with a note
if `~/.venvs/eda` is absent.

## Viewer chat -> kanban dispatch (netloom-inbox-dispatch)

In *Hermes* mode, messages sent in the netloom chat pane reach the
**electronics-engineer** agent of a Hermes kanban as a card within ~1 minute.
Set `NETLOOM_HERMES_SSH` (`user@host` of the Hermes machine) and optionally
`NETLOOM_HERMES_SSH_KEY` (an ssh identity file) for the immediate dispatch;
without them the message waits for the cron path below.

Flow:

1. netloom writes `<project>/.netloom/inbox/<8hex-id>.json` =
   `{"id", "ts", "project", "message", "status": "new"}` (plus `channel` +
   `scope` since G2 — the chat channel and the project files the message
   concerns; extra fields are ignored by the dispatcher) and appends the user
   line to the channel transcript: `<project>/.netloom/chat.jsonl` for `main`,
   `<project>/chats/<8hex-channel>.jsonl` for parallel channels.
2. Cron job `netloom-inbox-dispatch` (job id `9118f560dbec`, every 60 s, no-agent,
   runs in the Hermes gateway container; script
   `/opt/data/profiles/programmer/scripts/netloom-inbox-dispatch.py`) collects all
   `demos/*/.netloom/inbox/*.json` with `"status": "new"` in ONE ssh roundtrip,
   creates one kanban card per request (assignee `electronics-engineer`, skills
   `pcb-design-workflow` + `pcb-routing`, priority 1), and flips the file to
   `{"status": "dispatched", "card": "<task_id>"}` (other fields kept).
3. The electronics-engineer worker does the work per the pcb-design-workflow
   skill, appends its reply to `.netloom/chat.jsonl` (`role: "agent"`), and may
   archive the request as `done-<id>.json`.

Card title: `Viewer chat: <first 60 chars of message>`. The card body carries
the message verbatim, the project dir and the request id.

### When a message doesn't arrive

- **Inbox file state** (source of truth):
  - `"status": "new"` still sitting there = nobody picked it up (cron down or
    ssh Mac->NAS path broken).
  - `"status": "dispatched"` = a card exists; look it up with
    `hermes kanban show <card>` (title starts with `Viewer chat:`).
  - renamed to `done-<id>.json` = the worker finished it; reply should be the
    last `role: "agent"` line in `.netloom/chat.jsonl`.
- **Cron**: `hermes cron list` -> job `9118f560dbec` (see `last_status` /
  `last_error`). The job is persisted in the profile cron store
  (`/opt/data/profiles/programmer/cron/jobs.json`), so it survives gateway
  restarts.
- **Dispatch log**: `/tmp/netloom-inbox-dispatch.log` in the gateway container -
  one line per dispatched request, or the failure reason. Idle ticks log
  nothing and send no notification (deliberately quiet).

Idempotency: the card create is keyed on the request id
(`--idempotency-key netloom-chat-<id>`), so a re-run after a partial failure
(card created, writeback lost) can never create a second card.

Note: the Send button of the viewer lands with netloom v3; the pipeline was
verified end-to-end with manually written request files (same format).

## status.json v3 contract (server core / feature lanes)

The v3 viewer reserves eight top-level feature keys. They are **always present**
in `status.json` (`FEATURE_DEFAULTS` + `build_features()` in `netloom.py`;
`status.setdefault` after `build_status()`), so a missing or broken feature can
never break the status write. `null` = feature inactive/absent (documented per
key); lanes own the value shapes:

| key | shape | owner lane |
|---|---|---|
| `copper` | `{layers: {"F.Cu": "/copper-F.Cu.svg", …}, board, mtime, generated_ts}` | copper/BOM |
| `bom` | `null` \| `{updated, lines, groups[], rows, count, csv_url, generated_ts}` | copper/BOM |
| `freerouting` | `null` \| `{active, pass, score_before, score_after, router_score, incomplete_connections, clearance_violations, job_state, last_line_ts}` (+ top-level `conv`) | telemetry |
| `runs` | `[{ts, tool, label, exit, duration_s, detail, metrics, running?}]` | telemetry |
| `stages` | `[{n, name, ts, dur, now_dur?}]` (same as top-level `stage_history`) | telemetry |
| `reports` | `[{file, ts, summary{}}]` (whitelisted `reports/*.json`) | telemetry |
| `chat` | `{tail: [{ts, role, text, id?}], dispatch: {id: new\|dispatched\|answered}, skipped, dispatch_errors}` | chat/dispatch |
| `dispatch` | `{id: new\|dispatched\|answered}` (top-level alias of `chat.dispatch`) | chat/dispatch |

Mapping to `docs/design/netloom-v3.md` names: `layers` -> `copper.layers`
(map layer->svg url, board order), `stage_history` -> `stages` (+ alias),
`conv` -> top-level `conv`, `bom`/`runs`/`chat.*` keep their names.

### Feature-lane plug-in points (no shared-function edits)

- **Server:** optional sibling module `scripts/netloom/view_feat_<key>.py` exposing
  `build(viewer) -> value`; dict values are shallow-merged over the safe
  default, other values replace it. Missing module -> default; a raising module
  logs one line to `viewer.log` and falls back. Keys already produced by
  `build_status()` are never overwritten.
- **Page:** `window.NETLOOM.registerPane({id, render(status)})` — called on
  every 2 s poll (and once at registration) with the full status object;
  `window.NETLOOM.onStatus(fn)` — same cadence for lanes that enhance shared
  elements. Legacy/pan-zoom form `registerPane(portEl, moverEl, isSvg)` is
  dispatched to `pzInit`. Shared helpers on `window.NETLOOM`:
  `pzInit pzZoomAt pzClamp pzReset` (v3 spec §4).
- **Lane scripts:** `scripts/netloom/view_lanes/lane-<key>.js` is copied into the
  view dir at startup and auto-loaded by the page (missing files are silently
  skipped) — lane JS never needs to touch the shared page.

## Viewer extras: Export panel, SIM pane, workflow gates

### Export panel
The EXPORT menu (top right) lists the project's downloadable artifacts with
sizes. `GET /export?file=<name>` serves them (extension whitelist:
`.kicad_sch` / `.kicad_pcb` / `.kicad_pro` / `.zip` / `.cir` / `.raw`;
basename only - path traversal is rejected with 400, unknown files 404).
ZIP bundles are built lazily into the view dir and refreshed when sources
change:

- **Project ZIP** - the three KiCad files (open directly in KiCad).
- **EasyEDA ZIP** - project files + `fab/` gerbers/drill + `bom.csv`
  (EasyEDA Pro: File -> Import -> KiCad, project or gerbers).
- **LTspice ZIP** - all `*.cir` + the newest `*.raw` (open .cir or .raw
  directly in LTspice).

### SIM pane (LTspice-style waveform view)
`<project>/sim/` holds the simulation artifacts: decks (`*.cir`), rawfiles
(`*.raw`) and a measures JSON (`{"measures": {...}}` - the object
`spice_run.py --json` prints). Produce the raw with
`python3 scripts/netloom/spice_run.py sim/deck.cir --want-raw --json` and copy
`raw_path` next to the deck (fallback: newest `*.raw` anywhere in the
project). `status.json.sim` = `{running, analyses: [{kind, points,
x: {name, unit, v, log}, series: [{name, unit, color, y}], measures?}],
measures}`; series above 50 000 points are decimated server-side. The raw
parser is stdlib-only (ascii + binary sections); provenance: modeled on the
ngspice/LTspice `.raw` format, kept dependency-free on purpose.

### Workflow gates (G1/G2)
Per `docs/design/netloom-workflow-gates.md`: the viewer reads
`<project>/.netloom/workflow/gate.json` + `verify.json` into `status.json.gate`
(`{id, kind, question, choices, stage, answered}`) and `status.json.verify`
(`{ok, failing[]}`), both nullable. The CHAT column shows the pending gate as
a card with one button per choice; the NOW card shows `verify.failing`.
The viewer's only write is `POST /answer` `{id, choice, comment?}` ->
`.netloom/workflow/answer.json` `{id, choice, comment, ts}`. A stale answer
(id != current gate id) or an answer without a gate is ignored (200, no
error); an unknown choice is 400; the buttons disable once answered.

### Run tools from the UI (POST /run)
The RUNS pane has buttons for the five common actions. `POST /run {"tool":
"erc"|"drc"|"route"|"fab"|"place"}` spawns the matching `scripts/netloom/` CLI
on the newest `*.kicad_sch` / `*.kicad_pcb` (fab -> `<project>/fab/`, route
and place in place), then reports via `.netloom/activity.jsonl` (RUNS/ACTIVITY
panes) and `reports/<tool>.json` (DRC pane + reports lane). Whitelisted argv
only, one run per tool at a time (409), 900 s timeout. CLI exit codes apply:
5 = violations present. `place` (`pcb_autoplace.py`) packs UNPLACED
footprints into the Edge.Cuts outline; on overflow it places what fits
(rc 5) and writes a `place-overflow` workflow gate - answering
`enlarge board` (POST /answer) grows the Edge.Cuts rectangle and places
the rest.

### Parts search + import (GET /parts, POST /part)
The PARTS pane (rail icon) searches LCSC through `part_search.py`:
`GET /parts?q=<query>` -> `{"ok": true, "results": [{lcsc, mpn, manufacturer,
desc, package, basic, price_1, stock}, ...]}` (query non-empty, <= 80 chars,
60 s cache, `--limit 20`; `{"ok": false, "reason": "search unavailable"}` when
the backend is missing or fails). `POST /part {"lcsc_id": "C2040"}` runs
`part_fetch.py --lcsc_id X --project DIR --json` (whitelisted id `C` + 3-8
digits, one import at a time -> 409) and lands an activity row (`part_fetch.py`,
metrics symbols/footprints). Imported parts are listed from
`<project>/local-parts/parts-index.json` (served via `/doc/parts-index.json`).

## Running in a container

`docker/` holds an image with KiCad 10, ngspice and the built web client, and a
compose file for it. It runs in Docker and in OrbStack. From the repository root:

    docker compose -f docker/compose.yml up -d --build

Then open `http://localhost:8765/`. KiCad publishes its image for amd64 only, so
on Apple Silicon the container runs emulated and the first build takes a while.

| Setting | Meaning | Default |
|---|---|---|
| `NETLOOM_PORT` | port on the host | `8765` |
| `NETLOOM_BIND` | address on the host the port is published on | `127.0.0.1`, this machine only |
| `NETLOOM_PROJECTS` | folder on the host that holds the projects, as an absolute path | `docker/projects` |
| `NETLOOM_VIEW_HOSTS` | names and addresses the page may be opened under, comma separated | none, so only `localhost` |

Set them in the shell or in a file passed with `--env-file`.

Netloom has no login: whoever reaches the port can read and change the
projects. The port is therefore published on this machine only. To open the
page from other machines, publish it on the network and list the names the
host is reached under. Do this only on a network you trust, such as a tailnet:

    NETLOOM_BIND=0.0.0.0
    NETLOOM_VIEW_HOSTS=my-mac.tailnet-name.ts.net,my-mac,100.64.0.1

On a Linux host the projects folder must be writable for the container's user
(`kicad`, uid 1000); create it yourself before the first start.

An empty projects folder gets a copy of `samples/rc_led` on the first start.
Settings and chat history live in the `netloom-state` volume and survive a rebuild.
The in-app agent needs a backend inside the container; without one the editors
work and the chat does not. Either enter an API key in Settings, or use your
Claude subscription: the image contains Claude Code, so sign in once and pick
"Claude (your subscription, no key)" in Settings:

    docker exec -it netloom claude auth login

The sign-in is kept in the `claude-state` volume and survives a rebuild.

`docker/redeploy.sh` rebuilds the container from a checkout and goes back to the
previous image if the new one does not answer. The "Redeploy Mac mini" workflow
runs it every night at 03:00 UTC on the Mac mini's runners, against
`~/netloom-docker` (`repo/` is the deployed copy, `netloom.settings` the
settings above). It does nothing when master has not moved; start it by hand
from the Actions tab, with "force" to rebuild anyway.

## Remote access (Tailscale)

The viewer answers only to its own names: loopback (`127.0.0.1`, `localhost`),
a Tailscale serve name (`*.ts.net`) and whatever `NETLOOM_VIEW_HOSTS` lists. Any
other `Host` header gets 403 (DNS-rebinding guard), and so does a write whose
`Origin` is another site. Scripts and agents that send no `Origin` are
unaffected.

    /Applications/Tailscale.app/Contents/MacOS/Tailscale serve --bg <port>

Maps `https://my-mac.tailnet-name.ts.net/` -> `http://127.0.0.1:<port>/`
(tailnet-only, TLS terminated by Tailscale). Check with
`tailscale serve status` (bare host = the 443 route) and
`curl -i https://my-mac.tailnet-name.ts.net/status.json`.
Verified 2026-10-13: HTTP/2 200 through the tailnet URL.
NOTE: `--bg` REPLACES the previous root mapping (was `/ -> 127.0.0.1:8770`);
restore with `tailscale serve --bg 8770` or remove with
`tailscale serve --https=443 off`. Point it at the live viewer port after each
viewer restart (port is remembered in `~/.netloom/last-port`).

### Following a board run from a phone

Open `https://<your-host>.ts.net/?view=run` on a phone that is on the tailnet.
The page shows the stage strip of the open board run and the question it waits
on (Approve / Revise / Abort with a comment field, or the agent's options as
buttons) in one column, without the editor. It updates by itself when the run
moves on; with no run open it links to the full app (the same address without
`view=run`). It uses only the chat API.

**Anyone on the tailnet has full rights**, because the viewer has no login:
whoever can open the page can answer gates and abort the run, and can open the
full app and edit the project. Share the tailnet, not the link. The LAN share
(PIN, guests) still refuses the chat endpoints.
