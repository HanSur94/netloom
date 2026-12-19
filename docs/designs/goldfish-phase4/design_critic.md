# Design Critic — Phase 4 board rules + routing (BRAINSTORM)

Persona: egm-design (hostile design critic). Mode: BRAINSTORM. Read-only repo inspection;
only this report is written. Scope: `docs/designs/phase4-board-rules-routing.md` (the brief),
the uncommitted WIP diff, `scripts/netloom/board_rules.py`, the router seams
(`view_commands.py`, `view_api_v1.py`, `web/src/pcb/walk.ts`, `web/src/pcb/editor.ts` RouteTool),
plus a live `python3 -m pytest -q` run (6 failed / 203 passed) and `npx tsc --noEmit` / vitest.

Claim-check results first, then findings.

- **board_rules.py resolves net classes + .kicad_dru:** TRUE. `.kicad_pro`
  `net_settings.classes` + `netclass_patterns`/`netclass_assignments` (board_rules.py:182-223),
  dru subset (clearance/track_width/via_diameter/via_drill, min/opt) via a small
  tokenizer+parser (board_rules.py:230-267). Caveat: "last matching rule wins per
  constraint" is explicitly NOT KiCad's specificity ladder (board_rules.py:12-15) — the
  brief's own premise says kicad-cli DRC stays the authority, so this is acceptable *only*
  while the oracle comparison exists. It currently does not (finding 7).
- **`_route_check` refuses violations:** TRUE for add-track/add-via/drag-track
  (view_commands.py:102-129, 221-268, 352-395), `force` bypass works, and
  `tests/test_routing_commands.py::test_clearance_refusal_and_force` passes. Old plumbing
  tests indeed needed `force: True` (tests/test_view_commands.py diff hunk) — the brief's
  "known corner" is real.
- **Single-level shove actually marked:** TRUE — `walk.ts:4-6` (`ponytail:` header) and
  `editor.ts` RouteTool inline `// ponytail: no cascade / no recursive resolution`.

## Findings

### 1. Blocker — the entire GET path is dead: missing import, not a "broken request path"

- **Evidence:** `scripts/netloom/view_api_v1.py:168` calls `board_rules.attach(root, doc)`; the
  module has no `import board_rules` (grep: exactly one occurrence in the file).
  Live pytest confirms `NameError: name 'board_rules' is not defined` on every
  `document()` for kind `pcb`. All 6 red tests — 3 in test_view_api_v1, the 3d-export test
  in test_editor_fixes, and both search tests (they call `document(root, "pcb", ...)`) —
  trace to this single line.
- **Rationale:** The brief narrates "4 API tests die on a server crash, 2 search tests
  fail — the WIP diff broke the request path" as if these were distinct symptoms. They are
  ONE missing import. The unhandled exception escapes into the handler thread, which dies,
  hence RemoteDisconnected — and the whole board view/API is down, not just tests.
  One-line fix. Do not ship any other change in the same commit as this fix, or the
  failure surface stays un-reviewable.

### 2. Major — `attach()` runs unguarded on the read path: single point of failure

- **Evidence:** `view_api_v1.py:164-169` — `attach()` is called *outside* the
  `try/except (ValueError, UnicodeDecodeError, KeyError, IndexError)` that guards the
  loader. Inside `attach` → `RuleSet._load` → `_classes()` does bare `float(c.get(...))`
  casts (board_rules.py:188-191) on whatever `.kicad_pro` shape is on disk.
- **Rationale:** After the import fix, the next unexpected exception from any real-world
  `.kicad_pro`/`.kicad_dru` (KiCad 8 projects have no `net_settings`; null values; schema
  drift; dru parse edge cases swallowed only inside `_dru_rules`, not in `RuleSet._load`)
  will again kill the handler thread and take the whole API down — one bad project file
  DoSes the server for every other project. A resolver on the request path must be
  exception-proof: wrap `attach` in the same except chain (→ ApiError 422) or harden
  `RuleSet._load` to catch `Exception` per source file.

### 3. Major — client preview and server validation diverge on layer rules and via rules

- **Evidence:** Server evaluates the full condition per constraint
  (`board_rules.py:318-329`). Client `PcbEditor.clearanceFor` (editor.ts) returns
  `rules.layer_rules[layer].clearance` for **every** net on that layer, discarding the
  condition's other conjuncts; `summary()` builds `layer_rules` from any bare
  `A.Layer == "X.Cu"` equality (board_rules.py:348-352, 362-370). So a dru rule
  `A.Layer == "F.Cu" && A.NetClass == "Power"` with clearance 0.5 previews as 0.5 for
  *all* nets on F.Cu; the server rejects the commit at 0.2 → route fails with no
  pre-commit warning. Same class of bug for vias: `_route_check` resolves via clearance
  with `kind="via"` (view_commands.py:113-117), but the client has no kind parameter and
  never previews via clearance at all — vias in RouteTool are placed blind and only fail
  at commit.
