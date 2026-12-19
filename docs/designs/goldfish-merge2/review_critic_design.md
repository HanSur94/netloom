# Goldfish Design-Critic Review — merge-2 design section

Persona: egm-design (Design Critic), Mode: REVIEW.
Target: `docs/designs/phase4-board-rules-routing.md` lines 259-293.
Standard: feature-spec-standard (alternatives, risks, completeness).
Baseline: Stage-5/6 swarm reports (`goldfish-merge2/design_critic.md`,
`review_zoom_out_report.md`, `review_comprehension_report.md`) and the
merge-2 brief. All claims below verified against the live tree
(`web/src/pcb/editor.ts`, `web/src/pcb/walk.ts`, `web/src/pcb/scene.ts`,
`scripts/netloom/view_commands.py`, `scripts/netloom/pcb_model.py`,
`scripts/netloom/edit_session.py`, `netloomcore/board/`).

## Blockers

### B1 — [Blocker] Item 1's commit fix will commit copper that misses its anchor

- **Evidence:** phase4-board-rules-routing.md:265-269; walk.ts:45-50 (start
  and target are grid-snapped before search), walk.ts:69-77 (returned path
  rebuilt from snapped lattice keys); editor.ts:580 (`live = detour` replaces
  the true `end`); editor.ts:612 (preview splices `live.slice(1)`).
- **Finding & Recommendation:** `walkaround()` returns a path whose first and
  last points are snapped to the 0.25 mm lattice, not the route's true `from`
  or the clicked anchor. Committing `this.live` therefore places the final
  point up to ~0.18 mm (plus any anchor offset) from the pad/via it was meant
  to land on — copper that touches nothing, and nothing on the server refuses
  it: there is no connectivity check anywhere (`netloomcore/board/` contains no
  connectivity module; `_route_check` is clearance-only,
  view_commands.py:102-163). The first hop is equally broken: the preview
  draws `committed-last → live[1]`, skipping the snapped `live[0]`, so the
  displayed first leg is a sub-grid, never-clearance-checked segment (also
  flagged as N11 in the Stage-5 design-critic report). Item 1's "commit the
  displayed route" makes this defect binding in committed copper. Fix must be
  written into item 1: after post-processing, pin `path[0] = from` and
  `path[-1] = true end`, re-validate both end hops against the blocked
  closure, and refuse (fall through to shove/400) when either fails.

### B2 — [Blocker] Greedy string-pulling over the `blocked` closure cannot produce 45-degree postures

- **Evidence:** phase4-board-rules-routing.md:267-269; editor.ts:577 (the
  `blocked` closure is `scene.clearance(...) < req` — pure clearance,
  scene.ts:207); phase4-board-rules-routing.md:60-61 (the phase's own goal:
  pcbnew-style 45-degree output).
- **Finding & Recommendation:** A chord pulled between two lattice points is
  at an arbitrary angle, and the closure validates clearance only — it has no
  concept of posture. So the mechanism item 1 names cannot deliver the
  property item 1 claims ("post-processed to 45-degree postures"). Either the
  pull must be restricted to axis/45-degree candidate chords, or each pulled
  corner must be re-postured afterwards. And the failure mode must be named:
  when no 45-degree pull of the staircase succeeds, does the route refuse,
  fall through to shove, or commit the staircase (which "no staircases"
  forbids)? Each is a different observable route. As written, an implementer
  ships arbitrary-angle copper and the merge fails its own acceptance
  checklist (line 308-309).

### B3 — [Blocker] "`finish()` commits all-or-nothing" names a goal, not a mechanism, and is assigned to the wrong layer

- **Evidence:** phase4-board-rules-routing.md:280; editor.ts:676 (`finish()`
  already sends exactly one batch); view_commands.py:183-205 (`apply()` runs
  each command through `run()` → `m.edit()` → `save()` in sequence —
  edit_session.py:306-313 — so a mid-batch `CommandError` leaves every
  earlier command persisted).
