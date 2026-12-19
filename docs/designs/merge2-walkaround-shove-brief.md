> Superseded 2026-10-26 by the authoritative merge-2 section in
> docs/designs/phase4-board-rules-routing.md (§8) after the Stage 5-9
> review; kept as the brainstorm record. The 2x cost cap, outline
> clamp, and V-as-finish-path statements below were rejected.

# Merge 2 — Walkaround + single-level shove (concepts brief)

* **Author:** ultracoder (EGM brainstorm)
* **Date:** 2026-10-25

## Overview

Second and final merge of parity phase 4 (board rules + routing). With merge
1 landed (rules end to end, pair-clearance enforcement), the router needs the
two blocked-route behaviors pcbnew users reach for: walk around existing
copper (A* detour) and, failing that, push exactly one blocking track aside
(single-level shove, cascade explicitly deferred). The scope lever is
decided: single-level shove, no cascade (user, 2026-10-25).

Much is already in the tree from merge 1's review: walkaround + shove are
wired in `editor.ts`, the server records shoved tracks in the same ledger
step and undo is tested. This merge is the *correctness and hardening* pass,
not a greenfield build.

## Analysis

Goldfish swarm (6 lenses, 2026-10-26) reviewed this brief + the live tree.
The brief's framing ("wired, hardening only") was wrong in two places and one
line item was unbuildable. Verified accurate: A* re-sort per expansion
(walk.ts:63), full-board scan per neighbour, raw 8-dir staircase output,
single-ledger-step shove recording, uuid-exempt targets.

Convergent corrections:

- **The detour is preview-only.** Clicks commit `posture()` legs, not
  `this.live` (editor.ts:533-535); anchor-finish/dblclick bypass it. The
  committed route today is the staircase, verbatim — up to MAX_POINTS=256
  overflow. The commit path is the first thing to fix: all finish paths
  commit the displayed route.
- **Per-diagonal server re-validation is deleted.** No validate endpoint
  exists; HTTP per diagonal per pointer-move under the global lock is worse
  than the jank it fixes, and it re-creates merge-1's preview/enforcement
  drift. Client validates diagonals via the pair-aware `scene.clearance`
  (merge-1 payload); `_route_check` stays commit-time authority.
- **Server shove schema contradicts the contract.** It accepts up to 16
  entries including vias; the contract is exactly one track. Cap
  `len(shove) <= 1`, tracks only — the "cross-check shoved tracks against
  each other" task then disappears.
- **Whole-track shove opens circuits.** Translation detaches pad/via
  endpoints AND mid-run same-net joints; fully guarded it degenerates to
  floating stubs. The shove primitive becomes `_drag_track`'s
  neighbour-following guarded segment move, server-side, on track and via
  targets alike.
- **Stale-shove latch.** `this.shove` is set once in `move()` and never
  cleared or recomputed against the final legs — an unsolicited board edit
  the server accepts. Recompute per move, clear when clean.
- **Trigger rule needs a cost cap.** Absurd 100 mm walkarounds must not
  preempt shove/refusal; and shove modifies another net's copper, so it
  engages only on explicit click-to-commit of the flagged route.
- **Safety gaps at the trust boundary:** shove bypasses `check_unlocked`
  (locked copper movable), dx/dy bounded only by ±10000 mm with no
  Edge.Cuts check (one call moves another net's track off-board), and
  `finish()`'s batch is sequential — a late refusal leaves a partial route
  persisted. Batch must be all-or-nothing.
- **Zones are invisible to both clearance stacks** (scene + pcb_model) —
  walkaround will route across filled zones. Out of scope here (zones are
  phase 5) but documented.

## Goals vs. Non-Goals

* **In-Scope Goals:**
  1. **Commit path**: every finish path (click, Enter, V, anchor-finish)
     commits the displayed route; 45-degree post-processing as greedy
     string-pulling over the existing `blocked` closure + `posture()`
     semantics — no new validation machinery, no staircases.
  2. **Walkaround**: binary heap open set, bbox prefilter for neighbour
     checks (spatial index only when a named perf fixture measures the
     pointer-move handler over budget), 40k-node ceiling documented.
  3. **Shove**: server schema = exactly one track entry; primitive =
     neighbour-following guarded move; endpoint guard server-side for
     track and via targets (pad/via-attached endpoints refuse the shove,
     not the route); `check_unlocked` on the target; displacement
     clamped to the board outline.
  4. **Interaction contract**: walkaround triggers when a detour exists
     within the node bound AND costs <= 2x the straight-line length;
     shove only when walkaround fails and exactly one axis-aligned
     blocker passes the guard; otherwise 400 refusal, file untouched.
     Shove latch recomputed per pointer move, cleared when the route is
     clean. `finish()` commits all-or-nothing.
  5. **Verification**: unit tests (heap output, posture output, guard
     refusals, byte-exact shove undo oracle = full-file equality);
     kicad-cli DRC oracle (detour DRC-clean); Playwright for walkaround,
     shove, rule-sized vias, and the shove preview/status UI.
  6. **Docs**: parity row 61 ticked (single-level with the documented
     ceiling), phase-4-done paragraph, `netloom` seams re-synced,
     zones-blindness recorded as phase-5 scope.
* **Out-of-Scope Non-Goals:**
  - Cascade shove, differential pairs, length tuning (phase 4.x).
  - Zone-aware routing (phase 5); spatial index until the perf fixture
    proves need; autorouter UI.

## Key Decisions & Staging

1. This brief supersedes the merge-2 lines in
   `docs/designs/phase4-board-rules-routing.md` section 8 (steps 9-13);
   that doc gets a pointer line, killing the scope triplication.
2. Client validates, server decides: the pair-aware payload feeds the
   preview; `_route_check` is the only enforcement and runs once per
     commit.
3. Shove consent = the status line flags "shoved a <net> track aside —
   click to commit"; a bare route commit never moves other nets' copper.
4. Single-level shove with hard refusal is the shipped ceiling (user
   decision 2026-10-25); cascade is phase 4.x.
5. Work order: commit path + post-processing → shove schema/guard/
   primitive → trigger contract + latch → heap+prefilter → oracles +
   Playwright → docs.
