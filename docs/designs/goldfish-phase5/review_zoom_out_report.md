# Zoom-Out Review — phase5-board-shapes.md (Mode: REVIEW)

Persona: Skeptical Architect (egm-zoom-out). Target: `docs/designs/phase5-board-shapes.md`
(all 168 lines), against `phase5-board-shapes-brief.md` (revised) and the six-lens
swarm record in `goldfish-phase5/`. Every code claim below was checked in the
working tree, not against the document's summary of the tree.

Verdict: the four-slice shape, the "no new model op kinds" call and the measured
rejection of pours are right. But S1 is aimed at code that already exists and
skips the three lines that actually make zones unselectable; the keep-out server
path has an obstacle shape it cannot handle; and S4 carries one invented
mechanism plus a third copy of an existing kicad-cli invocation. Nothing here
argues to drop a slice — the fixes are in the document.

## Findings

### [Blocker] S1 aims at code that already exists and omits the change that makes zones selectable

- **Scope:** §1 (L8-13), §2 S1 (L26-27), §5 S1 (L77-85), acceptance (L157).
- **Evidence:**
  - `web/src/pcb/render.ts:102` already loops `doc.graphics` and `:151` already
    loops `doc.texts`; `netloomcore/board/document.py:138` already ships both in the
    payload and `web/src/api/types.ts:331-332` already types them. The doc's
    "the client never reads `doc.graphics`/`doc.texts`, so anything drawn would
    be invisible" (L10-11) is false, and "draw ... graphics and texts from the
    payload" (L80-81) is work that is already done. L8 ("Graphics, Edge.Cuts,
    zones and text render") even says so before L10 contradicts it.
  - `web/src/pcb/scene.ts:8` already has `"zone"` in `PcbHitKind`, and
    `scene.ts:137-141` already hit-tests zone outlines and returns a zone hit.
    "`PcbHit` gains `zone`" (L78-79) is a no-op.
  - The real gap is `web/src/pcb/editor.ts:120` (`hit.kind !== "zone"` clears the
    selection), `:144` (`toggle()` returns for zones) and `:299` (click-select
    skips zones). `editor.ts:84-101 findHit()` has no zone/graphic/text case and
    `render.ts:501-512 flashBox()` only resolves footprint/track/via. No S1
    bullet mentions any of this, although the acceptance says "selectable".
- **Rationale:** as written, S1 leaves a zone hit that is immediately thrown
  away: `state.sel` stays empty, so delete, duplicate and move never see a zone.
  The acceptance criterion fails and the slice ships a half-dead feature while
  spending its description on renderer and hit-type work that exists. The
  correct S1 is smaller and different: draw zone outlines (keep-out fills are
  empty by definition), drop the three `kind !== "zone"` guards, add
  zone/graphic/text cases to `findHit`/`flashBox`, add them to
  `allItems`/`itemsInBox`, then the agent surface and `_geom`. Roughly 40 lines
  of TS plus the agent/model part, not a visibility rewrite.

### [Major] The keep-out server stack has no obstacle shape to insert

- **Scope:** §5 S3 (L98-109), goal 5 (L52-54).
- **Evidence:** `scripts/netloom/pcb_model.py:269-277` `obstacle_gap()` handles
  `segment` and `via` and falls through to `shape_distance_to_segment(pad_shape(obs), ...)`;
  `pad_shape()` (`pcb_model.py:214-234`) reads `at`/`size`/`shape`, so an outline
  dict raises `KeyError` on the first keep-out. `pcb_model.py:258` closes the
  polygon with `corners[(i + 1) % 4]` while iterating `range(len(corners))` — the
  wrong edge for any outline with more than four vertices. `pcb_model.py:289`
  skips same-net obstacles before `_route_check` ever sees them, and
  `view_commands.py:142-152` then applies the pair maximum; neither can express
  "absolute, every net".
- **Rationale:** the doc names `obstacles_from` as the insertion point and stops
  there. Three touch points are missing from the design: a polygon/keep-out
  branch in `obstacle_gap`, the `% 4` fix inside
  `shape_distance_to_segment`, and a `blocked` marker that bypasses the net
  equality and the pair clearance in `_route_check`. Each is a few lines, but
  together they are the slice's core invariant; leaving them implicit means the
  first keep-out either 500s or is silently ignored, which is the exact failure
  mode the phase exists to fix.

### [Major] Lifting `_EdgeGrid` is premature and imports a known-bad cache

