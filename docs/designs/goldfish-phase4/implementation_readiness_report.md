# Stage 9 — Implementation Readiness Test, consolidated

Reviewers: egm-implementation-readiness, egm-codebase-details, egm-style.
Range: docs/designs/phase4-board-rules-routing.md lines 186-278. 2026-10-25.

## 🔴 Blockers (plan not executable as written)

1. **Plan ignores the design's own later findings.** Per-pair clearance
   (zoom-out M1), the per-(net,layer) payload redesign (M2), and the
   dropped-rule 400 refusal (M3) are named in the goals/checklist but no
   step implements them; step 3 says `_route_check` 'unchanged', step 5
   keeps the lossy by_net/layer_rules schema. Internal contradiction.
2. **Merge-2 interaction contract undefined.** No trigger, no `shove:`
   schema, no fallback chain — steps 9-13's Playwright tests have nothing
   to drive.
3. **Parity rows wrong everywhere.** Step 7 ticks 58-61 (row 61 =
   walkaround/shove, merge 2); step 13 ticks 61-62 (row 62 = differential
   pairs, a stated non-goal). Correct: merge 1 = 58-60, merge 2 = 61.
4. **Plan restates already-done work as fresh.** The two root-cause fixes
   are IN the tree (import at view_api_v1.py:56; DEFAULTS name key at
   board_rules.py:31-34). Worse: codebase audit finds merge 2 mostly
   implemented — server shove + one-step undo tested
   (view_commands.py:234-284, test_routing_commands.py:57-76), walkaround
   + shove live in editor.ts:565-594. The plan overstates and misplaces
   the remaining work; it must be rewritten as a delta list.
5. **Suite-green claim refuted.** Latest run: 208 passed, 1 failed
   (`test_erc_positions_land_on_pins`, 100x ERC unit drift vs kicad-cli
   10.0.7). Earlier run was 209/209 — environment/version drift. Plan
   must handle a red start.

## 🟡 Major (16)

- `_route_check` claim false: view_commands.py:102-133 resolves via
  `board_rules.clearance_for(project, ...)`, never reads `doc.rules`.
- 'session: null' attribution wrong twice over: edit_session.py:238
  generates random `s-<hex8>` sessions; view_api_v1.py:709 passes no
  actor into apply. Mechanism still undecided.
- 5th divergent default constant: view_commands.py:236 server width 0.25
  vs DEFAULTS 0.2 — 'one truth' work misses it.
- Via two-layer + drill, shove endpoint guard (open circuit), and the
  45-degree transform are missing or named-impossible ('collinear merge'
  cannot produce 45s).
- D-drag grab point not in the command schema.
- Style: 'ledger', 'collinear merge', 'nearest-neighbour', 'uuid-exempted
  cross-check' undefined; '400-refusal behavior change' referenced but
  never stated; '(untracked, exists)' test files assume the author's
  working tree with no git-add/commit step.

## 🟢 Nits (20) — see impl_readiness.md / impl_codebase.md / impl_style.md

## Verdict

Not ready. The plan needs one rewrite pass as a DELTA against the live
tree (what's already there vs what's left), absorbing the stage 5-9
findings, before implementation starts. The architecture survives; the
document doesn't yet describe it.
