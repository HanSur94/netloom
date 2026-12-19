# Phase 4 (board rules + routing) — implementation readiness

Lens: gap between the current uncommitted WIP (+458/-40, 6 red pytest,
API GET crash) and "merge-ready" per the phase contract in
`docs/design/netloom-v6-parity.md` (commands validated/undoable/attributed,
oracle tests vs kicad-cli where one exists, Playwright coverage, parity
rows ticked). Everything below is from live runs on this tree: pytest
(via anaconda python3), vitest, `tsc --noEmit`, `vite build`, kicad-cli
10.0.6 present on PATH.

## Verdict up front

The phase is not missing work — it is landed and unit-green, with one
broken import knocking over the whole API suite. The routing engine,
rule resolver, D-drag and walkaround/shove all exist and pass their unit
tests. What separates this tree from merge-ready: (1) a one-line import
fix, (2) kicad-cli DRC oracle tests that were never written, (3) e2e
coverage for walkaround/shove that was never written, (4) parity-doc
bookkeeping, (5) merge hygiene. Estimated remaining effort: well under
a day, most of it tests and docs, not code.

## Findings

### [Blocker] `view_api_v1.py` calls `board_rules.attach()` without importing it

- Evidence: `git diff scripts/netloom/view_api_v1.py` shows exactly two added
  lines — `if kind == "pcb": board_rules.attach(root, doc)` — and no
  import. `grep -n board_rules scripts/netloom/*.py` shows the symbol used at
  line 168 and only imported in `view_commands.py`. Live pytest: 6
  failed / 203 passed; all six tracebacks terminate at
  `view_api_v1.py:168 NameError: name 'board_rules' is not defined`
  (3× `test_view_api_v1.py` → RemoteDisconnected server crash,
  2× `test_view_search_parts.py`, 1× `test_editor_fixes.py` 3D-export).
  `handle_post` catches only `ApiError`/`OSError` — the NameError escapes
  and kills the request (hence RemoteDisconnected). Because every pcb GET
  goes through `document()`, every pcb Playwright test is red too, and
  `/api/v1/pcb/commands` responses (which rebuild the doc via
  `apply_commands` → `document()`) crash after every edit.