- **Scope:** §5 S3 (L106-107), goal 5, Risks.
- **Evidence:** `netloomcore/board/connectivity.py:152-165` already returns the plain
  edge list for polygons with `len(poly) <= 64` and only builds a grid above
  that. Keep-out outlines are hand-drawn polygons — single-digit to low-double-
  digit vertices — so the grid path would never fire for the geometry this slice
  adds. `_GRIDS` (`connectivity.py:147`) is keyed by `id(poly)` and never
  evicted; reusing `_edges` in a long-lived server returns another polygon's
  edges after id reuse.
- **Rationale:** the swarm's own note says outlines are "small/static (cheap)",
  and the doc repeats it. Exporting the class buys nothing measurable and drags
  a process-lifetime cache keyed on object identity into `view_api_v1`. Cut the
  export; walking a 20-edge outline per check is noise next to the pad and track
  scans already in the same loop. If an outline ever exceeds 64 points, `_edges`
  already handles it — reuse, don't lift.

### [Major] Keep-out flags are read but never delivered to the client

- **Scope:** §5 S3 (L104), goal 4 (L50-52), Files (L123-131).
- **Evidence:** `netloomcore/board/load.py:315` collapses the five flags to
  `keepout: bool`; `netloomcore/board/document.py:124` forwards that bool; the
  client's `Zone` type (`web/src/api/types.ts:284`) is `keepout: boolean`. The
  file list includes `load.py` and `types.ts` but not `document.py`.
- **Rationale:** the inspector's keep-out flag matrix (L108) has no source of
  truth in the payload — it would render defaults and then overwrite the real
  flags on save, which is worse than not showing them. Add `document.py` to the
  slice (and say the payload shape: five booleans per zone). This is one of the
  "missing change that ships a dead UI" cases, not a detail.

### [Major] Refill would become the third copy of the same kicad-cli DRC call

- **Scope:** §5 S4 (L111-117).
- **Evidence:** `scripts/netloom/kicad_drc.py:58-59,76-77` already owns
  `--refill-zones`; `scripts/netloom/view_api_v1.py:361-380 run_check()` already
  builds `pcb drc --format json --severity-all -o ...` and parses the report
  without trusting the exit code — which is exactly the rule the doc states at
  L117. The only new pieces in S4 are `--save-board`, the fills counts and the
  version string.
- **Rationale:** the design describes a fresh command construction and a fresh
  JSON parse inside a new endpoint, and names neither existing site. That is how
  the CLI and the UI drift (the reason L117 insists on JSON parsing at all).
  Extend `run_check(..., refill=True)` to add `--save-board`, return
  `fills_before/after` and `kicad_cli_version` beside `violations`, and keep
  `kicad_drc.py`'s argument builder and this one in step. The endpoint can stay
  dedicated; the invocation must not be duplicated.

### [Major] "Ledger closed for the file" is not a file-scoped thing

- **Scope:** §5 S4 (L114-116), Risks (L149).
- **Evidence:** `scripts/netloom/edit_session.py:68` puts the ledger at
  `.netloom-workflow/edit-undo.jsonl` per *project*, shared with `sch_model`
  (`sch_model.py:35-37`). Entries carry `target=os.path.basename(self.path)`
  (`edit_session.py:322-327`) and undo/redo filter with `accept_entry`
  (`:329-356`).
- **Rationale:** "ledger closed for the file (new session)" reads as a truncate;
  a truncate silently kills undo for the schematic and every sibling board in
  the project. Say "drop entries whose `target` is this basename" (or move the
  ledger per file) and spell the order: new session id → `backup_once` →
  kicad-cli → ledger drop. `backup_once` copies only once per
  (session, board) (`edit_session.py:46-65`), so a mid-session refill in the
  wrong order leaves the `.bak` at session start rather than at pre-refill
  bytes — and that `.bak` is the only recovery path this barrier has.

### [Major] The stale-fill hash is an invented mechanism that cannot work

- **Scope:** §5 S4 (L119-121), Risks (L152).
- **Evidence:** the zone payload has an outline and fills and nothing else —
  no refill timestamp, no previous hash (`netloomcore/board/document.py:123-127`).
  A fill is inset from the outline by clearance and thermal gap (the doc's own
  §1, L15-18, says the filler carves a channel), so the fill bbox and the
  outline bbox never coincide; a hash of one can never equal a hash of the
  other, and a `stale` flag computed that way is always true. The acceptance
  checklist (L157-168) does not mention staleness, and KiCad's DRC already
  reports a stale fill — the doc says so at L17-18.
- **Rationale:** this is a speculative mechanism for a state the app does not
  track, computed from two geometries that are different by construction. Cut
  it. The DRC button is the warning; if a hint is ever wanted, record the last
  refill time in the refill response (which this slice already computes) and
  compare file mtimes — later, when someone asks.

