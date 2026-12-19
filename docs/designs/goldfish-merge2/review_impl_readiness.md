# Implementation Readiness Review — merge-2 section (Stage 9)

Persona: egm-implementation-readiness (Technical Lead). Mode: REVIEW.
Target: `docs/designs/phase4-board-rules-routing.md` lines 259-330 (merge-2,
items 1-8). Baseline: Stage 8 zoom-out report, Stage 7 reaudit consolidated,
live code re-verified in this session.

## Verdict

The section fails the zero-decision rule. Every Stage-8 open item is still
open — the text is byte-identical to what Stage 8 reviewed, and the section
still claims to be "corrected by the Stage 5-7 review" with no trace of the
Stage-8 residuals (1 blocker, 4 majors, 8 nits). Items 1-4 (commit path,
smoothing, shove, contract) are each blocked by at least one unresolved
decision or factual error; the open items do NOT only affect later items.
Items 5 and 8 are executable as written; items 6-7 are not. The claim "the
plan can be executed without impactful decisions" does not hold.

## Baseline verification

- merge-1 commit `f5e6f7e` is HEAD; no code file has changed since
  (`git status`: only the phase-4 doc modified, `goldfish-merge2/` +
  brief untracked). Code verified at f5e6f7e state.
- Python suite: `pytest -q` -> **220 passed** in 91.96s, kicad-cli 10.0.7
  recorded. Green.
- Web suite: `vitest run` -> **33 passed** (6 files); `tsc --noEmit`
  clean. Green. Playwright e2e not re-run in this session (browser
  environment); unverified here.
- Tree is not pristine: submodule `demos/sandbox-newproj` is dirty
  (deleted `stray.txt` inside). Irrelevant to merge-2, noted for record.

## Findings

### B1 — [Blocker] Re-anchor failure behavior undecided; item 1 as written
contradicts the phase acceptance criterion
- Evidence: phase4:282-284 (re-anchor "when within one grid step", no
  failure branch) vs :345-346 ("detour is 45-degree postured"). Live:
  walk.ts:44-50 snaps to the 0.25 mm lattice; scene.anchor returns
  off-lattice pad/via centres, so the re-anchored end chord is
  arbitrary-angle and never passed through the `blocked` closure created
  at editor.ts:577. `_route_check` is clearance-only
  (view_commands.py:102-110), so the server cannot catch it.
- Rationale: an implementer must invent the fallback (keep lattice
  endpoint vs exempt the attach chord from the 45-degree rule) and must
  decide whether to amend the checklist. Both are design choices; either
  wrong choice ships a posture violation the plan's own Playwright
  assertions flag. Blocks items 1 and 2.

### B2 — [Blocker] Moved-vs-new-route cross-check force classification
unstated
- Evidence: phase4:296-299 puts the cross-check sentence after "force
  governs the route clearance check only" without classifying it as
  guard or clearance check. Live: `_route_check` returns immediately on
  force (view_commands.py:110-111), and the moved track rides `targets`
  (view_commands.py:313-314) — a cross-check placed inside
  `_route_check` is silently bypassed by `force: true`, and the API is
  agent-facing; agents send force.
