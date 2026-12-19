# Goldfish Review — Structural (Mode: BRAINSTORM)

* **Target:** `docs/designs/phase4-board-rules-routing.md` (phase 4: board rules + routing)
* **Plan compared against:** `docs/design/netloom-v6-parity.md`
* **Reviewer:** egm-structural · **Date:** 2026-10-25

## Verdict

Template compliance is fine: the brief has the full concepts_brief skeleton
(Title / Author / Date / Overview / Analysis / Goals vs. Non-Goals / Key
Decisions & Staging), heading hierarchy is clean (H1 → H2, no skips), and
every command and path it names exists in the tree (`add-track` with
`shove:`, `add-via`, `drag-track`, `_route_check`, `board_rules.py`,
`walk.ts`, `docs/design/netloom-v6-parity.md`, skill `netloom`). The problems
are in the WIP the brief describes: a dead request path, rule resolution
implemented twice and already disagreeing, and a staging order that puts
the phase's merge gate last. Zero blockers; five majors.

## Findings

### M1 — Brief's scope claim understates the WIP by ~2x
* **Severity:** Major
* **Evidence:** Brief (lines 15–18): "+458/-40 across `view_commands.py`, `view_api_v1.py`, `board_rules.py`, `walk.ts`, `editor.ts`, tests". `git diff --stat` returns exactly 458/40 — but it counts tracked files only. The new modules are untracked: `board_rules.py` (421 lines), `walk.ts` (93), `test_board_rules.py` (114), `test_routing_commands.py` (124), `routing.test.ts` (54), `routing.e2e.ts` (52) — ~858 lines outside the quoted number. The file list also omits `render.ts`, `scene.ts`, `index.html`, `styles.css`, `client.ts`, `types.ts`, `pcbWorkspace.ts` (~125 changed lines).
* **Rationale:** A reviewer reading this brief reconstructs half the review surface. The brief's own Analysis ("the work is already in the tree") contradicts the number it quotes for that work.
* **Requirement:** State the untracked additions separately or give the combined figure; list every changed file or none (point to `git status`).

### M2 — Rule resolution implemented twice (server + client) plus two fallback copies, already drifting
* **Severity:** Major
* **Evidence:**
  - Server: `board_rules.for_net()` evaluates the full condition AST per constraint (`board_rules.py:318-329`).
  - Client: `editor.ts ruleFor/clearanceFor` re-resolve from the shipped `layer_rules` / `by_net` payload (`editor.ts:196-221`).
  - Fallback constants duplicated: `board_rules.DEFAULTS.track_width = 0.2` (line 34), `client.ts normalizeBoard DEFAULT_RULE.track_width = 0.2`, `editor.ts DEFAULT_RULE.track_width = 0.25` (line 16), plus `_add_track`'s command default `width = 0.25` and `editor.ts` private `width = 0.25` (lines 485, 521). Same value, four homes, two different numbers.
  - Semantic divergence: `layer_rules` is built by `_literal_layer` (`board_rules.py:362-370`), which also extracts a layer from composite conditions (`&&` branch). A rule like `(condition "A.Layer == 'B.Cu' && A.NetName == 'GND'")` therefore applies client-side to **every** net on B.Cu (phantom clearance), while the server applies it to GND only. Preview and enforcement disagree — the exact failure mode goal 2 claims to close.
* **Rationale:** Two resolvers for the same rules means every future rule-surface change (zone rules, diff pairs, layer pairs) must be implemented twice and kept in sync by hand. It has already drifted before merge.
* **Requirement:** One source of truth. Either the client evaluates the same condition AST, or the server ships per-net-per-layer resolved values and the client stops re-resolving and drops its own `DEFAULT_RULE`/`CLEARANCE` constants.

### M3 — Goal 3 ("D-drag keeps 45-degree postures") is not what the in-tree code does
* **Severity:** Major
* **Evidence:** `_drag_track` (`view_commands.py` diff): axis-aligned segments get perpendicular-only motion, but diagonal segments fall through to `ddx, ddy = dx, dy` — free translation. A 45° segment dragged with an arbitrary (dx, dy) does not stay 45°; pcbnew's D-drag slides along the segment direction. The only test (`test_drag_track_keeps_neighbours_attached_and_undo_is_exact`) covers a horizontal segment; no test exists for a diagonal segment, and no oracle exists at all (see M4).
* **Rationale:** The brief states the goal without noticing the WIP implements a weaker behavior. "Posture" is the hardest part of D-drag and is currently unconstrained for diagonals.
* **Requirement:** Constrain diagonal drag to the segment direction (or name the simplification explicitly), and add a diagonal-segment test in the drag staging step.

