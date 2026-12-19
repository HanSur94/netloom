# netloom v6 — KiCad editor parity: gap list and plan

Goal: the v6 schematic and PCB editors do what eeschema and pcbnew do for
everyday design work, on the same files, with every edit going through the
command layer (undo, agent attribution, live sync). This file is the honest
inventory (2026-10-25) and the order we close the gaps in.

Status: ✓ done · ◐ partial · ✗ missing. Effort: S (≤1 day) · M (days) · L (week+).

## Schematic editor (eeschema)

| Area | Feature | Status | Effort | Notes |
|---|---|---|---|---|
| Selection | single select, hover, net highlight | ✓ | | |
| | box select (window / crossing), lasso (Alt-drag), shift-click, select all | ✓ | | lasso picks by bounding-box centre, in both editors |
| Edit | move (drag) with texts, rotate, delete, undo/redo | ✓ | | texts follow since d429aae |
| | mirror X / Y, rotate a selection around its centre | ✓ | | phase 1; netlist-checked |
| | drag keeps wires attached ("G") | ✓ | | wires follow at 90° (L, Z or U around pins, wires and bodies; split at junctions like eeschema), never onto another net; preview = server dry run |
| | copy / paste / duplicate / cut (also into another sheet) | ✓ | | phase 1; lib symbols come along |
| | edit fields (ref, value, footprint, any field), add / remove fields | ✓ | | phase 1; moving field texts on canvas ✗ |
| | change symbol / swap library id | ✗ | M | |
| | multi-unit parts: pick unit, place remaining units | ✓ | | U cycles units; remaining units continue with one reference |
| | DNP / in BOM / on board / exclude-from-sim toggles | ✓ | | phase 1; DeMorgan ✗ |
| Wiring | wires with pin snap, orthogonal | ✓ | | |
| | junctions added / removed automatically | ✓ | | T/pin junctions follow edits; intentional crossings preserved |
| | no-connect flags | ✓ | | Q / toolbar; selectable and undoable |
| | global / hierarchical labels, power ports quick-place | ✓ | | G / H / P and power menu |
| | quick-place keys for common parts | ✓ | | R, Shift+C, Shift+L, D, Shift+D, N, V; editable in Settings |
| | auto-connect selected parts, cleanup with a review list | ✓ | | tick list + ghost, one undo step; cleanup is one pass (no cascade) |
| | named sections, comment threads | ✓ | | stored as KiCad rectangle + text / hidden text, so KiCad keeps them |
| | buses, bus entries, bus aliases | ◐ | M | draw/edit buses + entries; aliases and member expansion still missing |
| | wire / label drag, break wire, merge collinear | ✗ | M | |
| Hierarchy | open sheets, sheet navigator | ◐ | S | open by double-click only |
| | create sheet, sheet pins, hierarchical connectivity | ✗ | L | connectivity is per sheet today |
| Annotation | next free reference on place | ✓ | | |
| | annotate / re-annotate whole schematic | ✓ | | toolbar; Shift-click re-annotates all, units stay grouped |
| Graphics | text, text boxes, lines, rectangles, circles, arcs, images | ✓ | | create, select, move, edit text; PNG images up to 5 MiB |
| Checks | ERC (kicad-cli) with markers | ✓ | | |
| | live electrical hints while editing | ✗ | M | from netloomcore connectivity |
| Flow | footprint assignment (per symbol, from library browser) | ✓ | | phase 3; inspector … and the Update PCB table (CvPcb), symbol filters + pin count |
| | update PCB from schematic (add / remove footprints, nets) | ✓ | | phase 3; F8 / toolbar / DRC hint; oracle: `kicad-cli pcb drc --schematic-parity` |
| | cross-probing sch ↔ pcb (select one, highlight the other) | ✓ | | phase 3; parts and nets, Show in PCB / Show in schematic; other sheets ✗ |
| | BOM, netlist, PDF / SVG plots (kicad-cli) | ◐ | S | tools exist (v5); no v6 UI |
| Libraries | symbol library browser + KiCad / LCSC search | ✓ | | parts drawer with previews |
| | symbol editor | ◐ | | Library view: pins, rectangles, polylines, units, checks; arcs / circles / texts are kept, not edited; alternate body styles ✗ |
| | footprint editor | ◐ | | Library view: pads, package generator (chip, SOIC, BGA), pad arrays, checks; arcs, custom pads and slots are kept, not edited |
| | part generator from a datasheet | ✓ | | Library view; pins and package read by the configured model |
| Sheet | page size, title block | ✓ | | inspector: paper, orientation, custom size, title fields |
| Find | project-wide search, jump to hit | ✓ | | find & replace text ✗ (S) |

