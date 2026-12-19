# eda v6 — architecture (2026-10-22)

Supersedes the editor parts of `netloom-v5-redesign.md`. The v5 decisions on
the *product* (canvas-first, agent ghosts, wizards, freshness, DRC gate) stand;
what changes is how the editor is built.

## Why v6

The v5 canvas is not an editor, it is a sketch over a thin geometry feed:

- `/model-items` sends position + reference per symbol, so the schematic draws
  every part as the same 7.62 × 6.35 mm box. No symbol graphics, no pins; wires
  end in empty space.
- The PCB view draws pads and tracks only: no footprint graphics, no board
  outline, no zones, no ratsnest. Footprints cannot be selected or moved even
  though `pcb_model` can move/rotate/flip them (the ops are not exposed).
- One viewport is shared by both views, `fit()` gives up silently when the
  canvas has no size yet, every gesture is a POST plus a full re-fetch, and
  load errors are swallowed.
- `netloom.py` (≈4 000 lines) mixes HTTP, tool runner, agent, freshness and
  edit API; `v5/app.js` (≈1 600 lines) is one untyped file with no tests for
  the editor logic.

The root cause is that no layer of the system understands the design: what a
symbol looks like, where its pins are, which pins share a net. v6 adds that
layer and builds the editor on top of it.

## Decisions

1. **The Python document model is the authority.** One domain package
   (`netloomcore/`) loads KiCad files, resolves everything a view or an agent needs
   (symbol graphics, pin positions, connectivity, footprint graphics, board
   outline, ratsnest), applies edits as undoable commands and writes the files
   back. Browser, agent and CLIs all edit through it — never by patching files.
2. **KiCad stays the authority for verification and output.** ERC, DRC, BOM,
   netlist and fab export keep running through `kicad-cli` (the existing
   `scripts/netloom/kicad_*` contracts are unchanged). netloomcore's own connectivity
   is tested *against* kicad-cli's netlist.
3. **The browser is a typed, thin client.** TypeScript + Vite in `web/`. It
   renders resolved geometry, runs tools as state machines, previews gestures
   locally (optimistic), and sends commands. It never re-implements design
   rules or connectivity.
4. **One versioned API, push not poll.** `/api/v1/...` JSON, documents carry a
   revision; changes are pushed over Server-Sent Events. The legacy endpoints
   (`/status.json`, `/model-items`, `/model-edit`, …) stay until their
   consumers have moved.
5. **Stdlib-only Python stays.** netloomcore and the server use the standard
   library only, as the rest of the repo does. Node is a build-time dependency
   of the web client, not a runtime one.

## Layers

```
 web/ (TypeScript)          editor shell · tools · renderer · viewport
        │  /api/v1  (JSON + SSE)
 server (netloom.py → api module)   routing · sessions · event stream
        │
 netloomcore/ (Python, stdlib)  document model · resolve · connectivity · commands · io
        │
 KiCad files on disk  ◄──  kicad-cli (ERC/DRC/netlist/fab)  ◄── scripts/netloom/*
```

### netloomcore

```
netloomcore/
  sexpr.py              lossless S-expression parse/serialize (moved from
                        scripts/netloom/kicad_sexpr.py, which re-exports it)
  geom.py               points, bboxes, KiCad orientation transforms
  schematic/
    model.py            dataclasses: Schematic, SymbolInstance, LibSymbol,
                        Pin, Wire, Junction, Label, NoConnect, Sheet, …
    load.py             sexpr tree → model (KiCad 7–10 formats)
    resolve.py          instance → world-space graphics, pins, fields
    connectivity.py     nets from wires, pins, labels, power symbols
    document.py         model → API JSON (the v1 schematic document)
  board/                .kicad_pcb: load (world-space items), shapes,
                        connectivity (copper overlap + ratsnest), document
  library.py            symbol library lookup, flattening, search index
  (edits)               phase 2/4 commands still apply through the M2
                        models (scripts/netloom/{sch,pcb}_model.py) via
                        scripts/netloom/view_commands.py
```

Rules:

- **Lossless.** Loading keeps the original S-expression tree; the model holds
  references into it. Untouched parts of a file round-trip byte-for-byte (the
  guarantee the M2 models already give, kept).
- **Resolve is pure.** `resolve` and `connectivity` are functions of the model;
  no I/O, no caching inside. The server caches by file digest.
- **Coordinates.** Everything leaving netloomcore is in schematic/board
  millimetres, Y down, already transformed (rotation, mirror, unit, body
  style). The client never sees library coordinates.

### Server

Phase 1 adds the v1 routes to `netloom.py` as a thin layer over netloomcore.
The later split moves HTTP plumbing, the tool runner, the agent and freshness
into their own modules; `netloom.py` keeps its CLI and becomes the entry
point.

