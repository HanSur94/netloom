# Goldfish Zoom-Out Review — merge-2 design section

Persona: egm-zoom-out (Skeptical Architect), Mode: REVIEW.
Target: `docs/designs/phase4-board-rules-routing.md` lines 259-293 (the
superseding merge-2 section) against the Zoom-Out Standard and the 6-lens
brainstorm (`docs/designs/goldfish-merge2/`, brief
`docs/designs/merge2-walkaround-shove-brief.md`). Code verified live at
`web/src/pcb/{editor,walk,scene}.ts`, `scripts/netloom/view_commands.py`,
`scripts/netloom/pcb_model.py`, `netloomcore/board/document.py`.

## Verdict

The section's skeleton is the right altitude: the per-diagonal server
re-validation and the shoved-track cross-check are correctly deleted (the
`len(shove) <= 1` cap replaces both), the commit-path fix commits
`this.live` at the shared finish points instead of patching each gesture,
and the shove primitive reuses `_drag_track`'s existing guarded
neighbour-following move (view_commands.py:324-391) instead of inventing a
second move. Spatial index and zones are correctly deferred. Four problems
remain: one guessed constant that removes existing capability, one piece of
new machinery where a one-line bound exists, one silently dropped contract
clause, and one unowned constant the walk.ts rewrite should pick up.

## Findings

### 1. [Major] The 2x detour cost cap is a guessed constant measured against the wrong baseline, and it will refuse legitimate detours
- **Evidence:** phase4-board-rules-routing.md:277 ("costs <= 2x the
  straight-line length"). The number originates as an example, not a
  derivation: design_critic.md M6 (goldfish-merge2/design_critic.md:127)
  writes "e.g. path length ≤ 2× direct distance", motivated by a 100 mm
  detour around a 1 mm blockage — a 100x case. The baseline is wrong too:
  the route being replaced is a two-leg 45-degree `posture()` path
  (editor.ts:467-477), which is already up to sqrt(2) (~1.41x) longer than
  the straight line, so the effective cap over committable geometry is
  ~1.41x. Walk.ts costs are Euclidean (walk.ts:85 `Math.hypot`, octile
  heuristic :52-56), and a detour to the end of a blocking run is commonly
  3-10x the straight line.
- **Rationale:** The cap converts capability the code already has (A* found
  a valid path within the 40k bound) into a 400 refusal, exactly in the
  common case walkaround exists for. pcbnew has no such cap. The contract
  also never says which length is measured (raw grid path vs
  post-string-pull path) or between which points. The problem the cap
  solves — absurd detours preempting the shove/refusal decision — is
  already solved by the trigger order plus the consent click (a user
  staring at a 100 mm detour does not click commit).
- **Fix:** make the cap advisory (order the offers: shove preferred under
  the cap, walkaround still committable) or raise it to a sanity bound
  (e.g. 10x) as a named constant with a one-line rationale. If it stays
  hard, state the measured quantity and endpoints.

### 2. [Major] "Displacement clamped to the board outline" buys new machinery where the brainstorm's one-line bound suffices
- **Evidence:** phase4-board-rules-routing.md:275. No Edge.Cuts or board
  graphics exist in the command path: `obstacles_from`
  (pcb_model.py:1243-1257, per design_critic.md M8) is segments/vias/pads
  only, and a repo-wide grep finds no Edge.Cuts handling in pcb_model.py or
  view_commands.py. The only outline in the tree is a payload-side bbox
  (`outline_bbox`, netloomcore/board/document.py:63,104,135), which the command
  layer never sees. The brainstorm offered the cheaper option first:
  "clamp |dx|,|dy| to a single-level-sane range (a few mm)"
  (design_critic.md:156-157). Shove amounts are clearance-scale by
  construction (`amount = req - hit.gap + 0.001`, editor.ts:593).
- **Rationale:** "Clamped to the board outline" implies parsing Edge.Cuts
  graphics and a containment test inside the trust boundary — new code, a
  new failure surface, and an undefined shape (bbox? polygon?) — to stop a
  corner case (a small shove near the board edge) that a magnitude clamp in
  the existing `_num` bounds (view_commands.py:291, currently the absurd
  ±10000 mm) closes in one line. This is the one place the section adds
  scope beyond the brainstorm.
- **Fix:** clamp |dx|,|dy| to a few mm at the existing validation point;
  record Edge.Cuts containment as a known gap next to the zones note, or
  add it only when a board demonstrates the miss.

### 3. [Major] The interaction contract drops the shove-consent clause, and item 5 tests a "shove preview/status UI" no work item owns
- **Evidence:** phase4-board-rules-routing.md:276-281 lists triggers and
  the latch fix but never states that a shove rides only an explicit
  click-to-commit of the flagged route — the brief's Key Decision 3
  (merge2-walkaround-shove-brief.md:105-106) and the existing status line
  (editor.ts:604) are the whole consent model, and design_critic.md M6
  flagged auto-escalation into other nets' copper as the contract's core
  risk. Separately, line 289 requires Playwright for "the shove
  preview/status UI" while no item builds or references preview rendering;
  the superseded step 11 scoped `render.ts`/`scene.ts` work
  (structural.md Finding 4) that this section neither keeps nor declares a
  non-goal.
- **Rationale:** The section claims to pin the contract Playwright will
  drive. An implementer reading only this doc learns when a shove triggers
  but not that committing it requires the flagged-route click, and a test
  author cannot tell whether "shove preview UI" is the existing status text
  or an unbuilt ghost of the displaced track. Silent scope drops between
  document revisions are how merges ship half a contract.
- **Fix:** one sentence in item 3 restating the consent gesture; one line
  in item 2 or the non-goals stating whether the render-layer shove preview
  is in or out.

### 4. [Major] The routing grid still has two owners, and the merge-1 client fallback constants survive unblessed
- **Evidence:** `grid = 0.25` default in walk.ts:41 and `GRID = 0.25` in
  editor.ts:15 — the detour lattice and the editor snap lattice must agree
  for "commit `this.live`" to be correct, and neither references the other.
  `CLEARANCE = 0.2` and `DEFAULT_RULE` (editor.ts:14-17, used at :220)
  persist after the merge-1 doc said the client stops re-deriving rules
  (structural.md Finding 5; merge-1 section 6 item 2,
  phase4-board-rules-routing.md:112-117).
- **Rationale:** The section rewrites walk.ts's internals (heap, prefilter,
  string-pulling) — the cheapest possible moment to give the grid one
  owner — and instead leaves the drift in place. The leftover clearance
  fallback is the exact bug class phase 4 exists to kill: a preview
  constant that can disagree with enforcement.