- **Finding & Recommendation:** The client-side `finish()` cannot deliver
  atomicity; only the server can, and today it doesn't. Options, ranked:
  1. **Pre-validate the whole batch on a throwaway dry model, then apply on
     the cached model** (RECOMMENDED). All machinery exists: `EditModel.dry`
     (edit_session.py:290-303, suppresses record/save), the throwaway-load
     precedent (`preview_move`, view_commands.py:209-216). Failure leaves
     file, `.bak` *and* ledger untouched; cost is one extra parse per commit
     on an interactive batch (≤64 commands, small boards).
  2. Rollback via `m.undo()` per applied command — works
     (edit_session.py:327-342) but appends N `undone:true` ledger entries and
     N writes; the user's undo history then replays an aborted batch. Reject.
  3. Same-model two-pass (dry, then real) — `apply_ops` is not idempotent
     (`add-segments` would double-apply). Reject.
  The section must name option 1 and state the layer: atomicity is a
  server-side `apply()` property (for route batches or all batches — decide).

### B4 — [Blocker] The corrected plan silently drops the cross-check: the server never checks the shoved track's new position against the new route

- **Evidence:** view_commands.py:311-314 (targets = new segments + moved,
  computed before `m.edit` at :317); view_commands.py:119-163 (`_route_check`
  checks each target against obstacles only — pre-edit `m.items()` minus
  uuid-exempted targets; targets are never checked against each other; the
  new segments are targets, not obstacles). The moved track vs the new-route
  legs is therefore the one pair nobody checks; the client checks only the
  single triggering leg (editor.ts:599). The superseded step 12 required
  "shoved tracks cross-checked against each other, not just uuid-exempted"
  (phase4-board-rules-routing.md:164-165); the new item 2 deleted the clause.
- **Finding & Recommendation:** With `len(shove) <= 1` the cross-check
  collapses to exactly one pair — moved track vs new segments — and it is the
  pair the shove exists to make compliant. An agent (the API is agent-facing)
  or a buggy client can shove copper into the new route's other legs and the
  server accepts, committing a clearance violation that only kicad-cli DRC
  finds later. That contradicts the section's own rationale that the server
  must refuse regardless of the client
  (phase4-board-rules-routing.md:189-191). Fix: add the moved set as
  obstacles for the new-segment targets (or check moved-vs-new-segments
  explicitly) inside `_route_check`/`_add_track`.

## Majors

### M1 — [Major] The commit-path inventory is misstated; the fix has one change point, not four