| route | phase | purpose |
|---|---|---|
| `GET /api/v1/project` | 1 | design files of the project + revisions |
| `GET /api/v1/sch?file=` | 1 | resolved schematic document |
| `GET /api/v1/events` | 1 | SSE: `doc-changed` when a design file changes |
| `POST /api/v1/sch/commands` | 2 | apply a command batch, returns new revision |
| `GET /api/v1/pcb?file=` | 3 | resolved board document |
| `POST /api/v1/pcb/commands` | 4 | board commands |
| `GET /v6/*` | 1 | the built web client (`web/dist`) |

### Schematic document (v1)

```jsonc
{
  "version": 1, "file": "rc_led.kicad_sch", "rev": "<sha1 of file>",
  "paper": {"size": "A4", "w": 297, "h": 210},
  "bbox": [x0, y0, x1, y1],
  "symbols": [{
    "uuid", "lib_id", "ref", "value", "unit", "at": [x, y], "rot", "mirror",
    "power": false, "bbox": [..],
    "graphics": [ {"t": "rect"|"poly"|"circle"|"arc"|"text", ...} ],
    "pins": [{"number", "name", "type", "at": [x, y], "end": [x, y],
              "hidden", "net"}],
    "fields": [{"name", "text", "at", "angle", "size", "justify", "hidden"}]
  }],
  "wires": [{"uuid", "kind": "wire"|"bus", "pts": [[x, y], ...], "net"}],
  "junctions": [...], "no_connects": [...],
  "labels": [{"uuid", "kind": "local"|"global"|"hier", "text", "at",
              "angle", "size", "shape", "net"}],
  "sheets": [...], "texts": [...], "graphics": [...],
  "nets": [{"id", "name", "pins": [["R1", "1"], ...]}]
}
```

### web/

```
web/
  src/
    api/        typed client + document types (mirror of the JSON above)
    core/       vec/bbox math, viewport (camera per document), spatial index
    render/     canvas renderer per document kind, theme
    editor/     selection, hover, tools (state machines), command stack
    ui/         shell: toolbar, inspector, status bar
  test/         vitest unit tests (geometry, viewport, hit testing)
```

- One camera per open document; `fit` waits for a laid-out canvas.
- Hit testing runs on the resolved scene with bbox pre-filtering (pins
  first, then labels, wires, fields, bodies); a spatial index comes in when
  sheet sizes need it.
- Tools are explicit state machines (`idle → pressed → dragging → commit`),
  so a gesture's preview is local and only the commit goes to the server.
  One exception: a schematic drag asks `POST /api/v1/sch/preview-move` (a dry
  run of the move command, once per grid step) how attached wires re-route,
  so the preview is exactly what the drop writes. Likewise the Update PCB
  dialog shows `POST /api/v1/pcb/sync-preview`, the update's own plan.
- Cross-probing: each editor reports its selection as `{refs, net}`; the
  shell hands it to the other editor (guarded, so it never echoes back),
  which selects the same parts or highlights the net and centres them when
  it is next shown.
- A workspace sends its commits one at a time, in order; the inspector keeps
  the field being typed in when a document lands mid-edit.
- `npm --prefix web run build` writes `web/dist`, which the server serves at
  `/v6/`. `npm --prefix web run dev` runs Vite with a proxy to a running
  `netloom.py`.

## Phases

Status (2026-10-22):

- **Phase 1 — done.** netloomcore nets and names equal kicad-cli's on all
  samples (`samples/orient` covers 12 orientations, multi-unit parts and a
  De Morgan body style) and on three real projects outside the repo.
- **Phase 2 — basic editing done.** Place (from KiCad libraries or imported
  LCSC parts), move, rotate, delete symbols; wires with pin snapping; net
  labels; undo/redo; ERC with markers. Open: multi-select, drag with
  rubber-banding wires, field editing, buses, hierarchy editing.
- **Phase 3 — done.** netloomcore board model: footprints, pads as outlines,
  tracks/arcs, vias, zone fills, outline; copper connectivity and ratsnest
  (airwires equal kicad-cli DRC's unconnected count on the samples, on two
  real boards with zones and after edits).
- **Phase 4 — first cut done.** Move/rotate/flip footprints, interactive
  45° router with layer change via and clearance preview, vias, delete,
  undo/redo, DRC with markers, 3D view (kicad-cli glTF). Open: zone
  refill after edits, netclass-aware clearances, push-and-shove, arcs,
  update-PCB-from-schematic (new symbols do not yet get footprints on the
  board).