- **Fix:** one import (or a shared constant) for the routing grid; one
  sentence blessing or deleting the editor.ts fallback constants.

### 5. [Nit] The spatial-index condition still has no number
- **Evidence:** phase4-board-rules-routing.md:284-285 — "a named perf
  fixture measures the pointer-move handler over budget" names the
  mechanism but no threshold (comprehension.md M1, structural.md Finding 8
  both asked for a number).
- **Rationale:** Better than "measurably janks", but "over budget" without
  a ms value is still decided by whoever is tired that day. One number
  (e.g. pointer-move handler over 16 ms on the largest fixture board) or
  state "no spatial index this merge" outright.

### 6. [Nit] cmds[0] shove attachment is unaddressed
- **Evidence:** editor.ts:673 attaches the shove to the first command;
  `_add_via` never reads `shove` (view_commands.py:432-442), and no op
  rejects a stray `shove` field (design_critic.md M5).
- **Rationale:** The all-or-nothing `finish()` (item 3) and the per-move
  latch fix demote this from corrupt-copper to confusing-UX (preview
  promised a shove, commit 400s), so it no longer gates the merge — but
  the section pins the schema (item 2) without saying shove is only valid
  on add-track ops, which is one line of server validation.

### 7. [Nit] "Rule-sized vias" rides the Playwright list with no stated reason
- **Evidence:** phase4-board-rules-routing.md:288-289; via sizing is
  merge-1's row (phase4-board-rules-routing.md:240), and comprehension.md
  N1 flagged it as scope leakage.
- **Rationale:** Keeping the e2e coverage is defensible — it has to live in
  some merge — but the section should say it is merge-1 leftover
  verification, not merge-2 scope.

## Checked and found correct (no findings)

- Commit-path fix (item 1): `this.live` at all finish points plus greedy
  string-pulling over the existing `blocked` closure (editor.ts:577) is the
  root-cause fix at the shared point; no new validation machinery —
  `_route_check` stays the single commit-time authority
  (view_commands.py:314). Matches brainstorm zoom_out #1/#5 and
  design_critic B2.
- Shove schema/primitive (item 2): `len(shove) <= 1` + tracks-only deletes
  the cross-check task and the via branch (view_commands.py:303-309)
  cleanly; `_drag_track`'s guarded move exists and fits the perpendicular
  shove semantics (view_commands.py:335-345); endpoint guard and
  `check_unlocked` land at the right layer (the trust boundary, per
  zoom_out #3).
- Stale-shove latch, all-or-nothing finish (item 3): addresses
  design_critic M3 and codebase_details Major 5 at the right altitude.
- Supersession pointer (lines 261-263) kills the scope triplication
  (structural.md Finding 3). Zones to phase 5 and spatial-index deferral
  are the correct YAGNI calls.