## PCB editor (pcbnew)

| Area | Feature | Status | Effort | Notes |
|---|---|---|---|---|
| Selection | single select, footprint / pad / track / via / zone | ✓ | | |
| | box select (window / crossing), shift-click, select all, select net copper (U) | ✓ | | phase 1; selection filter ✗ |
| Footprints | move, rotate, flip side; move / rotate a selection | ✓ | | rotation identical to pcbnew's (oracle test) |
| | lock / unlock (L), locked parts refuse moves | ✓ | | phase 1; align / distribute, arrays ✗ |
| | properties: numeric position / rotation, ref / value text edit | ✓ | | phase 1 |
| | copy / paste / duplicate, delete footprints | ✓ | | phase 1 |
| | change / update footprint from library | ◐ | M | via the schematic + Update PCB (replace in place); direct board-side swap ✗ |
| Routing | interactive router, 45° postures, layer change via | ✓ | | |
| | clearance from net classes / custom rules (.kicad_pro, .kicad_dru) | ✓ | | merge 1 (2026-10-25): KiCad pair semantics (max of both nets); dropped/unsupported rules refuse non-force edits |
| | track width / via size from net class, width presets | ✓ | | merge 1; server resolves defaults, one per-(net,layer) table feeds the preview |
| | drag track segment keeping 45° (D), drag via | ✓ | | merge 1; diagonals slide perpendicular; attached vias follow; direct via drag via move |
| | walkaround, then push-and-shove | ✓ | | merge 2 (2026-10-26): A* heap + closed set + corner smoothing; single-level guarded shove (locked/pad/via guards, force-proof cross-route check, byte-exact undo). Ceiling: no cascade. Deviations: bbox prefilter + spatial index ship only past the 16 ms pointer-move measurement; walkaround/shove UI e2e deferred (needs a maze fixture — branch covered by unit + server tests) |
| | differential pairs, length tuning / meanders | ✗ | L | |
| | arcs, teardrops, cleanup tracks & vias | ✗ | M | |
| | autorouter (freerouting) from the UI | ◐ | S | `kicad_autoroute.py` exists (v5) |
| Zones | render filled zones | ✓ | | |
| | draw / edit zone outlines, keep-out areas | ✓ | M | phase 5: add-zone/set-zone-outline, keep-out flags + router refusal on insert |
| | refill (B) | ✓ | S | barrier endpoint `/api/v1/pcb/refill` (.bak, no undo across, idempotent) |
| Board | Edge.Cuts outline drawing, graphics, text | ✓ | M | phase 5 ShapeTool; dimensions NOT drawn (KiCad deletes minimal nodes — cut, see phase5 design) |
| | board setup: stackup, layers, net classes editor | ✗ | M | |
| Checks | DRC (kicad-cli) with markers, ratsnest | ✓ | | |
| | live DRC while routing | ◐ | M | clearance preview only |
| Inspection | net highlight, track length | ✓ | | |
| | measure tool, grid origin, drill / place origin | ✓ | | ruler snaps to pads, vias, track ends and the outline; net inspector ✗ |
| Outputs | Gerbers, drill, position, BOM, 3D (kicad-cli) | ◐ | S | `kicad_fab.py` exists; no v6 UI |
| 3D | glTF view with models, missing-model stand-ins | ✓ | | |
| | 3D model offset / rotation / scale with live preview, auto-align | ✓ | | 3D view > Model…; saved into the footprint |
| Libraries | footprint browser / editor | ◐ | M / L | browser ✓ (phase 3: search, library, filters, preview); editor ✗ |

## Phases

Each phase ends merge-ready: commands in `view_commands.py` (validated,
undoable, agent-attributed), UI in both editors where it applies, oracle
tests against kicad-cli where one exists, and Playwright coverage.

1. **Editing core (both editors) — done 2026-10-25.** Box / shift
   multi-select, copy / paste / duplicate (also across files), mirror,
   rotate around the selection centre, properties panel editing (fields,
   ref rename incl. the instances block, flags, numeric footprint position
   and angle), lock, select a net's copper, delete any item kind. Generic
   `add-items` / `replace` ledger ops keep undo byte-exact. Fixed on the way:
   footprint rotation now writes pad / text angles exactly as pcbnew does.
   Oracles: kicad-cli netlist (moves / rotations / mirrors keep every
   connection, pastes add the right parts), pcbnew's Rotate / SetLocked.