- **Rationale:** Goal 2 promises "server validation and editor preview" of the same rules;
  two independent rule engines that already disagree on a legal dru file means the preview
  lies. Either ship the full condition evaluator to the client (mirror `eval_condition`),
  or reduce the client to the server's `by_net` values and drop `layer_rules` from the
  preview path.

### 4. Major — walkaround A* is O(E² log E) on the main thread, per pointer move

- **Evidence:** `walk.ts:60-63` — open set is a plain array `open.sort(...)` on every
  expansion, cap `maxExpand = 40000`; each expansion probes 8 neighbors, and the `blocked`
  callback is a full-board clearance scan (`editor.ts` RouteTool.move →
  `ed.scene.clearance(...)`, O(copper)). Worst case ≈ 40k expansions × 40k-element sort ×
  8 × O(pads+tracks+vias) — seconds to minutes of freeze on a busy board, re-run on every
  mouse move.
- **Rationale:** This is the architectural bottleneck of the whole phase. A binary heap and
  a precomputed obstacle grid (or bounding-box culling in `_clearanceScan`) are the minimum;
  `maxExpand` only bounds the search, not the cost of the search. Consider throttling
  re-runs (only when the pointer crosses a grid cell) — today the scan re-runs even for
  sub-grid jitter.

### 5. Major — A* output is committed raw: route quality regression and file bloat

- **Evidence:** `editor.ts` RouteTool.move: `live = detour` — the raw 8-direction grid
  polyline replaces the `posture()` result and is committed verbatim on click
  (`run.points.push(...this.live.slice(1))`), one 0.25 mm step per segment.
- **Rationale:** A staircase detour becomes dozens-to-hundreds of micro-segments in the
  `.kicad_pcb` and the UI; the old code produced clean 45° H/V runs. No collinear merge,
  no 45° cleanup, no smoothing. Any route that ever needed walkaround is permanently ugly.
  Merge collinear runs (and snap diagonals) before committing — cheap, deterministic,
  testable in the existing `routing.test.ts` harness.

### 6. Major — token economics: the rules block rides on every document payload

- **Evidence:** `view_api_v1.py:167-168` attaches `rules` to every `document()` result;
  `apply_commands` returns the full document after every command batch
  (view_api_v1.py:701-718); SSE pushes whole documents. `summary()` emits `by_net` for
  **every** net on the board (board_rules.py:334-359).
