Status: resolved

# Goldfish Annotated Review Report (phase 5)

**Target:** `docs/designs/phase5-board-shapes.md`
**Sources:** Stages 5-7 + swarm (goldfish-phase5/)

## Prioritized Findings & AI Suggestions

### 1. "No new op kinds" is false; use purpose-built model methods [egm-design B2, egm-comprehension B1] — High
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** S2/S3: new command ops `add-graphic`, `add-text`,
  `add-zone`, backed by `PcbModel.add_graphic/add_text/add_zone` methods
  that build nodes (pattern: `segment_node`/`via_node`: stroke/fill/uuid
  child order, arc params, text angle inside `at`). Deletion stays the
  existing generic `delete`; edits = delete+add in one ledger step
  (same as paste). Drop all references to `add-items`/`replace` as
  user-facing surfaces.

### 2. S1: aim at the selection gap, not the rendering [egm-zoom-out B1, egm-design B1, egm-structural M] — High
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** S1 = the four `editor.ts` guards (120/144/299/131
  kind inference) + `findHit`/`flashBox` + `allItems`/`itemsInBox` cases
  for zones/graphics/texts, plus agent visibility (`MODEL_EDIT_OPS` is
  keyed kind→op; add the three kinds' ops; extend `GET /model-items`).
  Rendering of graphics/texts already works — say so in §1 (fix the
  L8-9 vs L10-11 contradiction: they render, they are not selectable).

### 3. Refill barrier on correct primitives [egm-design B3, egm-comprehension B4] — High
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** S4: endpoint under `_LOCK`; unconditional `.bak`
  copy (`shutil.copyfile`, never `backup_once`); run `kicad-cli pcb drc
  --refill-zones --save-board --format json`; parse the report; then
  DELETE ledger entries whose `target == basename` (the ledger is
  project-wide — a truncate would kill sibling/schematic undo); bump a
  session epoch so stale undo calls refuse; invalidate the model cache;
  response `{fills_before, fills_after, kicad_cli_version, drc}`.
  Delete the "new session closes it" claim.

### 4. Keep-out promise scoped [egm-design B4, egm-comprehension B3] — High
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** goal 5 becomes: "new track/via insertion (`add-track`,
  `add-via`, `drag-track`) refuses copper inside a keep-out whose flags
  disallow it; `via_collisions` must pass the via identity so per-type
  flags apply; `segment_collisions` checks keep-outs before the same-net
  skip when the flag is copperpour-independent; force bypasses as
  documented; kicad-cli DRC (`items_not_allowed`) remains the authority
  for everything we do not model."

### 5. Fixture first; split S3 [egm-design, egm-structural B3] — High
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** add **S0 fixture**: build `samples/rc_led_zone/`
  with the exact commands (`kicad-cli pcb drc --refill-zones
  --save-board`) and one keep-out; both S2's DRC oracle and S3's pour
  oracle depend on it. Split S3 into S3a (headless: node template,
  keep-out flags through `load.py`→`document.py`, clearance) and S3b (UI:
  zone/keep-out tools, inspector).

### 6. Terminology + measurable acceptance [egm-style B1-B3, egm-structural] — High
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** add a Terminology section: **zone fill** (the copper
  geometry), **zone** (the object), **keep-out** (net-less zone with
  per-rule flags, no fill), **copperpour flag**, **barrier** (no undo
  across the operation), **the three obstacle consumers** (name them:
  `scene.ts _clearanceScan`, `view_commands._route_check`,
  `pcb_edit.py`). Rewrite all 8 acceptance boxes with metrics: fills
  count for "pour survives"; `save2 == save1` for idempotence; replace
  (not add) the Edge.Cuts outline; keep-out refusal returns the exact
  error text.

### 7. Parity rows named exactly [egm-structural M] — Medium
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** name `docs/design/netloom-v6-parity.md`; rows: 66
  (zone draw/edit), 67 (refill), 68 graphics+text (dimensions cut — tick
  with a note), 50 already ticks zone selection (leave); row 69 stays ✗
  (contains the cut net-class editor).

### 8. File list truthful [egm-structural B2, egm-style M] — Medium
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** add `netloomcore/board/document.py`,
  `scripts/netloom/agent_core.py`, `scripts/netloom/edit_session.py`,
  `web/src/api/client.ts`, `docs/design/netloom-v6-parity.md`; correct the
  estimate to ~18 files (drop "~12 files").

### 9. Stage-6/5 minor mechanics [mixed] — Medium
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** stale-fill bbox hash → deleted (DRC reports stale
  fills; the warning is "run refill after editing zones" in the UI);
  `_EdgeGrid` lift → deleted (keep-out outlines are small; add an
  index only if a board with many outlines measures slow); `PcbHit`
  members stay but name the required fields (zone/graphic/text + kind
  inference); server keep-out geometry bugs (polygon branch in
  `obstacle_gap`, `% 4` wrap, via identity) become explicit S3a steps.

## Summary
- PROPOSE FIX: 9
- CONTEST: 0
