# Merge 2 — Stage 9 codebase-details review (implementation readiness)

Persona: egm-codebase-details, Mode: REVIEW. 2026-10-26.
Target: docs/designs/phase4-board-rules-routing.md lines 259-330 (merge-2 section).
Method: every file/line claim checked against the live tree
(web/src/pcb/{editor,walk,scene}.ts, scripts/netloom/{view_commands,view_bulk,edit_session}.py,
tests/, web/e2e/, web/test/).

## Verdict

All 13 Stage-8 findings are **confirmed** against the live tree; **none of the
Stage-8 fixes has landed** in the section. The section is byte-identical to
what Stage 8 reviewed: the finish-path enumeration is still factually wrong,
the re-anchor still guarantees an off-posture end chord with no failure
behavior, the cross-check's force classification is still unstated, the
client offer still does not mirror the server guards, and the GRID-owner
direction still names an import cycle. One new mismatch found (shove-latch
behavior, N9). The section is not implementable as a spec in its current form.

## Findings

### B1 — [Blocker] Re-anchor after smoothing produces arbitrary-angle end chords with no specified failure behavior
- **Evidence:** phase4-board-rules-routing.md:282-284 vs :345-346 (acceptance:
  "detour is 45-degree postured"). walk.ts:45-50 snaps start and target to the
  0.25 mm lattice. scene.ts:194, :197, :200-201 return pad centres, via
  positions and track ends — all off-lattice. The `blocked` closure is created
  at trigger time (editor.ts:577) and never re-validates a re-anchored end
  chord. `_route_check` is clearance-only (view_commands.py:102-163), so the
  server cannot catch the posture violation.
- **Rationale:** Confirms Stage-8 B1. The section text is unchanged; no
  re-validation clause and no acceptance-criterion exemption was added. An
  implementer must invent the failure behavior (keep lattice endpoint /
  project onto axis-45 / exempt the attach chord) — exactly what the
  Zero-Decision Rule forbids.

### M1 — [Major] The moved-vs-new-route cross-check's force classification is still unstated
- **Evidence:** phase4-board-rules-routing.md:295-299 places the cross-check
  sentence after "force governs the route clearance check only" without
  classifying it. Live: `_route_check` returns immediately on force
  (view_commands.py:110-111); shoved tracks ride `targets` via `moved`
  (:311-314), so a cross-check inside `_route_check` is force-bypassed.
- **Rationale:** Confirms Stage-8 M1. A forced commit ships a guaranteed DRC
  violation. One clause ("the cross-check refuses regardless of force") is
  still missing.

### M2 — [Major] Client shove offer does not mirror the server guards; preview==enforcement broken on the headline path
- **Evidence:** phase4-board-rules-routing.md:293-295 (guards refuse regardless
  of force) + :301-308 (interaction contract, silent on client guards).
  Live offer checks only geometry: editor.ts:599 (segSeg) and :600
  (clearanceHit), loop :588-606. No lock check, no pad/via-attached endpoint
  check. Server: `check_unlocked` inspects footprints only and returns
  immediately on force (view_bulk.py:604-609, force at :605-606, footprint
  filter at :607). Client `locked` is footprint-only (editor.ts:161-162);
  track lock does not exist in the payload.
- **Rationale:** Confirms Stage-8 M2. A locked or endpoint-attached blocker
  passes the offer, the editor promises "shoved a <net> track aside — click to
  commit" (editor.ts:604), and the server 400s the batch. The section still
  does not choose between client mirroring and an advisory offer.

### M3 — [Major] Finish-path enumeration is factually wrong: two of the three paths claimed to commit `this.live` commit raw `posture()` legs
- **Evidence:** phase4-board-rules-routing.md:279-281. Live: only Enter pushes
  `this.live` (editor.ts:631-633). dblclick calls `finish()` with no live push
  (:618-620); anchor-finish rides `down()`'s raw posture push (:532-535,
  finish at :536-539). Click commits raw posture legs, as the doc says
  (:533-535). V pushes live legs, inserts a via, continues routing (:636-645)
  — correctly described as not a finish path.
- **Rationale:** Confirms Stage-8 M3. "Like the others" presupposes two paths
  that do not exist; an implementer trusting the enumeration leaves dblclick
  and anchor-finish dropping walkaround/shove output.

### M4 — [Major] Walkaround perf item omits the closed set
- **Evidence:** phase4-board-rules-routing.md:315-319 names binary heap + bbox
  prefilter only. walk.ts:62-91 has no closed set: an expanded node that later
  gets a better g re-enters `open` (:86-89) and is re-expanded, each stale
  expansion counting against `maxExpand` (:62).
- **Rationale:** Confirms Stage-8 M4. On dense boards the 40k bound is hit
  sooner than geometry requires — a spurious "walkaround failed" on exactly
  the boards the feature exists for.

### N1 — [Nit] "±25 mm at the existing `_num` bound" names a bound that does not exist; `_num` refuses, not clamps
- **Evidence:** phase4-board-rules-routing.md:296. Live: `_num(v,
  lo=-COORD_LIMIT, hi=COORD_LIMIT)` (view_commands.py:48), COORD_LIMIT =
  10000.0 mm (:36); out-of-range raises CommandError (:50-53), nothing clamps.
- **Rationale:** Confirms Stage-8 N1. Text unchanged; the required edit
  ("tighten `_num`'s lo/hi args to ±25 mm") is still not stated.