- **Simulation workspace.** Circuits are ordinary `.kicad_sch` files (under
  `sim/`) drawn with the schematic editor plus a palette of
  `Simulation_SPICE` parts; `place-symbol` copies the library's `Sim.*`
  fields onto the instance, `set-fields` edits them (one undo step).
  `POST /api/v1/sim/schematic-run`: kicad-cli writes the SPICE netlist,
  ground nets (GND, 0, ...) become node 0, the chosen analysis replaces
  the file's directives, and every probed part gets a series 0 V source
  (`vprobe_<ref>`) so its current exists in every analysis (ngspice has no
  AC device currents). Vectors come back tagged with the schematic net
  (`v(<eeschema name, "()" -> "_", lowercased>)`) or reference; OP results
  as volts per net id and amps per reference. The client keeps probes by
  net name / reference, colours probed nets and pins value call-outs to
  them. Oracles: RC corner at 1/(2 pi R C), the divider law, one current
  through a series loop (`tests/test_sim_schematic.py`).
- **Also added:** SPICE deck editor (analyses, plot, measures),
  parts search (JLCPCB/LCSC with EasyEDA import, DigiKey with credentials,
  KiCad libraries), light/dark/auto theme, agent presence (attributed
  edits, change flashes, named cursors, activity feed).
- **Also added (2026-10-25):** agent chat (Hermes inbox + in-app agent,
  gate answers), project pane with project switching, project-wide search,
  parts preview (photos, symbol / footprint, attributes, prices).
- **Parity phase 3 — done (2026-10-25):** schematic → board: footprint
  browser and assignment, Update PCB from Schematic (`board_sync.py`, the
  `update-from-schematic` board command), schematic parity in the DRC,
  cross-probing. The board writer is a port of KiCad's formatter.
- **Parity phase 2 — done (2026-10-25):** attached-wire dragging at 90°
  (L / Z / U around pins, wires and bodies, split at junctions, never
  touching another net), junction upkeep, connectivity tools, annotation, multi-unit parts,
  drawings and page settings.
- **Editor parity with eeschema / pcbnew:** gap list and phases in
  `docs/design/netloom-v6-parity.md`.
- **Phase 5 — cut-over:** not started.

The phase descriptions below are the original plan.

1. **Schematic, correct and read-only.** netloomcore schematic model, resolve and
   connectivity; v1 schematic document + events; v6 client renders real
   symbols, pins, fields, wires, junctions, labels; pan/zoom/fit; hover and
   select with net highlighting; inspector. *Exit:* netloomcore nets equal
   kicad-cli's netlist on every sample schematic; rendering checked against
   `kicad-cli sch export svg`.
2. **Schematic editing.** Command layer (move/rotate/mirror/delete symbols,
   draw wires with pin snapping, labels, power, junction maintenance,
   undo/redo), wires drag with moved symbols, live ERC-lite from
   connectivity, full ERC through kicad-cli on demand.
3. **Board, correct and read-only.** Footprint graphics, pads, tracks, vias,
   zones, Edge.Cuts outline, ratsnest from the schematic nets; layer
   visibility.
4. **Board editing.** Move/rotate/flip footprints, net-aware routing with
   live clearance checks, vias, delete, undo/redo; DRC through kicad-cli.
5. **Cut-over.** Agent, wizards, files, BOM, sim and freshness move onto the
   v1 API and the v6 shell; v6 becomes `/`; v5 and the legacy page are
   retired. The `netloom.py` split happens here at the latest.

## Testing

- **Netlist oracle.** For every sample schematic, netloomcore's nets (as sets of
  `(ref, pin)`) must equal the nets in `kicad-cli sch export netlist
  --format kicadxml`. This catches transform, unit and connectivity mistakes.
- **DRC oracle.** The board ratsnest has exactly as many airwires as
  `kicad-cli pcb drc` reports unconnected items, before and after edits.
- **Round-trip.** Load → save of an untouched file is byte-identical; load →
  command → save keeps ERC/DRC results stable (kicad-cli). The board writer
  reproduces KiCad's demos byte for byte where KiCad is installed.
- **Parity oracle.** After Update PCB from Schematic, `kicad-cli pcb drc
  --schematic-parity` reports nothing (`tests/test_board_sync.py`).
- **Client.** vitest for math, viewport, hit testing, sim params and probes.
- **End to end.** Playwright (`web/e2e`, `npm run e2e`) starts netloom on a
  throwaway copy of `samples/rc_led` and drives every workspace in Chrome:
  shell keys / theme / find / parts drawer / panels / agent presence,
  schematic drag (texts follow) / rotate / delete / wires / labels / undo /
  ERC, PCB move / rotate / flip / router / vias / DRC, 3D load / camera /
  missing-model stand-ins, and the simulation workspace from the example
  circuit to a hand-drawn divider. Assertions read the API documents, not
  pixels; `window.__eda.client(ws, [x, y])` maps model millimetres to
  screen points. Any uncaught page error fails the test.

## Not in scope (for now)

Hierarchical connectivity across sheets (phase 1 renders each sheet and
connects within it; global labels and power nets are global), bus member
expansion, multi-user editing.
