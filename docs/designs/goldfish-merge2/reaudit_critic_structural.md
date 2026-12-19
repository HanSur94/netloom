# Goldfish Re-Audit — Structural (merge-2 corrected section, post-fix)

Persona: egm-structural (Structural Validator), Mode: REVIEW, read-only.
Target: `docs/designs/phase4-board-rules-routing.md` — corrected merge-2 section
(lines 271-329), the section 6 pointer (lines 158-161), Terminology (lines 35-56).
Baseline: `docs/designs/goldfish-merge2/goldfish_review_report.md` (Status: resolved).
Live tree verified at `web/src/pcb/editor.ts`, `web/src/pcb/walk.ts`,
`web/src/pcb/scene.ts`, `scripts/netloom/view_commands.py`, `scripts/netloom/view_bulk.py`,
`scripts/netloom/edit_session.py`, `docs/designs/merge2-walkaround-shove-brief.md`,
`docs/design/netloom-v6-parity.md`.

## Verdict

The supersession pointer, consent clause, cost-cap removal, ±25 mm clamp and grid
single-owner line are in and reference real code. Two defects survive the fix,
one of them introduced by the fix text itself: the finish-path enumeration still
does not match the live editor, and the verification item assigns two client-side
test kinds to a Python test file.

## Findings

### 1. [Major] Finish-path enumeration still wrong against live editor.ts — the fix text was itself inaccurate
- **Evidence:** phase4-board-rules-routing.md:279-281 claims "Enter and dblclick
  commit `this.live`; anchor-finish commits `this.live`". Live tree: Enter is the
  only path that pushes `this.live` (editor.ts:630-634). `dblclick()` calls
  `finish()` with no live-push (editor.ts:618-620) and `finish()` reads only
  `run.points` (editor.ts:666-677); the legs it commits are the raw `posture()`
  legs the preceding `down()` pushed (editor.ts:533-535). Anchor-finish rides the
  same `down()` push and then finishes (editor.ts:536-539) — raw `posture()` legs,
  not `this.live`. The baseline's own proposed edit (goldfish_review_report.md
  finding 10) contained the false claims; the doc copied them verbatim.
- **Rationale:** The directive "click must commit `this.live` like the others"
  presumes two paths that do not exist. After fixing click only, dblclick and
  anchor-finish still silently drop walkaround/shove output — the exact defect the
  step is meant to kill. Enumerate the paths with their real current behaviour:
  click, anchor-finish and dblclick commit raw `posture()` legs today; only Enter
  commits `this.live`.

### 2. [Major] Verification item assigns heap and corner-smoothing tests to the Python test file
- **Evidence:** phase4-board-rules-routing.md:320-322 lists "heap output,
  corner-smoothing output" under `tests/test_routing_commands.py` (pytest). Both
  algorithms live in TypeScript: the open set is walk.ts:57-63, corner smoothing is
  the planned walk.ts procedure; walk.ts's own header declares the unit-test home
  as `test/routing.test.ts` (walk.ts:1-2). The Python file cannot host TS tests.
- **Rationale:** The baseline fix (finding 12) assigned `test_routing_commands.py`
  only shove-oracle and guard refusals; this misassignment was added during the
  correction. As written, the step directs the implementer to a harness where the
  named test kinds cannot run.

### 3. [Nit] "±25 mm at the existing `_num` bound" names a bound that does not exist
- **Evidence:** phase4-board-rules-routing.md:296. `_num` defaults to
  ±COORD_LIMIT = ±10000 mm (view_commands.py:36, 48-53); the shove dx/dy call sites
  use those defaults (view_commands.py:291, 328). There is no existing ±25 bound
  anywhere.
- **Rationale:** The baseline wording was "the existing `_num` range tightened to
  ±25 mm" — a one-line change via the lo/hi args. The doc's phrasing ("clamped
  ... at the existing bound") reads as if the bound already exists; say "tighten
  the `_num` lo/hi args to ±25" so the required edit is not skipped.

