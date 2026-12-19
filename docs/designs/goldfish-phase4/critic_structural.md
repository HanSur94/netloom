# Structural Review — phase4-board-rules-routing.md (lines 1-185)

Persona: egm-structural · Standard: feature-spec-standard · Mode: REVIEW · 2026-10-25

Scope: docs/designs/phase4-board-rules-routing.md:1-185. Findings ordered by severity.

---

## BLOCKER

**B1 — Missing mandatory "Risks & Limits" section.**
- Evidence: docs/designs/phase4-board-rules-routing.md:158-186 (§6 Alternatives Considered runs straight into §7 Detailed Implementation Plan; no risks section exists anywhere in the 278-line file).
- Rationale: The standard states the spec "must explicitly call out its own constraints" — failure modes, security implications, scalability limits, and mitigations. Risk-shaped content is scattered (approx flag at :110-112, degrade-to-DEFAULTS at :106-112, single-level shove ceiling at :40-41, Node 25 build break at :126) but never consolidated into a Risks & Mitigations section. A fresh reader cannot see the consolidated risk posture the standard requires.

## MAJOR

**M1 — Parity-row check-off contradicting the merge split and the doc's own non-goals.**
- Evidence: phase4:60 (Goal 6: "Parity doc rows 58-61 checked off") vs phase4:232-234 (step 7 ticks rows 58-61 "after merge 1 lands", but walkaround — parity row 61 — is merge 2 per phase4:40-42) vs phase4:258 (step 13 checks off "rows 61-62", where parity row 62 is differential pairs — explicitly a non-goal at phase4:65). Parity doc netloom-v6-parity.md:57-62 confirms rows 58=clearance, 59=width/via, 60=drag, 61=walkaround, 62=differential pairs.
- Rationale: Three different row ranges for the same claim. Line 60 is correct; §7.7 ticks a merge-2 row after merge 1, and §7.13's "61-62" would mark differential pairs done, contradicting the stated non-goal. Following the checklist as written corrupts the parity doc.

**M2 — "currently session: null" misdescribes the ledger state.**
- Evidence: phase4:123-124 vs scripts/netloom/edit_session.py:50-53,115 and scripts/netloom/view_commands.py:280,348.
- Rationale: Ledger entries carry a "session" field that resolves to "default" (or the active state) when nothing is passed; view_commands passes no session to m.edit, so entries are attributed "default", never null. The claim is factually wrong about the code. The proposed fix direction (thread the acting session/agent id from the API layer) remains correct, but the as-is state must be described accurately.

## NIT

**N1 — Diff size off by one.** phase4:24-25 says "+458/-40"; git diff --stat shows "12 files changed, 459 insertions(+), 40 deletions(-)". Stale by one insertion.

**N2 — "Four disagreeing default constants" count not derivable.** phase4:101-102. Code shows at least five track-width sites: web/src/api/client.ts:54 (0.2), web/src/pcb/editor.ts:16,228,485,521 (0.25 x4), scripts/netloom/view_commands.py:236 (0.25). Either name the four, or drop the count.

**N3 — "client.ts" has no path.** phase4:102. The file is web/src/api/client.ts; web/src/pcb/client.ts does not exist. §7.4 names it correctly; the in-range mention is ambiguous.

**N4 — walk.ts header claim is loose.** phase4:135-136 says the ponytail header documents "the single-level ceiling and the 40k-node board bound". The header (web/src/pcb/walk.ts:4-6) says "limited to `maxExpand` nodes" (constant 40000 at walk.ts:42) and does not mention single-level; "single-level shove plan" lives in a separate comment (walk.ts:1). True in substance, imprecise as cited.

**N5 — Parity-contract quote drops a clause.** phase4:33-35 omits "UI in both editors where it applies" from the phase contract (netloom-v6-parity.md:80-82). Minor drift, no contradiction.

**N6 — Oracle error-name claim unverified.** phase4:121-122 asserts the violation flags `tracks_crossing` "(name per the CLI's report format)". kicad-cli 10.0.6 is installed, so the oracle test will pin this anyway; the hedge in the design doc is fine but the name is currently asserted, not demonstrated.

---

## Verified consistent (no findings)

- Section set and order (Problem / Overview / Goals / Non-Goals / Technical Plan / Alternatives) matches the standard's required sequence; Overview is an allowed extra. H1→H2→H3 hierarchy is unbroken; sections numbered 1-6 sequentially. Code fences balanced (:77-86, :147-155); no tables in range.
- Goals are testable: G1 via the preview==enforcement acceptance (:104-105), G2/G3 via byte-exact undo oracles and e2e, G4 via kicad-cli oracle tests, G5 via named suites (web/package.json: build = "tsc --noEmit && vite build", test = "vitest run"), G6 via parity ticks.
- File references resolve: scripts/netloom/board_rules.py exists (421 lines, untracked — matches :24,:88), web/src/pcb/walk.ts exists (untracked), view_api_v1.py imports board_rules (:56, :169), view_commands.py has _route_check (:102) and _drag_track (:287), netloomcore/sexpr.py and pcb_model.py exist.
- DEFAULTS uses the "name" key (:31-37 of board_rules.py) with values 0.2/0.2/0.6/0.3 — matches the fixed `class`/`name` bug note (:27-28) and §7.1.
- board_rules.py conditions over NetClass/NetName/Layer/Type with last-match-wins (:9,:13,:325-326 of the file) — matches :88-93. summary() emits classes/custom/by_net/layer_rules (:355-356) — matches :92-94.
- Status claims: pytest collects 209/209 (:28-29); kicad-cli 10.0.6 present; existing e2e width-preset and D-drag specs exist (web/e2e/routing.e2e.ts:3,:22 — matches :141-143).