### N2 — [Nit] Shove schema stated as current state; live code accepts ≤16 entries including vias
- **Evidence:** phase4-board-rules-routing.md:290-291 vs view_commands.py:279-281
  (`len(shove) > 16` reject) and the via branch :303-309 (translate op). The
  doc's own "Verified starting state" note (:229-232) makes the missing delta
  marker worse.
- **Rationale:** Confirms Stage-8 N2. Unchanged.

### N3 — [Nit] "Shove preview/status UI" still has no owning work item
- **Evidence:** phase4-board-rules-routing.md:325-326 requires Playwright
  coverage of a preview no item builds. Live: the offer only sets `this.shove`
  and the status line (editor.ts:602-604); nothing renders the displaced
  track pre-commit.
- **Rationale:** Confirms Stage-8 N3. Unchanged.

### N4 — [Nit] GRID single-owner direction creates an import cycle and names a non-exported constant
- **Evidence:** phase4-board-rules-routing.md:317 ("walk.ts imports GRID from
  editor.ts"). Live: GRID is module-private (editor.ts:15, `const`, not
  exported) and editor.ts already imports walk.ts (editor.ts:12) — the stated
  direction is a cycle. walk.ts:41 also carries its own 0.25 default.
- **Rationale:** Confirms Stage-8 N4. The pure geometry module (walk.ts)
  should own the constant; editor.ts should import it.

### N5 — [Nit] "see section 5.3" is a dangling reference
- **Evidence:** phase4-board-rules-routing.md:55-56 (`approx` flag glossary).
  The document has no section 5.3: §5 is Non-Goals; the refusal behavior lives
  in §6 item 3 (:125-130).
- **Rationale:** Confirms Stage-8 N5. Unchanged.

### N6 — [Nit] Heap and corner-smoothing tests assigned to a Python pytest file
- **Evidence:** phase4-board-rules-routing.md:320-322 lists "heap output,
  corner-smoothing output" under tests/test_routing_commands.py. Both
  algorithms live in walk.ts (TypeScript). The TS unit-test home exists:
  web/test/routing.test.ts, declared by walk.ts:1-2.
- **Rationale:** Confirms Stage-8 N6. Unchanged. (The guard refusals and the
  shove undo oracle in the same item are server-side and do belong in the
  Python file.)

### N7 — [Nit] The merge-2 brief still asserts the rejected requirements
- **Evidence:** docs/designs/merge2-walkaround-shove-brief.md keeps the 2x
  cost cap ("costs <= 2x the straight-line length"), the board-outline clamp
  ("displacement clamped to the board outline") and V among the finish paths
  ("every finish path (click, Enter, V, anchor-finish)"), all contradicted by
  the authoritative section (phase4:281-282 V-not-finish, :296 no outline
  clamp, :302-303 no cost cap). No superseded banner.
- **Rationale:** Confirms Stage-8 N7. Unchanged.

### N8 — [Nit] The 40k-ceiling → shove vs refusal mapping is still unstated
- **Evidence:** phase4-board-rules-routing.md:302-304 reads ceiling-hit as
  "walkaround failed", which arms shove; Risks :357-359 says boards above the
  bound get a refusal. The three-way outcome is still not closed in one
  sentence.
- **Rationale:** Confirms Stage-8 N8. Unchanged.

### N9 — [Nit, new] Shove-latch contract contradicts live code; the claim is stated as current behavior without a delta marker
- **Evidence:** phase4-board-rules-routing.md:307-308 ("recomputed per pointer
  move and cleared when the route is clean"). Live: the offer loop is guarded
  by `!this.shove` (editor.ts:589), so once set the latch is neither
  recomputed on later moves nor cleared when the route becomes clean; only
  `cancel()` clears it (editor.ts:683) or `finish()` consumes it (:673).
- **Rationale:** Item 4 reads as a description of the interaction that already
  exists (the walkaround/shove code is wired, merge 1). An implementer reading
  it will not know the clearing-on-clean behavior must be added.

## Stage-8 claims verified accurate (no finding)

- Item 5 dry-model reuse: `EditModel.dry` exists (edit_session.py:290-297,
  contextmanager, record()/save() no-ops) and `preview_move` is the precedent
  (view_commands.py:209-225, `m.dry()` at :217). The plan's reuse claim is
  correct.
- Item 3 extraction source: `_drag_track` exists (view_commands.py:324-391)
  with neighbour-following (:358-380) and force semantics (:329, :389).
- Item 1 correct halves: click commits raw posture legs (editor.ts:532-535);
  V is not a finish path (:636-645); 40k-node bound default exists
  (walk.ts:42, maxExpand = 40000); no detour cost cap and no Edge.Cuts
  containment machinery in the live code.
- Item 7 files all exist: tests/test_routing_commands.py,
  tests/test_drc_oracle.py, web/e2e/routing.e2e.ts; web/test/routing.test.ts
  is the live TS home for walk.ts. Parity row 61 exists
  (docs/design/netloom-v6-parity.md:61, "walkaround, then push-and-shove",
  currently ✗).
- Stage-8's cited line numbers all check out against the live tree
  (view_commands.py:36, :48, :50-53, :110-111, :280, :303-309; editor.ts:12,
  :15, :161-162, :532-539, :577, :588-606, :618-620, :630-634; walk.ts:45-50,
  :62-91; scene.ts:179-204; view_bulk.py:604-609; edit_session.py:290-295).

## Tally

- Blockers: 1 (B1)
- Majors: 4 (M1-M4)
- Nits: 9 (N1-N8 from Stage 8, all confirmed unfixed; N9 new)