### 4. [Nit] Shove schema stated as current state; live code accepts ≤16 entries incl. vias
- **Evidence:** phase4-board-rules-routing.md:290-291 ("Schema: exactly one track
  entry (`len(shove) <= 1`, no vias)"). Live: `len(shove) > 16` rejection and full
  via-shove support (view_commands.py:280, 303-309). The "Verified starting state"
  note (phase4:229-232) says server shove is already implemented and tested, so a
  reader cannot tell the tightening is unbuilt work.
- **Rationale:** One clause — "tighten the live schema from ≤16 entries incl. vias
  to exactly one track" — turns a false current-state claim into a delta. The
  brief states it correctly (merge2-walkaround-shove-brief.md:40-43).

### 5. [Nit] Terminology "see section 5.3" is a dangling reference
- **Evidence:** phase4-board-rules-routing.md:55-56. The document has no section
  5.3 (section 5 is "Non-Goals", no subsections). The refusal behaviour it points
  at lives in section 6 item 3 (phase4:125-130) and `_route_check`
  (view_commands.py:110-118).
- **Rationale:** A fresh reader following the reference hits nothing; point at
  section 6 item 3 instead.

### 6. [Nit] GRID single-owner direction creates an editor.ts ↔ walk.ts module cycle
- **Evidence:** phase4-board-rules-routing.md:317 ("walk.ts imports GRID from
  editor.ts"). editor.ts already imports walk.ts (editor.ts:12); GRID is
  module-private (editor.ts:15, not exported); walk.ts carries its own default 0.25
  (walk.ts:41). The import direction adds a cycle to a pair that currently has
  none.
- **Rationale:** Workable (default parameters evaluate at call time), but the
  cheaper, cycle-free shape is exporting GRID from walk.ts and importing it in
  editor.ts — same one-owner outcome, no cycle.

### 7. [Nit] The brief still asserts the rejected requirements and a reversed supersession claim
- **Evidence:** merge2-walkaround-shove-brief.md keeps the 2x cost cap (:79-81),
  the board-outline clamp (:78), "V" listed as a finish path (:67-70) and the
  "string-pulling" name, all now contradicted by the authoritative section
  (phase4:282, 296, 303). Its Key Decision 1 still says the brief supersedes
  "section 8 (steps 9-13)" (:99-101) — numbering that no longer exists (section 8
  merge-2 items restart at 1-8; section 6 keeps 10-13) and a supersession the
  corrected section reverses ("This section is authoritative", phase4:273-276).
- **Rationale:** Authority is now declared, so no reader mistake about which wins;
  but the brief's unmarked stale Goals are the last live contradiction between
  repo docs. One banner line on the brief closes it.

### 8. [Nit] Docs item names deliverables without locations
- **Evidence:** phase4-board-rules-routing.md:327-329 — "phase-4-done paragraph"
  names no file, "`netloom` seams re-synced" names no path or operation; the row
  61 tick character is unspecified while the row currently reads "✗ | hardest
  item; walkaround first" with no ceiling note (netloom-v6-parity.md:61). Carried over
  from the prior critic (finding 11), outside the baseline's twelve fixes.
- **Rationale:** A docs step a fresh reader cannot locate is not a completable
  step.

## Checked and found consistent (no findings)

- Section 6 pointer present at phase4:158-161 and the section 8 heading it names
  exists (phase4:271); §8 note declares itself authoritative (273-276).
- Terminology ↔ usage: corner smoothing (phase4:50-52) matches item 2's
  axis/45-aligned chord + `blocked` closure procedure (285-289); shove latch
  (53-54) matches item 4's recompute-per-move / clear-when-clean (307-308).
- Real code elements all exist: `scene.anchor` (scene.ts:180), `posture()`
  (editor.ts:467), the `blocked` closure parameter (walk.ts:40, constructed at
  editor.ts:577), `EditModel.dry` (edit_session.py:291), `preview_move`
  (view_commands.py:209-217), `check_unlocked` (view_bulk.py:604), `_num` lo/hi
  args (view_commands.py:48), `_drag_track`'s neighbour-following move
  (view_commands.py:358-388). `apply()` is sequential with no pre-validation
  (view_commands.py:193-205), so item 5's dry-run plan is a genuine delta, as
  stated.
- Cost-cap deletion, consent clause, 16 ms/40k-node number, and terminology
  entries for posture/corner smoothing/shove latch are all in.
- Heading hierarchy: H2 sections 1-9 sequential, H3 subsections under section 8
  without skipped levels; list and table syntax intact in the audited ranges.

## Tally

- Blockers: 0
- Majors: 2 (finish-path enumeration, test-file misassignment)
- Nits: 6 (±25 wording, shove-schema delta marker, dangling 5.3 reference, GRID
  import cycle, stale brief, docs locations)