- Rationale: the implementer must choose where the check runs. The wrong
  reading reopens the exact hole the check exists to close: a forced
  commit shoves copper into the new route and ships a guaranteed DRC
  violation while breaking merge-1's documented force contract
  (phase4:126-128). One clause fixes it ("the cross-check refuses
  regardless of force"); absent that clause, item 3 cannot be written.
  Blocks item 3.

### B3 — [Blocker] Shove offer does not mirror server guards, and the
locked-track guard has no home in the plan
- Evidence: phase4 item 4 (301-308) defines engagement ("exactly one
  blocker passes the guards") but never says the client evaluates the
  same guards. Live: editor.ts:589-605 checks only geometry
  (`clearOfLeg` segSeg + `clearOfRest` clearanceHit); no lock and no
  pad/via-attachment check. Server side: `check_unlocked`
  (view_bulk.py:604-609) is footprint-only AND honors force; the plan
  does not name the file/function for the new shove-local guard that
  "refuses regardless of force". Track lock state: `Track.locked`
  exists in types.ts:267, the sexpr parser can read `locked` on segments
  (`fp_locked`, view_bulk.py:594-601), but no server code emits or
  checks track locks today — the guard is new code on both sides.
- Rationale: a locked or endpoint-attached blocker passes the client
  offer, the UI promises "shoved a <net> track aside — click to
  commit", and the server 400s the batch — preview==enforcement broken
  on the feature's headline path. The implementer must decide
  mirror-vs-advisory and (for mirroring) whether to populate
  `Track.locked` in the payload — an unowned payload change across
  view_api/pcb doc builder + types/client. Blocks item 4, and the
  server half blocks item 3.

### M1 — [Major] Finish-path enumeration is factually wrong; item 1 as
written leaves two of three finish paths broken
- Evidence: phase4:279-281 claims Enter AND dblclick AND anchor-finish
  commit `this.live`. Live: only Enter pushes `this.live`
  (editor.ts:630-634); dblclick calls `finish()` with no live push
  (618-620); click and anchor-finish push raw `posture()` legs in
  `down()` (533-539). "It must commit this.live like the others"
  presupposes two paths that do not exist. Related trap: a click with no
  prior pointer move commits the stale `this.live` from the last move
  (editor.ts:610); the plan does not say to recompute live at the click
  point.
- Rationale: an implementer who trusts the enumeration fixes only click;
  dblclick and anchor-finish silently keep dropping walkaround/shove
  output, and e2e coverage that finishes via click stays green while the
  defect ships. The correction is factual, not a design choice — but as
  written the item produces incomplete changes. Blocks item 1.

### M2 — [Major] Walkaround perf item omits the closed set; heap alone
does not stop budget burn
- Evidence: phase4 item 6 (315-319) names binary heap + bbox prefilter
  only. Live: walk.ts:62-91 has no closed set — an expanded node whose g
  later improves re-enters `open` and is re-expanded, each stale
  expansion counting against `maxExpand`.
- Rationale: on dense boards the 40k ceiling is hit sooner than the
  geometry requires, producing a spurious "walkaround failed" — exactly
  where the feature is for. The item owns the walk.ts rewrite; the
  closed set is a few lines in the same file. The plan as written does
  not meet its own perf contract (item 4 treats the bound as the only
  ceiling). Blocks item 6.

### N1 — [Nit] "±25 mm at the existing `_num` bound" names a bound that
does not exist
- Evidence: phase4:296 vs view_commands.py:48-53: `_num` defaults to
  ±COORD_LIMIT = ±10000 mm and refuses rather than clamps. Say "tighten
  `_num`'s lo/hi args to ±25 mm" or the required edit is skipped.

### N2 — [Nit] Shove schema stated as current state, no delta marker
- Evidence: phase4:290-291 ("exactly one track entry (`len(shove) <= 1`,
  no vias)") vs view_commands.py:280 (`len(shove) > 16` reject) and
  :303-309 (via branch). Needs "tighten the live schema from ... to
  exactly one track".

### N3 — [Nit] Shove preview/status UI still has no owning work item
- Evidence: phase4:325-326 requires Playwright coverage of a preview no
  item builds; editor.ts:601-604 only sets `this.shove` and a status
  line. Own it in item 4 (render the displaced track at its prospective
  position while the latch is set) or delete the e2e phrase.

### N4 — [Nit] GRID single-owner direction creates an import cycle
- Evidence: phase4:317 ("walk.ts imports GRID from editor.ts");
  editor.ts:12 already imports walk.ts and GRID is module-private
  (editor.ts:15). Following the plan as written is a TS compile error.
  walk.ts (pure geometry) should own the constant.

### N5 — [Nit] Terminology "see section 5.3" is a dangling reference
- Evidence: phase4:56; the document has no section 5.3. (Out of the
  merge-2 line range but still shipped text.)

### N6 — [Nit] Heap and corner-smoothing tests assigned to a Python
pytest file
- Evidence: phase4:320-322 lists "heap output, corner-smoothing output"
  under `tests/test_routing_commands.py`; both algorithms live in
  walk.ts, which declares `test/routing.test.ts` as its unit-test home
  (walk.ts:2). "Heap output" is also under-specified: state the
  assertion (e.g. path equality with the current sorted-array A* on
  fixtures).

### N7 — [Nit] The merge-2 brief still asserts the rejected requirements
- Evidence: `merge2-walkaround-shove-brief.md` keeps the 2x cost cap
  (:80), board-outline clamp (:78), V-as-finish-path (:67), all
  contradicted by the authoritative section. One banner line closes the
  last live cross-doc contradiction.

### N8 — [Nit] The 40k-ceiling -> shove mapping is still unstated
- Evidence: phase4:360-361 says boards above the bound get a refusal;
  item 4 reads ceiling-hit as "walkaround failed", which arms shove.
  The three-way outcome (refusal vs shove vs 400) is not closed in one
  sentence.

### N9 — [Nit] "Verified starting state" note is stale
- Evidence: phase4:224-226 describes pre-merge-1 state ("uncommitted
  WIP +458/-40, untracked board_rules.py/walk.ts"). That work is now
  committed at f5e6f7e; the merge-2 delta baseline is f5e6f7e. An
  implementer will look for WIP that no longer exists.

## Blocking matrix (Stage-8 open items vs merge-2 items)

- Item 1 (commit path): blocked by B1 (re-anchor behavior) and M1
  (wrong finish-path facts + stale-live trap).
- Item 2 (corner smoothing): blocked by B1 — item 1's re-anchor
  invalidates smoothing's own 45-degree guarantee and the acceptance
  criterion contradicts it.
- Item 3 (shove): blocked by B2 (force classification) and B3's server
  half (locked-track guard home); N1/N2 misinstruct the two concrete
  edits.
- Item 4 (contract): blocked by B3 (mirror-vs-advisory) + N3 (unowned
  preview) + N8 (ceiling mapping).
- Item 5 (all-or-nothing batches): executable — `EditModel.dry` exists
  and the dry pass runs the same `_apply` path; no decision required.
- Item 6 (perf): blocked by M2 (closed set) and N4 (import cycle).
- Item 7 (verification): not startable until 1-6 settle; N6 misassigns
  the TS tests.
- Item 8 (docs): executable as written.

The open items therefore block items 1-4 directly; they are not confined
to later work. Each blocker is a small doc edit (no architecture rework),
but until the doc states the decisions, a fresh implementer cannot write
items 1-4 correctly on the first attempt.

## Tally

- Blockers: 3
- Majors: 2
- Nits: 9
