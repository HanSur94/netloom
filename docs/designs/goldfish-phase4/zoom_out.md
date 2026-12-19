# Zoom-Out Review — Phase 4 "Board rules and routing" (Mode: BRAINSTORM)

Persona: Skeptical Architect. Audit targets: YAGNI, reuse, altitude of
walkaround/shove, duplication of KiCad/kicad-cli, premature scope. The
concept is right in its core bet; the risks are drift and slice size, not
direction. No blockers.

## Confirmed sound (no finding)

- **Single-level shove + walkaround is the right altitude.** Cascade
  push-and-shove is the parity doc's hardest L item (line 61-62: "hardest
  item; walkaround first") and KiCad's own cascade behavior is an
  edge-case swamp. Explicit single-level ceiling + `force: true` escape is
  what pcbnew users actually need for everyday edits. Do not upgrade this
  phase to cascade.
- **Diff pairs / length tuning cut: correct call.** L effort each, not
  everyday design work; parity doc defers them. Nothing in the brief
  depends on them.
- **The rules resolver itself is justified, not re-implementation for its
  own sake.** kicad-cli exposes no netclass/custom-rule query, so reading
  `.kicad_pro` / `.kicad_dru` locally is the only way to get per-gesture
  previews. `_route_check` as a subset with kicad-cli DRC staying the
  authority matches the project's "validated server-side first" rule.
- **No duplication found with existing routing code.** `kicad_tools.py`
  (pcbnew `cleanup_dangling` touching logic) and the freerouting autoroute
  wrapper are different concerns from interactive routing; `pcb_model.
  obstacles_from` / `segment_collisions` are correctly reused, not
  reinvented. `walk.ts` is 93 lines with a ponytail ceiling comment —
  proportionate.
- **Phase 4 is the right scope NOW.** It gates the only remaining
  everyday-routing gap on files pcbnew also edits.

## Findings

### [Major] D-drag semantics implemented twice, ignoring the codebase's server dry-run pattern

- **Evidence:** `connectedDrag()` in `web/src/pcb/editor.ts` (TS, ~40
  lines) independently recomputes which neighbour segments/vias follow a
  dragged track; `_drag_track()` in `scripts/netloom/view_commands.py`
  (Python, ~60 lines) implements the same rule again. The codebase
  already has the answer: `POST /api/v1/sch/preview-move` ("wires /
  junctions a drag would leave", view_api_v1.py docstring) built on
  `m.dry()` (view_commands.py:182), and parity doc line 18 documents
  "preview = server dry run" as the established pattern.
- **Rationale:** Two copies of one geometry rule in two languages will
  drift; the client preview will promise moves the server computes
  differently, and every future change (vias at segment ends, 45°-only
  posture) must be made twice. This is re-invention of an in-repo
  mechanism, the exact thing the persona exists to catch. Reuse the
  dry-run endpoint (or send the client's moved-end set as data and have
  the server validate it) so the rule lives in one place.

### [Major] Custom-rule resolver silently diverges from KiCad semantics

- **Evidence:** `board_rules.py` `_dru_rules()` silently drops rules it
  cannot parse and constraints outside its four kinds; resolution is
  "last matching rule wins per constraint", explicitly not KiCad's
  specificity ladder (module docstring ponytail note); no regex (`~`)
  conditions, no `A.NetCode`. The brief itself lists "net CODES vs names
  in clearance checks" as a known corner.
- **Rationale:** A partial re-implementation of KiCad's rule language is
  unavoidable for live preview, but it must degrade visibly, never
  silently. As written, a real board with one exotic rule gets a preview
  that disagrees with kicad-cli DRC with no warning — the editor either
  lets users route violations or refuses legal copper. Oracle tests catch
  this only at test time, not at route time. Cheap fix: when the
  `.kicad_dru` surface is exceeded, set an `unsupported: n` / `approx:
  true` flag in the `rules` payload and have the UI label the preview
  "approximate — DRC authoritative".

### [Major] "ONE merge-ready slice" bundles the L-size shove item into an already-red mid-flight diff

- **Evidence:** +458/-40 uncommitted; 6 red tests; and the crash itself —
  `view_api_v1.py:168` calls `board_rules.attach(root, doc)` but the file
  never imports `board_rules` (view_commands' own import does not leak
  into its namespace), a NameError on every GET `/api/v1/pcb`. That a
  single GET would have caught this means the WIP has not been smoke-run
  at all. The brief then plans to add walkaround/shove and oracles to
  this same slice before merging.
- **Rationale:** Stacking the hardest item onto a diff that has never
  served a request is how phases ship broken or not at all. Split: slice
  1 = crash fix + red tests + rules end-to-end + D-drag + presets (the M
  scope), land it green; slice 2 = walkaround + single-level shove with
  its own oracle/Playwright coverage. The staging order in the brief is
  correct; the merge boundary is wrong.

### [Nit] Walkaround output is raw 8-direction grid staircases

- **Evidence:** `editor.ts` RouteTool: `live = detour` replaces the
  posture path wholesale with the A* grid path (`walk.ts`, 0.25 mm grid).
- **Rationale:** pcbnew's walkaround yields clean 45° postures; a raw
  grid staircase is visibly worse but functionally fine for a first pass
  (the ponytail ceiling comment already flags the upgrade path). Note it
  as a known ceiling, don't build smoothing now.

### [Nit] Via-drill preset exceeds the parity row

- **Evidence:** `pcbWorkspace.ts` wires `pcb-via-drill` +
  `viaDrillOverride`; parity doc line 59 is "track width / via size from
  net class, width presets".
- **Rationale:** Drill derives from via size in KiCad's preset model.
  Drop the third override; add drill presets with the board-setup UI in
  phase 5 if ever.

## Bottom line

Proceed with phase 4, but (1) route the D-drag preview through the
existing server dry-run pattern instead of a second client-side
implementation, (2) make custom-rule coverage gaps visible in the UI, and
(3) land crash-fix + rules + drag as merge one before growing the diff
with walkaround/shove.
