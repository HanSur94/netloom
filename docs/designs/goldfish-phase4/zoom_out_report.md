# Zoom Out Review — phase4-board-rules-routing.md

Persona: egm-zoom-out (Skeptical Architect) · Mode: REVIEW · Date: 2026-10-25
Standard: Zoom Out Standard (root problem, simplicity, anti-weeds, YAGNI, leverage existing)

## Context sufficiency: PASS

The document states the root problem (preview diverges from project rules; D-drag
and blocked routes are the two daily interactions), goals, non-goals, rejected
alternatives, and acceptance criteria. Root-problem focus is right: one server-side
resolver, kicad-cli DRC as authority, oracle tests. Non-goals (differential pairs,
cascade shove, full condition grammar) are correctly deferred. No blocker on context.

## Verified facts (claims checked against the live tree)

- Uncommitted phase-4 work exists as described: board_rules.py (421 lines), walk.ts
  (93 lines), tests/test_board_rules.py, tests/test_routing_commands.py untracked;
  14 modified tracked files. Verified via `git status`.
- pytest: 209/209 passed (ran it: 209 passed in 82.53s).
- kicad-cli 10.0.6 present; active Node is v22.23.1.
- walk.ts: open set is a sorted array re-sorted per expansion (line 63), 40k
  maxExpand ceiling + `# ponytail:` header, no 45-degree post-processing. Claims accurate.
- scene.ts `_clearanceScan` linearly scans all footprints/pads, tracks, vias per
  call (no index); the walkaround blocked callback calls it per A* neighbor. Accurate.
- `_drag_track` (view_commands.py:287) translates diagonals freely (the else branch),
  constrains axis-aligned segments, moves endpoint vias. Accurate.
- `_route_check` (view_commands.py:102) exempts obstacles by target uuid only.
  The cross-check gap is real.
- Ledger `session` is written as None (no threading of session/agent anywhere in
  view_api_v1.py / view_commands.py; push_entry stores what it gets). "session: null"
  claim accurate.
- `attach()` at view_api_v1.py:169 sits OUTSIDE document()'s try/except (which wraps
  only `loader(path)`). The remaining change is real.

## Findings

### 1. [Major] Scope inflation — the plan re-describes work already in the tree
Affected scope: §5 merge-1 items 1 & 5; merge-2 item 10; also §2 "Merge 1/2" framing.
One-resolver/summary payload, client `ruleFor/clearanceFor` reading `doc.rules`, and
server-side shove recording (route-track op, moved list, same ledger step) all exist
in the uncommitted tree — verified at board_rules.py:334 (summary), editor.ts:197-221
(payload lookups), view_commands.py:242-283 (shove list, len<=16, route-track op).
The honest remaining deltas are: the `approx` flag, moving attach() inside the
try/except, deleting the divergent client fallback constants, the shove exclusion-set
cross-check (a few lines in `_route_check`), D-drag slide semantics, and walk.ts
post-processing. As written, the swarm re-reviews shipped code and the plan implies
larger, riskier merges than reality. Rewrite §5 as a delta list; the smaller the
claimed diff, the smaller the review surface and the merge risk.

### 2. [Major] Spatial index over obstacle segments is premature optimization
Affected scope: §5 merge-2 item 6.
walk.ts is bounded (maxExpand=40000 on a 0.25 mm grid) and the ceiling is already
documented in the `# ponytail:` header. Real detours expand hundreds to low
thousands of nodes; the O(E² log E) sort cost is worst-case math, not a measured
bottleneck. The per-neighbor scan has a small constant (scene.ts `_clearanceScan`).
No TS spatial structure exists anywhere in web/src (verified by grep), so this is
new structure code with no client-side precedent. Lazy path: ship with the ceiling
comment; if a real board janks, the ~10-line bbox prefilter over obstacles in the
blocked callback (or a coarse cell bucket mirroring the house `_EdgeGrid` pattern
in netloomcore/board/connectivity.py:117) captures nearly the whole win. The binary
heap (<=25 lines, bounded) is defensible; the index is not. "Fixed before it ships"
should read "fix when measured".

### 3. [Major] Split-at-grab in D-drag is unverified parity scope
Affected scope: §5 merge-1 item 3.
Parity row 60 (netloom-v6-parity.md:60) requires only "drag track segment keeping 45°
(D), drag via". Split-at-grab is not in the row, and the design asserts pcbnew
behavior without an oracle — while phase 1 established the house pattern of
pcbnew-behavior oracles (rotation, SetLocked). Slide with nearest-neighbour posture
plus via drag satisfies the row today; split-at-grab adds segment splitting to the
most-used interaction and to the ledger ops with no evidence pcbnew does it. Do
slide first; add split-at-grab only when an oracle (or pcbnew trace) demonstrates
the divergence.

### 4. [Nit] "Four disagreeing default constants" is imprecise
Affected scope: §1, §5 merge-1 item 1.
Verified sites: editor.ts:16 (width 0.25, clearance via CLEARANCE=0.2),
client.ts:54 (0.2/0.2/0.6/0.3), board_rules.py:31-35 (0.2/0.2/0.6/0.3), plus the
hardcoded 0.25 in `netWidth()` (editor.ts:228). That is three sites, one real
disagreement (track width 0.2 vs 0.25) and one hardcoded heuristic — not four
disagreeing constants. Also "the client stops re-deriving rules" overstates the
remaining work: ruleFor/clearanceFor already read the server payload; what remains
is deleting the fallback constants and the widthOverride preset path.

### 5. [Nit] The TS mirror module re-introduces the drift class this phase fixes
Affected scope: §5 merge-1 item 4.
`web/src/pcb/rules.ts` mirroring `board_rules.DEFAULTS` creates a second
cross-language source of truth — precisely the divergence class that motivated
"one resolver". `summary()` already ships `defaults` in the payload; the client
should treat the payload as the only truth and keep at most one pre-load fallback
constant. If the mirror survives, add a test asserting the two sets agree.

### 6. [Nit] Oracle test should reuse kicad_drc.py instead of a second report parser
Affected scope: §5 merge-1 item 4 (test_drc_oracle.py).
scripts/netloom/kicad_drc.py already parses the kicad-cli DRC report (flatten()/main,
lines 33/49). The new oracle test should shell out and hand the output to the
existing parser; asserting on a hand-parsed `tracks_crossing` "name per the CLI's
report format" is exactly the drift risk the phase is meant to eliminate.

### 7. [Nit] `approx` flag is dead payload until the client renders it
Affected scope: §5 merge-1 items 2 and 5.
The flag exists so "the client can show approximate rules", but no merge-1 client
item wires it into the UI (item 5 mentions only lookups and the via preview).
Either specify the UI surfacing or drop the flag until it is consumed. Keep the
server-side degrade-to-defaults regardless — that part is the actual fix.

## Summary

0 blockers. Root problem and phase split are sound; every factual claim checked
against the tree held up (including pytest 209/209, which I re-ran). The main
deficits are altitude-level: the plan describes work that is already in the tree
as if it were still to do (findings 1, 4), pre-builds a spatial index with no
measurement (2), and asserts pcbnew parity semantics without an oracle (3). The
smallest correct merges are smaller than the document currently claims.
