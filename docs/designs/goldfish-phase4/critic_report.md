# Stage 7 — Critic Review, consolidated

Reviewers: egm-design (feature-spec-standard), egm-structural (feature-spec-standard), egm-style.
Range: docs/designs/phase4-board-rules-routing.md lines 1-185. 2026-10-25.

## 🔴 Blockers

1. **Per-net clearance is wrong — KiCad resolves per pair.** Clearance is
   resolved against the target net only (board_rules.py:331, view_commands.py:121-128,
   editor.ts:217). KiCad DRC takes the max of both nets' clearances for a pair.
   Preview and server can agree with each other and still accept copper that
   kicad-cli rejects — the design's own oracle goal fails. Fix in the design:
   clearance = max(target_net, obstacle_net) per pair.
2. **Via clearance checks one layer; drill/hole unmodeled.** view_commands.py
   via check passes layer=t['layer'] only; B.Cu track within clearance of an
   F.Cu via passes; no drill clearance. Fix: via checks both layers + hole.
3. **Missing mandatory Risks & Mitigations section.** feature-spec-standard
   requires explicit constraints/failure modes; the doc has none (only
   scattered ponytail comments).

## 🟡 Major

- Unsupported custom rules (hasNetclass, regex, inequalities) dropped silently
  (board_rules.py:262-264) while the server still enforces the reduced set;
  approx-flag plumbing unspecified (who reads it, what the client shows).
- layer_rules payload is net-blind (board_rules.py:348-370): compound
  layer+netclass conditions leak to all nets in client preview — violates
  'preview equals server'.
- D-drag neighbor re-posturing unspecified (view_commands.py:316-337 moves
  only shared endpoints, breaking 45s); grab point missing from the command
  schema; goal 2 unverifiable as written.
- Shove translates whole tracks (walk.ts:18-29) and can detach pad/via
  endpoints — silent open circuit, no DRC backstop; design only cross-checks
  clearance.
- Walkaround 'collinear merge' cannot produce 45-degree postures;
  corner-cutting diagonals need re-validation or committed routes violate DRC.
- Parity-row contradiction: goals say rows 58-61, merge 1 ticks 58-61
  (walkaround is merge 2), merge 2 ticks 61-62 (row 62 = differential pairs,
  a stated non-goal). Rows are: 58 clearance, 59 width/via, 60 drag, 61
  walkaround/shove.
- Attribution claim misdescribes the code: the doc says ledger entries are
  'session: null'; edit_session.py:50-53,115 shows entries get 'default'.
  Goal 5's attribution work item needs the real current state.
- Style (5): 'D-drag', 'ledger', 'the L-item', 'review swarm', 'brainstorm
  review' never defined; usage-frequency claim ('used most often') unverified
  and repeated.

## 🟢 Nits (22) — see critic_design.md / critic_structural.md / critic_style.md
