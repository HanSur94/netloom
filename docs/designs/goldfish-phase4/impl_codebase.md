# Implementation Readiness Review — phase4-board-rules-routing.md (lines 186–278)

Reviewer: egm-codebase-details (Mode: REVIEW). Date: 2026-10-25.
All evidence from the live tree at review time (uncommitted phase-4 work present).

## Findings (critique first)

### BLOCKER

**B1. Parity-doc row references are internally inconsistent and wrong.**
- Evidence: plan item 7 "tick rows 58–61" (target L232–234) vs item 13 "check off rows 61–62" (target L258–260) vs `docs/design/netloom-v6-parity.md:57–62`.
- Actual rows: 58 = clearance from rules, 59 = width/via size, 60 = drag track/via, 61 = walkaround/shove, 62 = differential pairs.
- Rationale: Merge 1 ticking "58–61" claims row 61 (walkaround/shove), which is Merge-2 scope. Merge 2 "checking off rows 61–62 (walkaround/shove…)" claims row 62, which is differential pairs — explicitly a phase-4.x non-goal (target L65–66). An implementer executing literally either ticks walkaround/shove before it ships or ticks differential pairs that never land. Both ranges must be fixed before execution (merge 1: 58–60; merge 2: 61 only).

### MAJOR

**M1. "Ledger attribution, currently `session: null`" is false.**
- Evidence: `scripts/netloom/edit_session.py:234–239` (`self.session = session or self._active_session() or "s-" + uuid4().hex[:8]`), `:252–255`, `:98–119` (push_entry writes `"session": session`); `scripts/netloom/view_api_v1.py:702–709` (apply_commands passes no session/actor into `view_commands.apply`).
- Rationale: Ledger entries written via the API carry a random `s-<hex8>` session (or the persisted state-file session), never `null`. The actual gap is that the API never passes an acting identity — body `actor` is consumed only by `write_attributed` (view_api_v1.py:685) for _WRITERS, not by the edit commands. The fix direction in item 2 is right but the parenthetical misdescribes the code, and the plan leaves the mechanism undecided (which body field, which call chain, which ledger field — "session" vs a new "agent" key; note `push_entry` writes no agent field at all and `_activity_actor` at view_api_v1.py:249 already reads `row.get("agent") or row.get("tool")`, suggesting "agent" is the expected key). Zero-decision rule violated.

**M2. Item 3 states `_route_check` "consumes the attached `doc.rules`" — it does not.**
- Evidence: `scripts/netloom/view_commands.py:102–133`; the only rule lookups are `board_rules.clearance_for(project, net, None, "via")` (L121) and `board_rules.clearance_for(project, net, layer)` (L125). No reference to `doc.rules` anywhere in view_commands.py.
- Rationale: Server enforcement resolves via the module-level RuleSet cache (`board_rules.py:387–405`), not via the payload `attach()` stamps on the document (view_api_v1.py:169). Both happen to share one cache so the "one truth" outcome holds, but an implementer told `_route_check` consumes `doc.rules` will look for a call chain that doesn't exist. The parenthetical "(unchanged)" is doing the real work; the mechanism clause is fabricated.

**M3. Item 5 describes work already done; the real remaining divergence is elsewhere and bigger than stated.**
- Evidence: `web/src/pcb/editor.ts:196–222` — `ruleFor` already looks up `scene.doc.rules.by_net`/`defaults`, `clearanceFor` already looks up `layer_rules`. The client already consumes the server payload.
- Rationale: The remaining "one truth" work is only deleting fallback constants — but the plan's inventory of the divergence is incomplete: in addition to `editor.ts:16` (DEFAULT_RULE, track_width 0.25), `editor.ts:228` and `:485/:521` (hardcoded 0.25), `client.ts:54` (DEFAULT_RULE, 0.2), there is a **server-side** hardcoded default the plan never names: `view_commands.py:236` (`_num(cmd.get("width", 0.25), …)`) — the server's own add-track default width (0.25) disagrees with `board_rules.DEFAULTS["track_width"]` (0.2, board_rules.py:34). Mirroring `board_rules.DEFAULTS` into `web/src/pcb/rules.ts` (item 4) fixes only the client; the server constant survives and the acceptance criterion "client preview == server enforcement" (L267–268) can still drift. Item 5 also claims "via preview shows the resolved diameter before commit" as future work; the diameter is resolved (editor.ts:522) but never shown before commit (status hint L528 shows track width only).

