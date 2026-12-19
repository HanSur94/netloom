# Goldfish Intermediate Zoom Out (Stage 8) — merge-2 corrected section

Persona: egm-zoom-out (Skeptical Architect), Mode: REVIEW.
Target: `docs/designs/phase4-board-rules-routing.md` lines 259-330.
Baseline: `goldfish-merge2/` (review_zoom_out_report, review_comprehension_report,
review_critic_report, goldfish_review_report, reaudit_consolidated, reaudit_critic_*,
and the brainstorm swarm reports). Code verified live at
`web/src/pcb/{editor,walk,scene}.ts`, `scripts/netloom/{view_commands,view_bulk,edit_session}.py`.
Live-tree state: merge 1 committed (f5e6f7e); phase-4 doc modified, merge-2 reports untracked.

## Verdict

The corrected section survives as an architecture: the scope cuts from the
earlier stages held (cross-check reduced to one comparison, no Edge.Cuts
machinery, spatial index deferred behind a 16 ms/40k-node number, no detour
cost cap), the dry-model pre-validation reuses machinery that exists
(`EditModel.dry`, edit_session.py:290-295; `preview_move` precedent
view_commands.py:209-225), and the work order is sound. It is not yet
implementable as a spec: one residual is architectural (the re-anchor
end-chord), two others have architectural consequences (force-vs-cross-check,
client guard mirroring), and one item states a delta against live code that is
factually wrong (finish paths). All four are small fixes, but each resolves a
behavior the doc currently leaves decidable by whoever implements it — and
each wrong choice ships either a violation of the design's own acceptance
criterion or a break of merge-1's preview==enforcement / force invariants.

## Findings

