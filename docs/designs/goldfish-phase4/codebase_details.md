# Codebase details — phase 4 brief audit (Goldfish, Mode BRAINSTORM→verification)

Audited: `docs/designs/phase4-board-rules-routing.md` vs. the uncommitted WIP tree.
Verified live: `git diff` (12 tracked files, +458/-40), `python3 -m pytest -q`
(6 failed / 203 passed), and every test run individually to pin its failure.

## Blockers

### B1. Every PCB GET crashes: `board_rules` never imported
- **Severity:** Blocker
- **Evidence:** `scripts/netloom/view_api_v1.py:168` (`board_rules.attach(root, doc)`); no `import board_rules` anywhere in the file (imports at 33-59; grep confirms the symbol appears only at line 168). The WIP diff added the call but not the import.
- **Rationale:** `NameError` is not in `document()`'s except tuple (`ValueError, UnicodeDecodeError, KeyError, IndexError`, lines ~160-165), and nothing in `handle()` catches it, so every `kind == "pcb"` document GET dies. Confirmed by running each failing test: all six terminate at `scripts/netloom/view_api_v1.py:168: NameError: name 'board_rules' is not defined`. One-line fix (`import board_rules`). Note: the crash raises at **line 168 in `document()`**, not "~line 586 in handle" as the brief/context state — `handle()` is at 568 and merely propagates it. The orchestrator grepping line ~586 will find nothing.

## Majors

### M1. Failure taxonomy is wrong: one root cause, not two
- **Severity:** Major
- **Evidence:** `tests/test_view_api_v1.py` (3 failures), `tests/test_editor_fixes.py::test_3d_export_keeps_old_library_models_and_reports_missing_ones`, `tests/test_view_search_parts.py` (2 failures) — each run individually; every traceback ends in the same `view_api_v1.py:168` NameError.
- **Rationale:** The brief says "4 API tests die on a server crash … 2 search tests fail", implying a search regression separate from the crash. False: both search tests load a PCB document and die on the same NameError. All 6 red tests share the single missing import; there is no search defect to fix. The brief's own goal "all tests green" is one line away, which it undersells.

### M2. WIP file list misattributes the diff
- **Severity:** Major
- **Evidence:** `git status`: `board_rules.py` is **untracked** (excluded from `git diff`); `web/src/pcb/walk.ts` is **unmodified** (walkaround/shovePlan were committed before this phase). The +458/-40 spans `view_commands.py` (+180), `view_api_v1.py` (+2), `test_view_commands.py`, `web/index.html`, `web/src/api/client.ts`, `web/src/api/types.ts`, `web/src/app/pcbWorkspace.ts`, `web/src/pcb/{editor,render,scene}.ts`, `web/src/styles.css`.
- **Rationale:** "The work is +458/-40 across view_commands.py, view_api_v1.py, board_rules.py, walk.ts, editor.ts, tests" is wrong twice: `board_rules.py` contributes 0 to that diffstat (421 untracked lines invisible to it), and walkaround is pre-existing, not WIP. Seven modified files are omitted. Anyone planning the merge from the brief will miss the client-side API/type changes.

### M3. "Agent-attributed" edits are not wired
- **Severity:** Major
- **Evidence:** ledger records `"session"` (`scripts/netloom/edit_session.py:98-117`); `view_commands.apply(kind, path, project, commands)` (`view_commands.py:151`) has no actor/session parameter; `_model` loads `cls.load(key, project=project)` (line 146, session defaults None); `handle_post` calls `apply(kind, path, root, body.get("commands"))` (`view_api_v1.py:708`) passing no actor.
- **Rationale:** Key Decision 2 claims every track/via edit is "undoable, agent-attributed, validated server-side first". Undoable is true (`m.edit` → `EditModel.edit` → `record` → `push_entry`; add-via/add-track/move ops all route through `self.edit`, pcb_model.py:1130-1166). Validated-first is true (`_apply_pcb` → `_route_check`). Agent-attributed is not: API edits land in the ledger with `session: null`; only the presence/activity feed tracks actors. Either wire the actor through or drop the adjective.

## Nits