- Rationale: trivial, not structural — one line
  (`import board_rules  # noqa: E402` beside the other `scripts/netloom`
  imports at ~line 55) restores the suite. The skill `netloom` already
  records this exact failure mode ("the replace target didn't exist and
  nothing checked"), so the lesson is known and the fix must be landed
  with an assert-verified heredoc write, then pytest re-run before any
  other work is judged. Still a Blocker: nothing is verifiable until the
  server responds.

### [Major] No kicad-cli DRC oracle tests for the routing features

- Evidence: `tests/test_routing_commands.py` (124 lines) and
  `tests/test_board_rules.py` never invoke kicad-cli; no `drc` string
  anywhere in either file. The phase contract and brief goal 5 demand
  oracle tests "against kicad-cli DRC". kicad-cli 10.0.6 is available
  (`/opt/homebrew/bin/kicad-cli`).
- Rationale: the server-side `_route_check` mirrors KiCad's clearance
  model but does not run KiCad's. The whole point of `force: true` is
  "kicad-cli DRC is the authority afterwards" — and nothing currently
  asserts that authority. Minimum viable oracle set: (a) a forced
  clearance violation flags `tracks_crossing`/clearance violations in
  `kicad-cli pcb drc --json`; (b) a rule-compliant route on the sample
  board yields no violations; (c) a dru-custom clearance the resolver
  enforces is one kicad-cli also enforces (or explicitly document the
  divergence — the "last matching rule wins" simplification in
  `board_rules.py` is not KiCad's specificity ladder). Without (c), a
  board can pass the live DRC preview and fail kicad-cli.

### [Major] Playwright coverage stops at width preset + D-drag; the two hardest features have no e2e proof

- Evidence: `web/e2e/routing.e2e.ts` has 2 tests (net-class width pickup
  + preset override; D-drag neighbour attachment). Nothing drives
  walkaround (the A* detour in `walk.ts`), nothing drives shove (the
  single-level push), nothing places a via with rule-derived size/drill.
- Rationale: walkaround/shove are the phase's hard items and are only
  evidenced by 4 unit tests in `web/test/routing.test.ts`. `walk.ts` has
  an explicit 40k-node `maxExpand` ceiling and a grid A* that can return
  null on real boards — whether the UI degrades gracefully (status
  "walkaround failed", no route committed) is untested in a browser.
  Contract says "Playwright coverage for every new tool/command" — the
  route tool's new behaviors qualify. Also note the full suite (~43
  tests) cannot pass at all until the import fix lands.

### [Major] Migration hazard: server-side refusal changes add-track/add-via semantics for existing scripted callers

- Evidence: `_route_check` now raises `CommandError` 400 for any
  `add-track`/`add-via`/`drag-track` that violates the resolved
  clearance, `force: true` opts out. Old plumbing tests needed explicit
  `force: true` (already applied in `tests/test_view_commands.py` — the
  diff shows exactly that, which is correct).
- Rationale: any existing agent workflow, library helper, or external
  caller that placed copper near other-net copper without `force` now
  gets a hard refusal. That is the intended safety posture (decision 3
  in the brief), but it is a behavior change to a live API — callers
  outside this repo will hit it. The merge message/parity doc must state
  it, and the escape hatch must be discoverable (error text does mention
  `force=true`; keep it). Rollback is safe (pure additive resolver), but
  a mid-rollout revert does not restore old permissive behavior for
  clients that already adopted `force`.

### [Nit] Shove undo is not byte-exact-tested (drag-track is)

- Evidence: `test_routing_commands.py::test_shove_moves_the_obstacle_in_one_step`
  asserts only track count after undo; the drag-track test asserts
  `open(pcb).read() == original` byte-for-byte.
- Rationale: shove batches `set-track-end`/`translate`/`add-segments` in
  one ledger step; the KiCad-prettify board writer is supposed to make
  that byte-exact. One assertion, same pattern as the drag test, closes
  the gap — cheap insurance on the phase's riskiest op.

### [Nit] ViaTool does not send `force: true`

- Evidence: `editor.ts` ViaTool commits `{ op: "add-via", ... }` with no
  force flag; only the D-drag gesture sends `force: true`. Brief decision
  3 says force is "only for user gestures" — placing a via by clicking is
  a user gesture.
- Rationale: a user clicking a via into a crowded spot gets a hard 400
  refusal with no UI override, which pcbnew would never do. Either send
  force from ViaTool (consistent with D-drag) or leave it and document
  the deliberate strictness. Inconsistent as-is.

### [Nit] Divergent fallback rule constants on the client

- Evidence: `web/src/api/client.ts` `DEFAULT_RULE.track_width = 0.2`;
  `web/src/pcb/editor.ts` `DEFAULT_RULE.track_width = 0.25`; server
  `board_rules.py` `DEFAULTS.track_width = 0.2`.
- Rationale: only visible when a pcb doc lacks `rules` (old cached doc,
  SSE path), but three sources of truth for one default will bite. Pick
  one (0.25 matches the editor's historical default).

### [Nit] Rule staleness through the document cache

- Evidence: `view_api_v1.document()` caches by pcb file stat and stores
  the doc *after* `attach()`; `board_rules.rules_for` caches by
  pro/dru mtime.
- Rationale: editing `.kicad_dru` without touching the board file (board
  setup save patterns) serves stale rules until the pcb stat changes.
  Rare; a cache-bust on the rules stamp would close it. Acceptable to
  defer with a comment.

### [Nit] Merge hygiene: untracked junk not gitignored

- Evidence: `git status` shows untracked `.gjc/`,
  `demos/live-demo/.netloom-inbox/*.json` (9 files), `.eda/`,
  `sim/derived/`, `~rc_led.kicad_pro.lck`; `.gitignore` has no entries
  for any of them. `docs/designs/` itself is new/untracked (brief +
  goldfish reports).
- Rationale: one careless `git add -A` sweeps coordinator state, lock
  files and sim scratch into the merge. Decide what of `docs/designs/`
  belongs in the tree, ignore the rest.

### [Nit] Environment: vite build fails under Node 25.8.1, passes under 22.23.1

- Evidence: background shell (`npm run build`) ran Node v25.8.1 →
  `MODULE_NOT_FOUND` in `rollup/dist/native.js`
  (`@rollup/rollup-darwin-arm64` binary); foreground node v22.23.1 →
  `✓ built in 1.51s`. `tsc --noEmit` clean; vitest 33/33 green.
- Rationale: not a code defect, but the phase's own verification list
  includes `vite build`; note the Node pin so nobody burns an hour on it.

## Verified green (no action needed)

- pytest: 203 passing, including all 4 new `test_routing_commands.py`
  tests and `test_board_rules.py` (the 6 reds are all the one NameError).
- vitest: 33/33 (routing.test.ts included). `tsc --noEmit`: clean.
  `vite build`: clean under Node 22. kicad-cli 10.0.6 present.
- Undo byte-exactness for `drag-track` proven in pytest.
- Command responses rebuild the doc through `document()`, so `rules`
  reach the editor after every commit; `normalizeBoard` in client.ts
  tolerates absent rules (old SSE docs) — additive, backward compatible.
- The skill `netloom` is already re-synced (phase-4 seams + pitfalls
  documented); the parity doc is the only doc lagging.

## Ordered remaining work (to merge-ready)

1. Land `import board_rules` in `scripts/netloom/view_api_v1.py` via
   assert-verified heredoc (skill `netloom` pitfall); re-run pytest —
   expect 209/209. Do this first; nothing else is verifiable meanwhile.
2. `npm run build && npm run e2e` — confirm the ~43 Playwright tests
   including the 2 routing ones pass; fix whatever the crash masked.
3. Write the kicad-cli DRC oracle tests (forced violation flagged;
   compliant route clean; dru-clearance divergence check) — the single
   biggest contract gap.
4. Add Playwright tests: walkaround detour commits a clean route;
   shove moves exactly one track and undo restores; via placement with
   rule-derived size/drill.
5. Update `docs/design/netloom-v6-parity.md`: tick rows 58 (clearance from
   net classes/custom rules), 59 (width presets), 60 (D-drag), 61
   (walkaround + single-level shove, mark the ceiling); add the phase-4
   done paragraph like phases 1–3.
6. Merge hygiene: gitignore `.gjc/`, `*.lck`, `sim/derived/`,
   `.netloom-inbox/`; decide on `docs/designs/` contents.
7. Optional polish (each under 10 min): byte-exact shove-undo assertion;
   align `DEFAULT_RULE.track_width` (0.25) across client.ts/editor.ts;
   ViaTool `force: true` decision.

Estimate: ~1 day total, of which ~half is tests 3+4 and docs 5. The
crash fix is one line; nothing in the diff looks structural. The diff's
`editor.ts +187` is not half-built UI — the width/via/drill presets are
wired into the toolbar (`index.html` + `pcbWorkspace.ts`), D-drag has
status feedback, and walkaround/shove have status messages; the only
missing UI affordance is a visual preview of the shove target before
commit, which is a reasonable ship-skip given the explicit single-level
ceiling.