### B1 — [Blocker] Re-anchor after smoothing guarantees arbitrary-angle end chords and the design specifies no failure behavior; the section contradicts its own acceptance criterion
- **Evidence:** phase4-board-rules-routing.md:282-284 ("first/last waypoint
  re-anchors to the clicked pad/via point when within one grid step") vs
  :345-346 ("detour is 45-degree postured"). walk.ts:45-50 returns the target
  snapped to the 0.25 mm lattice; scene.ts:179-181 anchors to pad centres,
  which are off-lattice — so the re-anchored end chord is an arbitrary-angle
  segment up to sqrt(2)/2·grid ≈ 0.177 mm that the `blocked` closure (created
  at trigger time, editor.ts:577) never validated. The "within one grid step"
  condition is always true (0.177 < 0.25), so its else-branch is dead and no
  failure behavior exists (R1/R2 confirmed). The server cannot catch the
  posture violation: `_route_check` is clearance-only
  (view_commands.py:102-163).
- **Rationale:** Every anchored detour committed per this item violates the
  checklist the same document pins Playwright to. This is the one residual
  that is architectural, not wording: the re-anchor's interaction with
  smoothing invalidates smoothing's own guarantee, and the fix is a behavior
  decision, not a phrase. Two clauses close it: (a) after re-anchoring,
  re-validate the two end hops against `blocked`; on failure keep the lattice
  endpoint and fall through to shove/400; (b) amend the acceptance criterion
  to exempt ≤1-grid-step pad/via attach chords from the 45-degree rule (or
  constrain the re-anchor to an axis/45 projection). As written, an
  implementer cannot build item 1 without inventing one of these behaviors.

### M1 — [Major] The moved-vs-new-route cross-check's force classification is unstated; force:true reopens the exact hole the check exists to close
- **Evidence:** phase4-board-rules-routing.md:297-299 places the cross-check
  sentence after ":295-296 (force governs the route clearance check only)"
  without classifying the check as guard or clearance check. Live:
  `_route_check` returns immediately when force is set
  (view_commands.py:110-111), and the moved track rides `targets`
  (:313-314) — so a cross-check placed inside `_route_check` is bypassed by
  force. The API is agent-facing; agents send force.
- **Rationale:** This is the force-vs-cross-check interplay the re-audit
  (R3) flagged and it survives the correction. Consequence of the wrong
  reading is architectural: a forced commit shoves copper into the new route
  and ships a guaranteed DRC violation. One clause — "the moved-vs-new-route
  cross-check refuses regardless of the caller's force flag" — turns it into
  a shove guard and keeps merge-1's force contract ("force governs the route
  clearance check only", doc :126-128) intact.

### M2 — [Major] The client's shove offer does not mirror the server's guards; preview==enforcement is broken on the feature's headline path
- **Evidence:** phase4-board-rules-routing.md:293-295 (guards refuse
  regardless of force) vs editor.ts:596-601 — the offer checks only geometry
  (`clearOfLeg` segSeg + `clearOfRest` clearanceHit). No lock check and no
  pad/via-attached endpoint check. Track lock state does not exist on the
  client payload: `locked` is footprint-only client-side (editor.ts:161-162)
  and `check_unlocked` only inspects footprints (view_bulk.py:604-609) — it
  also honors force (:605-606), so the new track-lock guard is new code on
  both sides.
- **Rationale:** A locked or endpoint-attached blocker passes the offer's
  geometric checks, the editor shows "shoved a <net> track aside — click to
  commit" (editor.ts:604), and the server 400s the whole command — exactly
  the preview-vs-enforcement disagreement phase-4 goal 1 exists to kill. The
  doc must choose, and it currently says nothing (R4): mirror the guards
  client-side (requires adding `locked` to the track payload and duplicating
  the attachment test in TS) or declare the offer advisory with the server
  400 as terminal truth. Zoom-out preference: do not duplicate the
  attachment guard client-side — add the one `locked` field to the payload,
  mirror only it, and state the residual as a documented ceiling. Either
  way, the section must state the decision.

### M3 — [Major] The finish-path enumeration contradicts live code: two of the three paths claimed to "commit `this.live` like the others" commit raw `posture()` legs
- **Evidence:** phase4-board-rules-routing.md:279-281 claims Enter AND
  dblclick AND anchor-finish commit `this.live`. Verified live: only Enter
  pushes `this.live` (editor.ts:630-634). dblclick calls `finish()` with no
  live push (618-620), and anchor-finish rides `down()`'s raw `posture()`
  push (533-539) — both commit the posture legs `down()` pushed. Click
  itself pushes posture legs (533-535), as the doc says.
- **Rationale:** This is not a wording issue; the delta is wrong. "Like the
  others" presupposes two paths that do not exist, so an implementer fixing
  click per the doc and trusting the enumeration leaves dblclick and
  anchor-finish silently dropping walkaround/shove output — the exact defect
  the item exists to kill. The item must say: click, dblclick and
  anchor-finish all commit raw `posture()` legs today; only Enter commits
  `this.live`; all three paths get the fix. Related trap (R7): the fix must
  recompute live at the click point — a tap with no prior pointer move
  commits a stale `this.live` from the last move position.

### M4 — [Major] The walkaround perf item omits the closed set; the heap alone does not stop budget burn, and the 40k bound is the contract's ceiling
- **Evidence:** phase4-board-rules-routing.md:315-319 (binary heap + bbox
  prefilter). walk.ts:62-90 has no closed set: an already-expanded node that
  later gets a better g re-enters `open` and is re-expanded, each stale
  expansion counting against `maxExpand`.
- **Rationale:** The heap removes the per-expansion sort; the stale-node
  re-expansion is a separate burn. On dense boards the ceiling is hit sooner
  than the geometry requires — a spurious "walkaround failed" on exactly the
  boards walkaround exists for, and the contract (item 4) treats the bound
  as the only ceiling. A closed set (or lazy deletion) is ~5 lines inside
  the same rewrite the item already owns; the item should name it.

### N1 — [Nit] "±25 mm at the existing `_num` bound" names a bound that does not exist, and `_num` refuses rather than clamps
- **Evidence:** phase4-board-rules-routing.md:296; view_commands.py:48
  (`_num(v, lo=-COORD_LIMIT, hi=COORD_LIMIT)`, ±10000 mm) and :50-53 (raises
  CommandError). Say "tighten `_num`'s lo/hi args to ±25 mm" or the required
  edit is skipped.

### N2 — [Nit] Shove schema stated as current state; live code accepts up to 16 entries including vias
- **Evidence:** phase4-board-rules-routing.md:290-291 vs
  view_commands.py:280 (`len(shove) > 16` reject) and :303-309 (via branch).
  Given the doc's own "Verified starting state" note (:229-232), the
  tightening needs a delta marker ("tighten the live schema from ≤16 entries
  incl. vias to exactly one track").

### N3 — [Nit] "Shove preview/status UI" still has no owning work item
- **Evidence:** phase4-board-rules-routing.md:325-326 requires Playwright
  coverage of a preview no item builds; nothing in the tree renders the
  displaced track pre-commit (the offer only sets `this.shove` and the
  status line, editor.ts:602-604). Own it with one clause in item 4 (render
  the displaced track at its prospective position while the latch is set) or
  delete the phrase from the e2e list.

### N4 — [Nit] The GRID single-owner direction creates an import cycle
- **Evidence:** phase4-board-rules-routing.md:317 ("walk.ts imports GRID from
  editor.ts"); editor.ts:12 already imports walk.ts and GRID is
  module-private (editor.ts:15). The pure geometry module should own the
  constant and editor.ts should import it — same one line, no cycle.

### N5 — [Nit] Terminology "see section 5.3" is a dangling reference
- **Evidence:** phase4-board-rules-routing.md:55-56; the document has no
  section 5.3. The refusal behavior lives in section 6 item 3 (:125-130).

### N6 — [Nit] Heap and corner-smoothing tests are assigned to a Python pytest file
- **Evidence:** phase4-board-rules-routing.md:320-322 lists "heap output,
  corner-smoothing output" under `tests/test_routing_commands.py`; both
  algorithms live in walk.ts (TypeScript). They belong in
  `web/src/pcb/walk.test.ts` (walk.ts:1-2 already declares
  `test/routing.test.ts` as the unit-test home).

### N7 — [Nit] The merge-2 brief still asserts the rejected requirements
- **Evidence:** `merge2-walkaround-shove-brief.md` keeps the 2x cost cap
  (:79-81), the board-outline clamp (:78) and V-as-finish-path (:67-70),
  all contradicted by the authoritative section (phase4:282, 296, 303). One
  banner line on the brief closes the last live cross-doc contradiction.

### N8 — [Nit] The 40k-ceiling → shove mapping is still unstated
- **Evidence:** Risks (:360-361) says boards above the bound get a refusal;
  item 4 reads ceiling-hit as "walkaround failed", which arms shove. Safe
  either way (consent click gates, 400 is terminal), but the three-way
  outcome enumeration asked in S6 M4 is still not closed in one sentence.

## The four Stage-8 questions

1. **Residuals: wording or architectural?**
   - Re-anchor end-chord (B1): architectural — it invalidates smoothing's
     guarantee by construction and the fix is a behavior decision.
   - Force-vs-cross-check (M1): architectural consequence, one-clause fix.
   - Client-side guard mirroring (M2): architectural — it decides whether
     preview==enforcement holds on the headline path and may add a payload
     field.
   - Dry-model pre-validation: not a residual — the mechanism exists
     (`EditModel.dry` makes record/save no-ops; the dry pass executes the
     same `_apply` path so the cross-check and guards run inside it). The
     plan is the correct layer and the correct reuse; approved as-is.
   - Finish-path list (M3): doc-vs-code fact error; the delta itself is wrong.

2. **Does the design survive to implementation?** The structure survives;
   the spec does not yet. B1 blocks a literal implementation, and M1/M2/M3
   each require a decision an implementer would otherwise make blind. All
   are small doc changes, none requires rework of the architecture.

3. **Work order** (commit path → smoothing → shove → contract → batches →
   perf → verification → docs): correct. The only friction is that items 2
   and 6 both rewrite walk.ts (smoothing + heap/closed set/grid owner); one
   walk.ts-owning item would avoid three-way edit friction in one file, but
   that is sequencing, not architecture.

4. **YAGNI / under-scope:** nothing is over-built — the corrected section
   only removed scope (one-comparison cross-check, no Edge.Cuts, deferred
   spatial index with a number, no cost cap). Under-scoped in exactly two
   places: the closed set (M4) and the unowned shove preview (N3).

5. **Merge-1 invariants:** honored in the clearance domain — one payload
   consumed client-side, pair-max in the `blocked` closure, server as
   commit authority — and the force contract ("force governs the route
   clearance check only") is stated correctly. The two live threats are M1
   (force classification of the cross-check) and M2 (preview==enforcement
   on the shove offer); D-drag's force:true path is untouched by the plan.

## Tally

- Blockers: 1
- Majors: 4
- Nits: 8