### N1. Net name→code mapping works only because `nets()` always emits net 0
- **Severity:** Nit
- **Evidence:** `view_commands.py:116` (`codes = {n["name"]: n["code"] ...}`) vs. obstacles keyed by `netcode` (`pcb_model.py:1243-1257`); `nets()` falls back to `[{code:0, name:""}]` (`pcb_model.py:602-626`).
- **Rationale:** The brief's "net CODES vs names" corner is actually handled for real nets, but an unknown/typo'd net name falls through to `-1`, making *every* copper object "other net" — a silent wall of clearance violations instead of an error. Worth an explicit `CommandError` for unknown nets.

### N2. Shoved tracks are never checked against each other
- **Severity:** Nit
- **Evidence:** `view_commands.py:110-112` removes *all* target uuids from obstacles; moved entries enter `targets` (lines ~131-146), so two pushed tracks' new positions are mutually invisible to `_route_check`.
- **Rationale:** Inside the accepted single-level ceiling (documented at `editor.ts:575-594`, `walk.ts:17-29`), so not a blocker — but two shoves can be left overlapping. State it or add a pairwise check.

### N3. Via clearance approximates a via as a zero-length segment
- **Severity:** Nit
- **Evidence:** `view_commands.py:124-126` (`a = b = t["at"]`, `w = t["size"]`) against `segment_collisions`/`obstacle_gap` (`pcb_model.py:269-297`).
- **Rationale:** Gap = point-distance − obs_width/2 − size/2; roughly right for point obstacles, and layer=None correctly checks all copper, but the brief says via sizes are "resolved", not how they're cleared. Undocumented approximation.

### N4. Crash-location statement points at the wrong line
- **Severity:** Nit
- **Evidence:** traceback ends `scripts/netloom/view_api_v1.py:168: NameError`; `def handle` at 568.
- **Rationale:** "traceback in view_api_v1.py handle path"/"~586" will send whoever fixes it to the wrong spot. The fix is one import at the top of the file.

### N5. Corners I did not verify
- **Severity:** Nit
- **Evidence:** tokenizer pitfall exists as described (`board_rules.py:53-90`: `&&`/`||` tokenized before `==`/`!=`; a lone `&` or `|` raises `_CondError`); Playwright "welcome screen covers the editor" not re-run.
- **Rationale:** Tokenizer corner confirmed real; the Playwright claim is from the skill and was not exercised in this pass — don't treat it as code-verified.

## Claims verified TRUE (no action)

- `board_rules.py` resolves `.kicad_pro` net classes + patterns (`_classes`/`_patterns`, board_rules.py:182-216) and the routing subset of `.kicad_dru` — clearance, track_width, via_diameter, via_drill with min/opt (`_dru_rules`, :230-267). Custom-rule precedence is last-match-wins, deliberately not KiCad's specificity ladder (disclosed in module docstring — the brief should say so explicitly).
- Attached as `doc.rules` (`attach`, board_rules.py:408-413; wired at view_api_v1.py:167-168) and consumed by `editor.ruleFor/clearanceFor/trackWidth/viaSize/viaDrill` reading `scene.doc.rules` (`web/src/pcb/editor.ts:196-222`, 0.2 mm fallback at :14-16).
- `add-track` (with `shove:` list, ≤16 entries), `add-via`, `drag-track` exist in `view_commands.py`; `_route_check` validates against `board_rules.clearance_for` with `if force: return` bypass (~:107); editor drag commits `force: true` (`editor.ts:352`); kicad-cli documented as authority (:105-107).
- D-drag keeps 45-degree posture: axis-aligned segments move only perpendicular, neighbours + endpoint vias translate (`_drag_track`, view_commands.py diff).
- Walkaround is a grid A* (`walk.ts:37-92`, maxExpand 40000); shove is single-level orthogonal push (`shovePlan`, walk.ts:17-29); editor does walkaround-then-shove (`editor.ts:565-594`) — matching goal 4's sequencing.
- Undoable: all ops use the ledger vocabulary (`add-segments`/`add-vias`/`set-track-end`/`translate`, pcb_model.py:565-567, `edit_session.py:306`).
- Old plumbing tests updated with `force: True` (`tests/test_view_commands.py:211-212`).
- 6 failed / 203 passed reproduced live; new `tests/test_board_rules.py` / `tests/test_routing_commands.py` pass (they bypass view_api_v1).
