Status: resolved

# Goldfish Annotated Review Report (merge 2)

**Target:** `docs/designs/phase4-board-rules-routing.md` lines 259-293
**Sources:** review_zoom_out_report (S5), review_comprehension_report (S6), review_critic_report (S7)

## Prioritized Findings & AI Suggestions

### 1. Committing the detour drops the anchor [egm-design] — High
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** item 1 gains: after string-pulling, re-anchor the
  first/last waypoint to the clicked pad/via point when within one grid
  step (scene.anchor precedent); server keeps clearance-only authority —
  the re-anchor is client-side.

### 2. String-pulling unspecified / cannot enforce 45° [egm-design, egm-style] — High
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** replace the phrase with a concrete procedure owned by
  walk.ts: iterate waypoints; try to skip W[i+1] when the chord
  W[i]..W[i+2] is axis- or 45-aligned AND passes the existing `blocked`
  closure; otherwise keep W[i+1]; output stays within posture()'s
  axis/45 constraints. Name it "corner smoothing", no new machinery.

### 3. All-or-nothing at the wrong layer [egm-design] — High
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** item 3/5: server pre-validates the whole command
  batch in a throwaway dry model (`EditModel.dry`, `preview_move`
  precedent) before the real apply; `apply()` rejects the batch with one
  400 when any command fails the dry run. No rollback-via-undo, no
  two-pass on the live model.

### 4. Moved-vs-new-route cross-check dropped [egm-design] — High
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** item 2: after the shove position is computed, the
  server compares the shoved track's final segment against the new
  route's segments with the pair clearance (one comparison since
  `len(shove) <= 1`); violation refuses the whole command.

### 5. `_drag_track` primitive extraction + force policy [egm-design] — High
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** item 2: extract the neighbour-following move into a
  helper `_shove_segment(model, uuid, dx, dy)` WITHOUT force semantics;
  shove ignores `force: true` for its own target guards (locked /
  pad-attached / via-attached refuse regardless of the caller's force
  flag) — force governs the ROUTE clearance check only.

### 6. 2x detour cost cap should not exist [egm-design, S5, S6] — Medium
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** delete the cap; the 40k-node bound is the only
  ceiling, consent click gates absurd detours.

### 7. Edge.Cuts clamp → magnitude clamp [S5] — Medium
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** item 2: replace with "shove dx/dy bounded by the
  existing `_num` range tightened to ±25 mm" (one-line change at the
  existing bound, no outline machinery).

### 8. Consent clause absent [S5, S6, structural] — Medium
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** item 3 states: a route commit never moves other
  nets' copper unless the commit follows the flagged "shoved a <net>
  track aside — click to commit" state.

### 9. Supersession pointer covers only §8 [structural] — Medium
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** add the same pointer to §6 "What changes (merge 2)"
  (items 10-13).

### 10. Finish-path list wrong [structural, S6] — Medium
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** item 1 enumerates the real paths: click commits
  posture() legs (fix to commit this.live), Enter commits this.live,
  dblclick commits this.live, anchor-finish commits this.live, V inserts
  a via (not a finish path).

### 11. Grid single owner [S5, S6, structural] — Medium
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** item 4: walk.ts imports GRID from one module (or
  editor.ts exports it); the duplicate constant is deleted while walk.ts
  is rewritten.

### 12. Terminology + test-file naming [egm-style] — Low
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** Terminology section gains: posture (the 45/90 leg
  policy of the route), corner smoothing (finding 2), shove latch (the
  per-gesture shove state, recomputed per pointer move). Item 5 names
  test files: tests/test_routing_commands.py (shove oracle, guard
  refusals), tests/test_drc_oracle.py (detour DRC-clean), web/e2e/
  routing.e2e.ts (walkaround/shove/via/status UI).

## Summary
- PROPOSE FIX: 12 (grouped from ~40 raw findings)
- CONTEST: 0