## Nits

- **[Nit] `add-graphic {kind, points|rect, ...}` only fits line and rect.**
  `gr_arc` needs start/mid/end and `gr_circle` needs center/rim; the loader
  reloads arcs as `t: "poly"` (`netloomcore/board/load.py:159-163`,
  `web/src/api/types.ts:201` has no arc kind), so the UI and the template must
  agree on the control points or hit-testing differs before and after reload.
  Say what `points` means per kind.
- **[Nit] S2 does not depend on S1.** Graphics and texts already render
  (`render.ts:102,151`); only S3's zone outlines need S1 first. Ordering S1
  first is fine, but the doc should not claim a dependency that isn't there —
  it makes S1 look like a gate when it is a small independent merge.
- **[Nit] "Model cache invalidated" is free.** `_model()` compares
  `_saved_text` with the file and reloads when it changed
  (`view_commands.py:168-180`); the refill endpoint gets this by not touching
  `_MODELS`. Don't list it as work, or someone will add a second invalidation
  path that races the first.
- **[Nit] Don't fatten `PcbHit` with three optional members.** `kind` + `uuid`
  already identify the item, `flashBox(scene, uuid)` already resolves by uuid
  (`render.ts:501-512`), and a zone hit already exists. Add zone/graphic/text
  cases to the lookup instead of copying payload into the hit.
- **[Nit] The text tool is the weakest UI in the phase.** `add-text` as a
  command (which the agent needs anyway) covers silkscreen labels;
  toolbar + inspector editing for text is polish on a shape nobody draws twice.
  The previous zoom-out said the same; the design re-added the tool without a
  reason.
- **[Nit] Zone vertex dragging is a new drag mode for a rare action.**
  Delete + redraw already covers an outline mistake, and `edit-zone` covers net
  and flags. If it stays, say which existing drag machinery it reuses
  (`trackDrag`/`st.translate`), otherwise it is a second editor mode.
- **[Nit] Keep-out enforcement has two axes, and the doc mixes them.**
  "Per-type flags" (item kinds: tracks, vias, pads, pours, footprints) and
  "every net" are different rules. State it as: block item kind K when K's flag
  is `not_allowed`, for every net including 0/"". Otherwise an implementer will
  block tracks for a keep-out whose `tracks` flag is allowed.
- **[Nit] `gr_poly` is missing from `add-graphic`.** The reader handles it
  (`load.py:164-167`), `ITEM_HEADS` accepts it (`pcb_model.py:44-45`) and it is
  the one-node way to draw a free-form Edge.Cuts outline; a chain of `gr_line`
  nodes is the same edge in six items. Listing line/rect/arc/circle and
  stopping is arbitrary.

## Direct answers

- **Is S1 the smallest correct visibility fix?** No — it is the right *size*
  aimed at the wrong target. Zone hit-testing and graphic/text rendering
  already exist; the missing pieces are zone outlines, the three editor guards,
  `findHit`/`flashBox` and the item lists. That is a smaller S1 than the one
  written, and the one written does not meet its own acceptance.
- **Does S2 need no new op kinds?** Correct. `add-items` takes exact node text,
  `replace` swaps text with the same head/uuid and `delete` needs only a uuid
  (`pcb_model.py:837-873`); `ITEM_HEADS` already contains `gr_*`, `gr_text` and
  `zone` (`pcb_model.py:44-45`). The new work is commands, templates and UI —
  not ledger vocabulary. The `points` contract is the one thing to fix.
- **Is the keep-out-only clearance split right, and is its cost acceptable?**
  Yes to the split (measured: pours yield on refill, DRC clean across a pour).
  Cost is trivial: hand-drawn outlines are a handful of edges, so the plain
  edge walk is enough and `_EdgeGrid` is unnecessary. Add the polygon branch
  and the `% 4` fix or the cost is a 500, not a slowdown.
- **Is the refill barrier over- or under-specified?** Right shape (endpoint, not
  `apply()`), under-specified on `.bak` ordering and ledger scope, over-
  specified on cache invalidation (free) and wrong on the stale hash (cut it).
- **Premature vs. missing.** Premature: three `PcbHit` members, the `_EdgeGrid`
  export, the stale flag, the text tool, zone vertex dragging. Missing: the
  editor selection guards, the five flags in `document.py`, the polygon branch
  and `% 4` fix in `obstacle_gap`/`shape_distance_to_segment`, and the real
  ledger semantics. The first list costs lines; the second ships dead features.