### M4 — No kicad-cli oracle anywhere in the WIP; staging puts the merge gate last
* **Severity:** Major
* **Evidence:** `grep -c kicad-cli tests/test_routing_commands.py tests/test_board_rules.py` = 0. Staging step 5 places "oracles + Playwright" after all four feature steps. The parity doc's phase contract (lines 80–82) makes oracle tests a merge condition, and phases 1–3 each shipped with them.
* **Rationale:** Deferring the acceptance evidence to the end of the slice is the highest cut risk in the plan. The phase's differentiator — rules matching what kicad-cli DRC says — is currently verified by nothing except the resolver's own unit tests.
* **Requirement:** Name the concrete oracle (`kicad-cli pcb drc` on `samples/rc_led` before/after a rule edit) and land one oracle test in the same staging step as "rules end-to-end", not as a trailing step.

### M5 — The crash the brief describes is one missing import; its failure taxonomy is wrong
* **Severity:** Major
* **Evidence:** `view_api_v1.py:168` calls `board_rules.attach(root, doc)` but the diff adds no `import board_rules`. Live pytest: 6 failed. All six — including the two search tests — die with the same `NameError: name 'board_rules' is not defined` in `view_api_v1.document`. The brief's Analysis splits them into "4 API tests" and "2 search tests fail", implying two causes.
* **Rationale:** The brief is right that the request path broke, but presenting the search failures as a separate bucket misroutes debugging (someone will go read the search indexer). The diff itself is structurally incomplete: a caller without its import.
* **Requirement:** Fix = one line (`import board_rules`). Correct the Analysis: six tests, one root cause, no search regression.

## Nits

* **N1 — Title suffix:** "# Phase 4 — Board rules and routing (concepts brief)". The template's H1 is "# [Feature Name]". The parenthetical is noise.
* **N2 — Command shorthand:** "kicad-cli DRC" — the parity doc and `view_api_v1.py` use `kicad-cli pcb drc`. Keep command names exact in a doc whose job is precise staging.
* **N3 — Uncited corners:** "Known corners (from the skill)" (line 32) names no skill or file. The "tokenizer order pitfall" is not reproducible in `_tokenize` — two-char operators (`&&`, `||`, `==`, `!=`) are matched before the one-char `!`, so no live order bug exists. A corner list without a pointer is not actionable.
* **N4 — Key Decision 3 contradicted by the diff:** "`force: true` only for user gestures" — but `tests/test_view_commands.py` now passes `force: True` in plumbing tests and the drag test uses `force: True`, while `sendCommands` posts `actor: "you"` for the agent path too. "User gesture" is never defined against the command layer, which is the only thing that reads `force`.
* **N5 — Epsilon drift:** the "points coincide" predicate exists at three tolerances: `same()` 1e-3 (`_drag_track`), `isAxisAligned` 1e-6 (`walk.ts`), 0.01 (tests and e2e).
* **N6 — `board_rules._CACHE`:** unbounded module-level dict in a long-lived server; tests reach into the private `_CACHE.pop(...)` (`test_board_rules.py:112`) to bust it, which makes the cache part of the de-facto API. Add a size bound or an eviction hook.
* **N7 — Two design-doc homes:** briefs live in `docs/designs/`, the plan and architecture in `docs/design/`. The brief doesn't say which is canonical, and `docs/designs/SITEMAP.md` doesn't exist. Low urgency, but the split will confuse the next reader.
* **N8 — Magic numbers:** walk grid default 0.25 duplicates `editor.ts GRID = 0.25` (callers pass nothing); `maxExpand = 40000` is arbitrary (documented, at least); shove fudge `+ 0.001` at `editor.ts:583` is unexplained. Move grid/maxExpand into one shared constant.

## Verified, no action needed

* Goals 1, 2, 3, 5 are testable and every toolchain they name exists (`pytest`, `vitest run`, `typecheck`, `playwright test` in `web/package.json`).
* "Six tests are red" verified by live run: 6 failed, 203 passed.
* Non-goals match the parity doc's phase boundaries (diff pairs/length tuning deferred, zones/setup in phase 5, autorouter UI out).
* New modules each carry a test file (`test_board_rules.py`, `test_routing_commands.py`, `routing.test.ts`, `routing.e2e.ts`) — no untested new module.
* Walkaround A* has a documented ceiling comment (`walk.ts:4-6`), which is the repo's ponytail convention.
