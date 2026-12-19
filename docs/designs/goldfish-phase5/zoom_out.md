# Zoom-Out Review — Phase 5 "Board shapes" (Mode: BRAINSTORM)

Persona: Skeptical Architect. Audit: YAGNI, reuse, whether the router check
earns its keep, and whether the phase is the smallest one that lets a user
define a board and pour a plane. All claims below were checked against the
code, not against the brief's own summary of the code.

Short version: the command seam is right and mostly already built; the
phase is too big in three places (dimensions, a read-only stackup panel,
inspector editing) and too thin in one place (no agent path at all). Refill
is the only genuinely new write path and it is bundled with the least
risky work instead of staged on its own.

## Findings

### [Blocker] The agent cannot use any of this — the command vocabulary is a second, stale list

- **Evidence:** `agent_core.py:44` imports `netloom`; its tool list is
  derived from `netloom.MODEL_EDIT_OPS` (`agent_core.py:132-139`), and
  `_edit()` (`agent_core.py:290-305`) goes through
  `ev.model_edit_request` / `ev.model_edit_apply`. `netloom.py:1703-1716`
  offers the PCB agent exactly `move-items`, `move-track-endpoint`,
  `delete-items`, `add-track`, `add-via`, `undo`, `redo` — no zone, no
  graphic, no text, no refill. Separately, `model.list-items` returns
  `PcbModel.items()` (`view_api_v1.py:261-271`), which is
  `{nets, segments, vias, pads}` (`pcb_model.py:665-681`) — zone and
  graphic uuids are invisible to the agent even though
  `ITEM_HEADS` (`pcb_model.py:44-45`) accepts them.
- **Rationale:** this repo is an *agent* tool. Phase 5 as written is a
  browser drawing feature: new ops land in `view_commands.apply`, and the
  in-app agent (`view_chat` → `agent_core`) still cannot add a zone, set
  an outline, or refill — and if it did, `list-items` would not show the
  result, so it could not verify its own edit. Decide explicitly this
  phase: (a) add `zones` (and a graphics summary) to `items()` — you need
  that anyway for the server clearance gate, it is one change serving
  three consumers; (b) either route the agent's PCB ops through
  `view_commands.apply` or write the gap down as a follow-up. Do not ship
  it silent.

### [Major] Zone-aware clearance is not "the same check with polygons in it"

- **Evidence:** server: `_route_check` (`view_commands.py:102`) builds
  `obstacles_from(items)` (`pcb_model.py:1244-1258`, segments/vias/pads
  only), and `obstacle_gap`'s fall-through branch assumes a pad
  (`pad_shape(obs)`, `pcb_model.py:269-277`), so a naive zone obstacle
  raises or is silently skipped. The polygon path that would serve fills
  hardcodes four corners: `corners[(i + 1) % 4]` in
  `shape_distance_to_segment` (`pcb_model.py:258`) — wrong for any fill
  with >4 vertices, i.e. every real fill. Client: `_clearanceScan`
  (`scene.ts:224-260`) scans pads/tracks/vias only, though the payload
  already carries `zones[].fills` per layer
  (`netloomcore/board/document.py:119-127`). And the hit type has no zone
  member, so pair-clearance falls back to the target net's own value at
  `editor.ts:574` (`hit?.track?.net ?? hit?.via?.net`) and the shove loop
  skips zone hits at `editor.ts:598` (`if (!hit?.track) continue`) — the
  latter is correct (a pour is immovable) but only by accident.