2. **Schematic completeness — done 2026-10-25.** Drag keeps wires attached,
   junction maintenance, no-connect tool, global / hierarchical labels,
   power-port quick place, annotate, multi-unit parts, buses / entries, text
   and graphics tools, page settings. KiCad netlist / file-format oracles and
   Playwright cover the new commands and tools. Bus aliases and bus-member
   expansion remain intentionally open below hierarchy work.
3. **Schematic → board flow — done 2026-10-25.** Footprint browser over the
   KiCad libraries + the project's fp-lib-table (search, library, the
   symbol's ki_fp_filters and pin count, drawn preview), assignment from the
   schematic inspector or the Update PCB dialog's CvPcb table. Update PCB
   from Schematic (F8): kicad-cli's netlist is the schematic side; footprints
   are matched by symbol path, else reference, then added from the library
   (in a row below the board), replaced in place when the symbol names
   another one, updated (reference, value, every field, DNP / BOM, the
   path / sheetname / sheetfile link, pad nets, pin functions and types) or
   removed (not locked or board-only ones); tracks, vias and zones follow a
   renamed net; boards that still declare net codes get the new ones
   declared. One undo step, byte-exact. The board DRC now runs the
   schematic-parity check and offers the update. Cross-probing: a selection
   in one editor selects the same parts (or net) in the other. Oracles:
   `kicad-cli pcb drc --schematic-parity` is empty after an update on the
   sample, KiCad's demos (perturbed: footprints dropped, wrong nets, stale
   values, foreign footprints, swapped footprints, renamed labels) and an
   older KiCad 8 project. Fixed on the way: the board writer is now a port of
   KiCad's own formatter, so KiCad 9 / 10 boards round-trip byte for byte
   (long token lists wrap, (xy ...) runs stay on one line); before, any
   footprint an edit touched came back re-wrapped.
4. **Board rules and routing.** Net classes and custom rules feeding the
   router and live DRC, width / via presets, drag tracks keeping 45°,
   walkaround, then push-and-shove; differential pairs and length tuning
   after that. **Merge 1 (2026-10-25):** rules end to end + D-drag (rows
   58-60 above). BEHAVIOR CHANGE for API callers: add-track / add-via /
   drag-track now refuse (400) copper that violates the project's
   clearance rules (KiCad pair semantics: max of both nets) and refuse
   ALL non-force edits when a custom rule was dropped as unsupported;
   `force: true` is the documented override for user gestures.
   **Merge 2 (2026-10-26):** walkaround + single-level shove (row 61).
   All finish paths commit the displayed route; corner smoothing keeps
   45-degree postures; batches are all-or-nothing (dry-model
   pre-validation); shove refuses locked/pad/via-attached targets and
   never pushes copper into the new route (even with force).
5. **Board shapes.** Zones and keep-outs (draw / edit / refill via
   kicad-cli), Edge.Cuts outline, graphics, text, dimensions, board setup.
6. **Hierarchy and outputs.** Sheets with pins and cross-sheet
   connectivity, sheet navigator; fab outputs (Gerbers, drill, position,
   BOM), PDF / SVG plots and netlists from the UI.

Symbol and footprint editors live in the Library view (see the table above).

## Workspace (files, history, sharing)

| Feature | Status | Notes |
|---|---|---|
| Version history per file, user / AI | ✓ | every save is a version, last 50; preview read-only, restore as a new version |
| Git panel | ✓ | status, stage, commit, branches, merge, visual diff of a commit; conflicts in KiCad files are left to the user; no push / pull |
| Autosave and crash recovery | ✓ | drafts of unsaved editor work (sim deck, symbol, footprint); design files are saved with every command |
| Comments in the design | ✓ | schematic only; boards ✗ |
| Import part files | ✓ | zip, .kicad_sym, .kicad_mod, legacy .lib / .mod, 3D models; review before adding |
| Import other EDA designs | ◐ | EAGLE / Altium / EasyEDA through KiCad's importers; schematics only where kicad-cli can import them |
| Share a live session | ✓ | LAN, PIN / link / QR, roles view / comment / edit, follow; no TLS |