- **Rationale:** Every agent command round-trip now carries the full rules block (classes +
  every net's resolved 5-field record + custom rules) even when the edit didn't touch
  routing. On a 300-net board that's ~300 records per edit, per SSE push, per tab.
  Dimension: Cost/Quota/Token. Mitigation: a separate GET `/api/v1/pcb/rules` (or
  `?rules=net:NAME`) the client fetches once per doc revision, and keep it out of command
  responses.

### 7. Major — goal 5 is not met: no kicad-cli DRC oracle for routing

- **Evidence:** `tests/test_routing_commands.py` and `tests/test_board_rules.py` contain no
  kicad-cli invocation (grep: nothing); all assertions are in-process. The parity doc
  (docs/design/netloom-v6-parity.md:80-82) makes oracle tests a merge condition.
- **Rationale:** The entire safety story of this phase is "our clearance mirror may diverge;
  kicad-cli DRC is the authority" — and the one test that would prove the mirror agrees
  with the authority does not exist. Given the divergence risks in findings 3 and 8, ship
  the oracle first: route a fixture board with `force`, run kicad-cli drc, assert empty.

### 8. Nit — net-0 copper causes false refusals on both sides

- **Evidence:** Unconnected copper resolves to netcode 0 (`pcb_model.py:628-635`
  `_net_of`); `_route_check` maps an empty/unknown net name to -1
  (`view_commands.py:110-112` → `codes.get(net, -1)`), so net-0 obstacles are "foreign"
  and refuse. Client mirrors it: `scene.ts _clearanceScan` skips same-net only when
  `t.net === net && net` — empty net never skips.
- **Rationale:** KiCad treats all unconnected copper as one net (0) — no clearance
  violation. This editor refuses to route near stray copper where pcbnew wouldn't care.
  Consistent on both sides, but diverges from the authority the phase defers to.

### 9. Nit — D-drag is endpoint-only; polyline tracks distort

- **Evidence:** `view_commands.py:290-330` (`_drag_track`) and `editor.ts connectedDrag`
  only move neighbors whose endpoints coincide within 1e-3; a Track can carry interior
  vertices (`Track.pts`, types.ts:257-267, `trackPoints` scene.ts:51-53), and
  `set-track-end` moves only start/end — interior points stay, the polyline kinks.
- **Rationale:** Fine for router-created segments (one track per segment), breaks the
  moment a polyline or arc (`t: "arc"` already exists in the model) is dragged. Add a
  guard or a mid-vertex move; at minimum document the ceiling in the skill.

### 10. Nit — shove geometry is verified on one leg only, and the direction is crude

- **Evidence:** `editor.ts` RouteTool.move: `shovePlan(t.a, t.b, live[i-1], amount)`
  pushes away from the leg's *start point*, not the closest point on the leg; only the
  trigger leg is checked against the shoved track's new position (`clearOfLeg`), and
  `clearOfRest` checks the shoved track vs. the board but no other route leg vs. the
  shoved track. Server-side, `_route_check` removes shoved uuids from obstacles entirely
  (`view_commands.py:107-109`), so the new track vs. the shoved track's old OR new
  position is never validated server-side.
- **Rationale:** A validation hole the "no cascade" simplification doesn't require — a
  shove that clears leg 2 can break leg 4 and the server will accept it. Cheap fix: run
  the shoved-track check against the whole live polyline client-side; keep the server
  hole documented as part of the single-level ceiling.

### 11. Nit — rules go stale in the document cache

- **Evidence:** `view_api_v1.py:155-163` caches documents keyed only by `.kicad_pcb`
  stat; `attach()` runs only on (re)load. Editing `.kicad_dru`/`.kicad_pro` (phase 5's
  board-setup UI) won't refresh `doc.rules` until the board file itself changes.
- **Rationale:** Harmless now, a bug the day phase 5 lands. Fold dru/pro mtimes into the
  doc cache key or invalidate on rules-file change — decide now, before the cache shape
  ossifies.

### 12. Nit — drag-track's server check is dead code for the UI path

- **Evidence:** `editor.ts` SelectTool mouseup always commits
  `{ op: "drag-track", ..., force: true }`; `_route_check` in `_drag_track`
  (`view_commands.py:341-342`) is therefore only reachable via raw API calls.
- **Rationale:** By design per the brief ("force for user gestures"), but then goal 2's
  "server validation and editor preview" does not cover drag, and the preview shows no
  clearance feedback for the D-drag — violations land silently until a manual DRC run.
  Either accept and state it in the parity doc row, or show a clearance badge in the drag
  status line.

### 13. Nit — the "+458/−40" accounting and the merge risk of untracked files

- **Evidence:** `git diff --stat` (458/40) covers only tracked files;
  `board_rules.py` (421 lines), `walk.ts`, `test_board_rules.py`,
  `test_routing_commands.py`, `web/e2e/routing.e2e.ts`, `web/test/routing.test.ts` are all
  untracked (`git status` `??`). Also untracked: `demos/live-demo/.netloom-inbox/*.json`,
  `.gjc/`, `~rc_led.kicad_pro.lck` — demo junk that must not enter the merge.
- **Rationale:** The brief quotes the diff stat as the change size, understating the real
  delta by roughly 600+ lines; more importantly, the core of the phase lives in files
  `git add` doesn't know about yet. The "one merge-ready slice" must start from an
  explicit file list, or part of phase 4 ships.

### 14. Nit — UI label collision and the untested Playwright path

- **Evidence:** `web/index.html` diff adds `Ø` (via diameter) and `⌀` (via drill) as
  11 px mono labels — near-identical glyphs; `routing.e2e.ts` starts from
  `doc.footprints` D1 pad and inherits the known welcome-screen corner the brief lists.
- **Rationale:** Cosmetic, but the e2e file exists and can't currently run green against
  a server that crashes on GET /pcb (finding 1); no Playwright result is yet evidence for
  goal 6. Label one input "via Ø" and the other "drill" in words.

## Bottom line

The concept is coherent and the seams are in the right places, but the phase is not
"mid-flight and broken in six places" — it is broken in exactly one place (a missing
import) with a second latent killer behind it (unguarded `attach`). Fix those two, then
decide findings 3 and 7 (divergence + missing oracle) before claiming merge-readiness:
they are the ones that turn a working router into one that silently disagrees with the
DRC authority the whole design defers to.