- **Rationale:** the brief sells this as "both clearance stacks learn
  zones"; the honest bill is: `items()` exposes zones, `obstacles_from`
  emits fill polygons, `obstacle_gap` learns a polygon kind (and the `% 4`
  bug gets fixed), the client hit type gains a fixed-obstacle member so
  pair clearance resolves against the zone's net, plus a bbox prefilter
  (fills are thousands of vertices and `clearance()` runs per pointer
  move; the parity doc's own rule is "spatial index only after a 16 ms
  measurement" — prefilter now, measure, index later). None of it is
  large, but it is a merge of its own, not a rider on zone drawing.

### [Major] Refill reinvents a kicad-cli path that already exists, and cites the wrong precedent

- **Evidence:** `kicad_drc.py:58-59,76-77` already owns
  `--refill-zones` (missing only `--save-board`);
  `view_api_v1.run_check` (`view_api_v1.py:361-370`) already shells
  `kicad-cli pcb drc` and is wired to a toolbar button
  (`web/src/app/pcbWorkspace.ts:54`, `api/client.ts:149`,
  `view_api_v1.py:755`). The brief points at `kicad_fab.py` as the
  shell-out precedent, but that script is Gerber/drill/position export —
  the DRC path is the one that matters. The brief's command text also
  drops the subcommand (`kicad-cli --refill-zones --save-board`), which
  is not a thing.
- **Rationale:** refill is two flags on an existing invocation plus one
  parameter on an existing endpoint (`run_check(..., refill=True)` or a
  thin `POST /api/v1/pcb/refill` that calls it), not a new action, not a
  new toolbar concept, and not a new DRC-clean oracle — the endpoint
  already returns violations, which is exactly the report the user wants
  after a refill. Keep `kicad_drc.py` and the endpoint in step so the CLI
  and the UI cannot diverge.

### [Major] Refill's write contract is undefined — it is the only write that bypasses the ledger

- **Evidence:** every current mutation goes through `pcb_model.edit`
  (`add-items` / `replace` / `delete`, `pcb_model.py:837-890`) with
  `backup_once` (`edit_session.py:46-65`) and the undo journal.
  `kicad-cli --save-board` rewrites the whole `.kicad_pcb` outside that
  path; the model only notices because `_model` re-reads the file text
  (`view_commands.py:168-180`). `backup_once` is one `.bak` per session,
  taken before the *first* edit — if refill runs first, the pre-refill
  bytes are never kept.
- **Rationale:** state it plainly or it will bite: refill is not
  undoable, it regenerates derived copper (fills), it must take its own
  pre-refill copy, and it must force a doc refresh for every connected
  client (rev/sse). Also: undo of a delete restores a zone node without
  its fills, so "undo, then refill" is a normal, expected sequence —
  write it in the docs so nobody files it as a bug.

### [Major] The staging contradicts itself, and refill should not ride with zone drawing

- **Evidence:** decision 3 says "zone clearance ships in the same merge as
  zone drawing"; decision 4 gives the merge order "(a) graphics/outline,
  (b) zones + refill, (c) zone-aware clearance". Both cannot be true.
- **Rationale:** pick the second. Zone draw/edit/delete is pure node work
  on paths that already exist (`add_items`, `replace_items`,
  `delete_items`) and keep-outs enforce with no fill at all; refill is the
  only external-tool write and the only place where a vendor binary
  rewrites the user's file — it deserves its own merge and its own tests.
  Zone-aware clearance is third, and the phase is shippable after (b) with
  an honest line in the tool's own status: "pours are DRC-checked, not
  route-checked yet". That is weaker than the brief promises and stronger
  than shipping an untested polygon gate.

### [Major] Dimensions are YAGNI — cut them from phase 5

- **Evidence:** `netloomcore/board/load.py` has no `dimension` branch at all
  (`:363-366` handles `gr_text`/`gr_text_box`, `:367-370` handles other
  `gr_*`; a `(dimension ...)` node is dropped), `render.ts` has no
  dimension primitive, and `scene.ts` has no hit test for one. Yet
  `ITEM_HEADS` (`pcb_model.py:44-45`) accepts `dimension`, so `add-items`
  would happily write a node the app cannot draw, select, or ghost-diff.
- **Rationale:** dimensions are documentation-only geometry (no
  manufacturing effect) and cost a full vertical slice: reader,
  renderer, hit test, writer, inspector, validation. A user who wants a
  dimension opens pcbnew. If the user insists, it is the *last* item in
  the phase, after refill and clearance, never before them. Same test for
  `add-pcb-text`: the reader and renderer already exist
  (`load.py:363`, `render.ts:151`), so a text command is cheap — but a
  text *tool* with an inspector is not, and nothing in "define a board,
  pour a plane" needs it.

### [Major] "Board setup: read-only stackup/layers display" is invented scope

- **Evidence:** the parity row is "board setup: stackup, layers, net
  classes editor ✗ M" (`docs/design/netloom-v6-parity.md`, Board section) and
  the brief already cuts the editing half. Layers are already in the
  document payload and the layers panel
  (`netloomcore/board/document.py:128-133`, `render.ts:85-108`). Nothing
  parses `(setup (stackup ...))`.
- **Rationale:** a read-only stackup panel is a parser plus a table with
  zero actions — a parity checkbox, not a user need. It cannot even be
  *used* to change anything, which is the only reason stackups matter.
  Cut it; leave the row ✗ with "editing out of scope, view in pcbnew".

### [Major] Keep-outs will be drawn but not enforced — say so, or the "decorative" argument applies to you

- **Evidence:** the clearance goal covers filled zones only. A keep-out
  has no `filled_polygon`; it is a `(keepout ...)` child on the zone node
  (`netloomcore/board/load.py:301-313` sets `keepout`), and the one existing
  fill consumer explicitly skips it
  (`netloomcore/board/connectivity.py:97-98`, `if z["net"] and not
  z["keepout"]`).
- **Rationale:** the brief's own words are "a pour the router ignores is
  a bug, not a feature". A keep-out the router ignores is the same class
  of surprise: the user draws a no-track area and the router happily
  routes through it, DRC then errors. Enforcement needs the keepout's
  allowed-item flags (`tracks/vias/pads/copperpour not_allowed`), which is
  real work. Two honest exits: (a) declare keep-out enforcement DRC-only
  in phase 5, in the UI copy and the docs; or (b) treat the outline as a
  hard obstacle when `tracks not_allowed` — cheap for tracks, but then
  the conservative-outline problem appears (you block the region, not the
  copper). Pick one in the brief; do not leave it implied.

### [Major] `edit-zone` will silently delete the pour if it rebuilds the node

- **Evidence:** the fill lives inside the zone node as `filled_polygon`
  children (`load.py:307-310`), and `replace_items` swaps the whole node
  text (`pcb_model.py:857-873`, "replacement must keep the item's kind and
  uuid" — nothing about children). A zone rebuilt from outline points
  loses its fills.
- **Rationale:** the zone would still render as an outline and still look
  like a zone, but the copper is gone and only a refill brings it back.
  Either `edit-zone` carries the existing `filled_polygon` children into
  the replacement (correct, a few lines) or it forces a refill as part of
  the same batch (honest, but needs refill to ship first — an argument for
  the staging above). Do not ship the silent version.

## Nits

- **[Nit] No zoned fixture exists.** `grep -r "(zone " samples demos tests`
  finds nothing; no committed board has a zone, let alone fills. "Refill
  DRC-clean on a zoned fixture" therefore starts from zero, and a
  committed fill geometry is kicad-cli-version-dependent. Generate the
  fills in-test with the same binary and skip when kicad-cli is absent
  (the suite already shells it in `test_pcb_edit.py`).
- **[Nit] Don't copy `_EdgeGrid`'s cache.** `netloomcore/board/connectivity.py:113-165`
  is the right precedent for fill geometry (edges bucketed on a 2 mm grid,
  fills treated as copper, small polygons scanned directly) — lift the
  idea for the server gate. Its `_GRIDS` is keyed by `id(poly)`, never
  evicted, and collides after GC; do not carry that into a long-lived
  server.
- **[Nit] Keep-out is a flag, not a feature.** The brief lists "zone
  outlines, keep-out areas" as two things; it is one node with a
  `(keepout ...)` child and a boolean in the UI. One code path, one toggle.
- **[Nit] `add-graphic` should include `gr_poly`.** The reader already
  handles it (`load.py:164-166`) and `ITEM_HEADS` accepts it
  (`pcb_model.py:44-45`); a polygon is the natural output of "draw a
  shape". Listing line/rect/arc/circle and stopping there is arbitrary.
- **[Nit] The UI is where the phase balloons, not the commands.** Four new
  tools plus inspector editing for six kinds (`pcbWorkspace.ts:226-330`)
  is the real cost; the command layer is a node builder over
  `add_items`/`replace_items`. Defer inspector editing for the new kinds —
  `move-items`, `set-zone-net` (`pcb_model.py:948-967`) and `delete`
  already cover position, net and removal. The zone tool is the only
  genuinely new gesture; `add-pcb-text` can ship as a command with no
  tool.

## The smallest correct phase 5

Keep: `set-outline` (a closed Edge.Cuts shape — the samples all use one
`gr_rect`, and `gen_samples.py:312-318` is the existing precedent),
`add-graphic` for the already-read shapes, `add-zone`/`edit-zone`/
`delete-zone` as thin wrappers over `add-items`/`replace_items`/
`delete_items`, refill as flags on the existing DRC path, and the server
`_route_check` zone obstacle (with the polygon fix and a bbox prefilter).

Cut or defer: dimensions, the read-only stackup panel, the text/dimension
tools, inspector editing for the new kinds, and keep-out *enforcement*
(declare it DRC-only). Keep `gr_arc`/`gr_circle` — rounded corners are a
real board need and both are already parsed and rendered, so they cost a
node builder, not a feature.

One caveat on "define a board": if the cheapest usable board is a
rectangle, ship `outline: {rect}` first and add free-form outlines after
refill lands. A polygon outline tool plus a polygon zone tool plus vertex
editing is three gestures; "rect outline + full-board GND pour" is one,
and it is what most boards in this project's samples actually are.

## Answers to the raised questions

- **Anything left YAGNI?** Dimensions and the stackup panel outright; the
  text/dimension tools and inspector editing deferred. Not YAGNI:
  `gr_arc`/`gr_circle` (already parsed/rendered), keep-outs (a toggle on
  an existing node).
- **Refill separate from zone drawing?** Separate merge, same phase. Zone
  drawing needs none of the external write; refill is the only place a
  vendor binary rewrites the user's file.
- **Is the router check redundant with kicad-cli DRC?** Not redundant —
  DRC is post-hoc, and a committed short is a corrupted board state — but
  it is a quality gate, not the authority. Server gate: yes. Client
  preview: yes, cheap because the fills are already in the doc payload.
  Keep-out enforcement: no, DRC only (say it out loud).
- **Reinvents existing utilities?** Yes, in two places: refill (extend
  `kicad_drc.py --refill-zones` and `view_api_v1.run_check`, do not add a
  third kicad-cli call site; `kicad_fab.py` is the wrong precedent) and the
  zone write path (use `add_items`/`replace_items`/`delete_items`; they
  exist). `kicad_autoroute.py` is unrelated (freerouting wrapper) and the
  netloomcore board reader is the *source* of the fill polygons, not a thing
  to duplicate — `connectivity.py` already consumes them.