- **Evidence:** phase4-board-rules-routing.md:265-267 ("click, Enter, V,
  anchor-finish"); editor.ts:630-634 (Enter already pushes `this.live`),
  editor.ts:636-645 (V already pushes `this.live` and is not a finish path —
  it places a via and continues on the other layer), editor.ts:531-541
  (down(): the only raw-`posture()` commit; plain click and anchor-finish
  both ride it), editor.ts:618-620 (dblclick() — missing from the list —
  finishes without touching live, inheriting its final down()'s posture
  push).
- **Finding & Recommendation:** Calling V a finish path invites an
  implementer to terminate the gesture on V; omitting dblclick invites
  leaving it broken. The correct statement: the defect is in `down()` alone;
  replacing the `posture()` push there with `this.live.slice(1)` fixes click,
  anchor-finish *and* dblclick in one place. Say that, in code terms.

### M2 — [Major] The shove primitive does not exist in reusable form; force/undo semantics are entangled

- **Evidence:** phase4-board-rules-routing.md:272-273; view_commands.py:347-388
  (neighbour-following is an inline closure inside `_drag_track`: its own
  uuid lookup + errors, perpendicular clamp/projection at :335-345, its own
  `_route_check` at :389 with cmd `force`, its own ledger step
  `m.edit("drag-track", ops)` at :390, return shape `{seq, moved}`).
  editor.ts:351 — the editor's D-drag always sends `force: true` ("gestures
  win over the rule check").
- **Finding & Recommendation:** Reuse means extracting a shared helper (e.g.
  `_move_connected(m, seg, dx, dy)`) — one line of the spec the section never
  writes — plus a force decision it never states: the shove must NOT inherit
  drag's force semantics. Today one `force:true` on the carrying add-track
  bypasses clearance for the whole targets set including the moved track
  (view_commands.py:110-111, :278, :314). Also unstated: does the shove get
  its own ledger entry (as drag-track does) or ride the add-track entry? The
  superseded step 10 said "same ledger step"; the new section dropped that
  clause (see N4).

### M3 — [Major] Endpoint guard: the home is right, the detection is unspecified

- **Evidence:** phase4-board-rules-routing.md:273-274. There is no
  connectivity graph (`netloomcore/board/` has no connectivity module) and no
  need for one: pads ARE in the command layer — `m.items()` extracts pads
  with at/size/rot/shape/bbox/layers (pcb_model.py:712-737) and
  `obstacles_from` includes them (pcb_model.py:1252-1256). So the guard must
  be geometric coincidence. Unstated: the epsilon (`_drag_track`'s
  neighbour match uses 1e-3, view_commands.py:347-348); one endpoint or both;
  SMD layer matching via pad layers (layer_match, pcb_model.py:262-266); and
  the refusal scope — the brief says refuse the *shove*, not the route
  ("refuses pad/via-attached targets" reads as whole-command 400; those are
  opposite user-visible behaviors). Item 3's "exactly one blocker passes the
  guard" is equally silent on whether the client runs the same guard before
  offering (it must, or the preview promises shoves the server refuses).
- **Finding & Recommendation:** one sentence each: helper + epsilon, the
  either/both rule, pad-layer matching, refuse-the-shove-entry (not the
  command) with the error text, and the client-side mirror for the offer.

### M4 — [Major] Diagonal shove targets: client never sends them, server must refuse them — not project them

- **Evidence:** walk.ts:28 (`shovePlan` returns {0,0} for diagonals;
  editor.ts:595 skips), so no client shove request is ever diagonal. But the
  server cannot trust that: `_drag_track`'s move projects displacement
  perpendicular for diagonals (view_commands.py:339-345) — reusing it on an
  agent-supplied diagonal target would silently change the requested dx/dy.
  The brief's "exactly one axis-aligned blocker" qualifier was dropped from
  the section (comprehension M4).
- **Finding & Recommendation:** state it: server refuses diagonal shove
  targets (axis-aligned check on the segment), never projects. Restore the
  "axis-aligned" qualifier in item 3.

### M5 — [Major] The 2x cost cap should not exist as a hard trigger

- **Evidence:** phase4-board-rules-routing.md:277-278. No cap exists in code
  today: editor.ts:578 accepts any detour within `maxExpand`. pcbnew has no
  detour cap. The consent click already gates committing an absurd detour.
  And at trigger time only the raw A* path exists — the pulled path the cap
  purports to bound is computed later, at commit — so the cap measures
  geometry that will be discarded, and staircases overstate length by up to
  ~30%+. Keeping it hard also makes "walkaround fails" ambiguous (null vs 40k
  ceiling vs over-cap) with different shove-vs-refusal outcomes
  (phase4-board-rules-routing.md:322-323 says ceiling → refusal; item 3 reads
  shove-on-failure).
- **Finding & Recommendation:** delete the cap; the 40k expansion bound is
  the only ceiling needed. If an ordering preference is wanted (prefer shove
  over detour beyond some ratio), make it advisory ordering, not a refusal.

### M6 — [Major] "Clamped to the board outline" adds machinery that does not exist

- **Evidence:** phase4-board-rules-routing.md:275. No Edge.Cuts handling in
  the command path — `obstacles_from` is segments/vias/pads only
  (pcb_model.py:1243-1257); the only outline in the tree is a payload-side
  bbox the command layer never sees. Stage-5 (zoom-out finding 2) recommended
  the one-line alternative; the section kept the outline clamp — the one
  place it adds scope beyond the brainstorm. Shove amounts are
  clearance-scale by construction (editor.ts:593).
- **Finding & Recommendation:** clamp |dx|,|dy| to a few mm at the existing
  `_num` bounds (view_commands.py:48-53; today the absurd ±10000 mm), and
  record Edge.Cuts containment as a known gap next to the zones note.

### M7 — [Major] The shove-consent clause is missing from the interaction contract

- **Evidence:** phase4-board-rules-routing.md:276-281; the brief's Key
  Decision 3 (merge2-walkaround-shove-brief.md:105-106) is the whole consent
  model; editor.ts:604 ("shoved a … track aside — click to commit") is its
  only trace in code. Stage-5 zoom-out finding 3 asked for one sentence; the
  section under review is unchanged.
- **Finding & Recommendation:** item 3 lists triggers but never states that
  a shove is committed only by the explicit click on the flagged route. An
  ordinary corner click that silently rewrites another net's copper is the
  contract's core risk (Stage-5 design-critic M6). One sentence closes it.

### M8 — [Major] `check_unlocked` is a correct addition, but its force semantics are unstated and the shove carrier is still cmds[0]

- **Evidence:** phase4-board-rules-routing.md:274. Today's shove path never
  checks locks (view_commands.py:279-310 — an agent can move a locked track),
  so the addition closes a real hole. But `check_unlocked` takes `force`
  (view_commands.py:229-237), so a `force:true` add-track would shove a
  locked track anyway. Separately, the client attaches the shove to `cmds[0]`
  (editor.ts:673), which can be an add-via — `_add_via` never reads `shove`
  (view_commands.py:432-442) — so the previewed shove silently vanishes from
  the commit.
- **Finding & Recommendation:** a shove of a locked track must refuse
  regardless of force (pcbnew never moves locked tracks); and the server must
  reject `shove` on any op other than add-track, while the client attaches it
  to the add-track command of the run whose leg triggered it.

## Nits

### N1 — [Nit] The spatial-index trigger still has no number
phase4-board-rules-routing.md:284-285 — no ms budget, no fixture name
(Stage-5 zoom-out 5 / comprehension N3 / design-critic M7 all asked for
≤16 ms on a named fixture). One number or "no spatial index this merge".

### N2 — [Nit] "Rule-sized vias" is merge-1 leftover verification riding the Playwright list
phase4-board-rules-routing.md:288-289 — via sizing is merge-1's row
(line 240); say it is leftover verification, not merge-2 scope (zoom-out
nit 7).

### N3 — [Nit] The latch fix is right but under-specified
phase4-board-rules-routing.md:280-281. Today `this.shove` is set once
(loop guard `!this.shove`, editor.ts:589) and never cleared while routing —
a route that later becomes clean still commits a shove, moving other-net
copper for nothing; `cancel()` resets it (editor.ts:683) but a blocker
disappearing does not. Item 3's "recomputed per pointer move and cleared
when the route is clean" is correct; add: cleared when the blocker
disappears, and the committed shove re-validated against the final
committed geometry, not the transient leg that triggered it.

### N4 — [Nit] Route gesture = N ledger entries; the "same ledger step" clause was dropped
The superseded step 10 pinned the shove to the add-track's own ledger step;
the new section says nothing about ledger granularity. Today a multi-run
route is N `m.edit` entries (finish() → N commands, view_commands.py:194-198)
and the shove lives in the first — one undo does not restore the pre-route
board, and partial undo leaves the moved track without its route
(Stage-5 design-critic N13). Related to B3; state the granularity decision
with it.

## Tally

- Blockers: 4 (B1 anchor-snapped endpoints committed, B2 string-pull cannot
  enforce 45°, B3 all-or-nothing without mechanism or layer, B4 dropped
  moved-vs-new-route cross-check)
- Majors: 8 (M1 finish-path inventory, M2 no reusable primitive + force
  entanglement, M3 guard detection unspecified, M4 diagonal semantics,
  M5 2x cap, M6 outline clamp machinery, M7 consent clause, M8 lock force
  semantics + shove carrier)
- Nits: 4 (N1 perf number, N2 via leftover, N3 latch spec, N4 ledger
  granularity)