**M4. Merge 2 overstates remaining work — shove and walkaround are already implemented and tested; an implementer risks duplicate implementation.**
- Evidence: server shove exists with one-ledger-step recording and undo test: `view_commands.py:234–284` (`shove:` handling, `m.edit("route-track", ops)`, `out["shoved"]`), `tests/test_routing_commands.py:57–76`. Client walkaround + shove already live: `editor.ts:565–569` (live walkaround detour), `:575–594` (single-level shove plan + status), `:490`.
- Rationale: Item 10's "shoved tracks are recorded in the same ledger step" and "undo restores byte-exact" clauses are already true (undo test exists, though via track-count equality, not full-file equality). Item 11's "walkaround/shove status" already exists as status text. The genuinely missing pieces are narrower: shoved-track cross-check (all targets are uuid-exempted in `_route_check`, view_commands.py:113–114, so shoved tracks are never checked against each other or the new route), heap + spatial index + 45-degree post-processing in walk.ts, shove displacement rendering (render.ts/scene.ts have no shove code), and the DRC/Playwright oracles. The plan should be rewritten as "extend existing shove", not "add shove".

**M5. "pytest is green (209/209) as of 2026-10-25" is refuted: 1 failure at review time.**
- Evidence: `python3 -m pytest tests -q` → `1 failed, 208 passed`; failure is `tests/test_view_commands.py::test_erc_positions_land_on_pins` (L263: ERC positions arrive as `10160.0/6477.0` vs expected mm-scale `101.6/64.77` — a 100× unit-scale mismatch consistent with kicad-cli 10.x report format drift; the installed kicad-cli is 10.0.7, see N2).
- Rationale: The acceptance checklist (L265–266) requires pytest green on both merges, and item 0 says "each item leaves the suite green" — the suite starts red through no fault of the plan, and the plan neither mentions nor schedules the fix. An implementer following the plan will hit this on the first run and have to make an out-of-plan decision.

### NIT

**N1.** Item 9 says to keep "the `# ponytail:` single-level / 40k-node ceiling comment" — `walk.ts:4–6` documents the 8-direction A* and `maxExpand` (40000, L42) but says nothing about the single-level shove ceiling. The comment to keep doesn't exist as described.
**N2.** Item 6 says kicad-cli "is present on this machine: 10.0.6" (L229); actual: `kicad-cli version` → 10.0.7. The stale version also hints at why M5's ERC test drifted.
**N3.** §1 claims "+458/-40" (L24); `git diff --stat` shows 459 insertions, 40 deletions. Trivial, but the doc's whole pitch is precision.
**N4.** Plan asks for work already in tests: item 6's "byte-exact undo equality" for D-drag exists (`test_routing_commands.py:107`); item 3's "old plumbing tests … get explicit `force: true`" is already done (`test_view_commands.py:211–212`, committed-in-working-tree diff). Also `_drag_track` already translates endpoint-attached vias axis-aligned (view_commands.py:339–346); only standalone via-drag is new.
**N5.** Item 8: "`docs/designs/goldfish-phase4/` stays tracked (review record)" — the directory is currently untracked (`?? docs/designs/` in git status), as is the target design doc itself. It will be tracked by the merge, but "stays tracked" misstates the present.

## Confirmed correct (spot-check summary)

- Both named bug fixes are in the tree: `import board_rules` at `view_api_v1.py:56` (used at L169); `DEFAULTS` has the `"name"` key (`board_rules.py:31–37`) with values 0.2/0.2/0.6/0.3.
- `board_rules.py` exists, untracked, 421 lines (doc L88 exact). `_load` degrades instead of raising (L286–310); `sources` records what parsed; `approx` does NOT exist yet in `summary()` (L334–359) — matches the plan treating it as new work; custom rules with unsupported conditions are currently dropped silently (L259–265).
- `attach(root, doc)` is called OUTSIDE `document()`'s try/except (`view_api_v1.py:163–169`), so item 2's wrap remains genuine work.
- `_drag_track` currently translates diagonals freely (`view_commands.py:302–303`), no split-at-grab; one-ledger-step undo — matches §3.
- `walk.ts` (untracked, 93 lines): open set is a re-sorted array (`walk.ts:57–63`), NO heap, NO spatial index, NO 45-degree post-processing, maxExpand=40000 — matches item 9's premise.
- Client-side default constants exist: `client.ts:54`, `editor.ts:16`; `web/src/pcb/rules.ts` does not exist — item 4 accurate.
- `tests/test_board_rules.py` (untracked, 5 tests) lacks the no-.kicad_pro, broken-.kicad_dru and approx cases — item 6 accurate. `tests/test_routing_commands.py` (untracked) exists. `tests/test_view_commands.py` exists (tracked, modified). `web/e2e/` spec suite exists including `routing.e2e.ts` (untracked) with the width-preset and D-drag specs — item 6's "extend existing specs" accurate. `tests/test_drc_oracle.py` does not exist — "NEW" accurate.
- `.gitignore` lacks `.gjc/`, `*.lck`, `.netloom-inbox/`, `sim/derived/` while that junk is untracked in the tree — item 8 accurate.
- Parity doc exists at `docs/design/netloom-v6-parity.md` (131 lines); rows 58–60 match the stated features (row 62 mismatch handled in B1).
- Editor.ts sends `force: true` only on drag-track (`editor.ts:351–352`), not on add-track/add-via commits (`:660–662`) — item 5's "keep force only on user gestures" consistent.

## Counts

Blocker: 1 · Major: 5 · Nit: 5
