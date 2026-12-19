# Goldfish Comprehension Review — Phase 4 brief

* **Persona:** Comprehension Goldfish (naive reader)
* **Mode:** BRAINSTORM
* **Target:** `docs/designs/phase4-board-rules-routing.md`
* **Cross-checked against:** `docs/design/netloom-v6-parity.md` (phase contract)
* **Repo spot-checks:** `scripts/netloom/view_commands.py` (add-track w/ `shove:`, `drag-track`, `add-via` present), `scripts/netloom/board_rules.py` (exists), `web/src/pcb/walk.ts` (exists). Brief's file claims are real.

## Explain-back (what a naive reader thinks must be built, and why)

Phase 4 closes parity-doc rows 58–61 for the PCB editor: replace the fixed
0.2 mm preview with clearance/track-width/via-size resolved from the
project's net classes (`.kicad_pro`) and custom rules (`.kicad_dru`); drag
tracks so 45° posture survives (pcbnew D-drag), including via drag; when a
route is blocked, walk around existing copper, and only after that push one
track aside (single level, no cascade). The why: parity with pcbnew for
"everyday routing". The work is already in the tree uncommitted (+458/-40)
and currently broken — 4 API tests die from a server crash in
`view_api_v1.py`'s GET path, 2 search tests fail — so phase 4 is a repair +
finish job, not greenfield. Merge happens in one slice: fix crash/red tests
→ rules end to end → drag → walkaround/shove → kicad-cli oracles +
Playwright → parity doc rows checked + `netloom` skill re-synced. All
track/via edits go through `view_commands.py` (validated server-side,
undoable, agent-attributed); kicad-cli DRC is the authority; `force: true`
bypasses validation only for user gestures.

## Findings

### F1 — Blocker — "Rules end to end" has no concrete definition

- **Evidence:** Goal 2 (brief lines 42–43): "Router + live DRC read net
  classes and custom rules end to end (server validation and editor
  preview), with width/via presets." Analysis (lines 23–25) says
  `board_rules.py` is "attached as `doc.rules`, consumed by
  `editor.ruleFor/clearanceFor`" — but consumption is not acceptance.
- **Rationale:** A naive reader cannot tell what "end to end" verifies:
  which request paths must resolve rules (server `_route_check` only?
  editor hover/drag preview? live-DRC marker checks?), which net-class
  fields count (width, via size, via drill, clearance — or more), what
  happens for a net with no net class (board defaults? refusal?), and
  whether `.kicad_dru` custom rules must win over net classes in the same
  priority pcbnew uses. Parity row 71 marks live DRC "◐ M — clearance
  preview only": the brief neither adopts nor overrides that ceiling. An
  implementer cannot start from "end to end".

### F2 — Blocker — No acceptance criteria for walkaround/shove

- **Evidence:** Goal 4 (line 45): "Walkaround, then single-level
  push-and-shove, with an explicit ceiling." Overview (lines 12–13):
  "blocked routes walk around existing copper, then push a single track out
  of the way." Known corners (lines 32–33): "walkaround/shove are
  single-level (no cascade)."
- **Rationale:** Everything testable is missing. No trigger rule (when walk
  vs shove vs refuse), no geometric acceptance (what output shape is
  *correct* — pcbnew's algorithm as oracle? which pcbnew behaviour?), no
  oracle named for it, no definition of "explicit ceiling" (max one track
  moved? no cascade? move not undoable?). Parity row 61 calls this "L —
  hardest item"; the brief gives it one bullet and a code comment. This is
  the phase's core feature and it has no definition of done.

### F3 — Blocker — "Merge-ready" contract never restated; schematic editor silently dropped

- **Evidence:** Brief line 55 says "ONE merge-ready slice" but does not
  define merge-ready. Parity doc (lines 80–82) is the definition: commands
  in `view_commands.py` (validated, undoable, agent-attributed), **UI in
  both editors where it applies**, oracle tests against kicad-cli where one
  exists, Playwright coverage.
- **Rationale:** The brief is not self-contained; a fresh reader must
  already know the parity contract. Worse, the brief only ever mentions the
  PCB editor and Playwright — the "UI in both editors where it applies"
  clause is unaddressed (does the schematic editor need anything for phase
  4? almost certainly not, but the brief should say so rather than leave
  the contract dangling). Whether the red vitest/Playwright suites satisfy
  the Playwright-coverage clause is also unstated (see F7).

### F4 — Blocker — Undo semantics for walkaround/shove undefined

- **Evidence:** Decision 2 (lines 57–58): "Every track/via edit goes
  through `view_commands.py` (undoable, agent-attributed, validated
  server-side first)." Goal 3 (line 44) demands "byte-exact undo" — but
  only for D-drag. Goals 4–5 say nothing about undo for walk/shove.
- **Rationale:** Walkaround/shove move *other* copper — possibly a track
  the user did not touch. Is the pushed track's displacement part of the
  same undo step as the route? Is the displaced state byte-exact
  restorable? Parity's contract makes every command undoable; the brief
  exempts its hardest feature from that requirement by silence. An
  implementer could legitimately ship shove with no undo story.

### F5 — Major — `force: true` vs agent attribution: the bypass mechanism is unexplained

- **Evidence:** Decision 3 (line 59): "kicad-cli DRC stays the authority;
  `force: true` only for user gestures." Analysis (lines 27–28) confirms
  `_route_check` has the bypass.
- **Rationale:** How does the server know a call is a user gesture rather
  than an agent command? `view_commands.py` is the agent API — if an agent
  can set `force: true`, decision 3 is unenforced; if it cannot, the
  editor UI must route gestures through a different channel, which the
  brief never describes. Given phase 3's whole story is "every edit is
  agent-attributed through the command layer", this is a real design gap,
  not a wording nit.

### F6 — Major — D-drag semantics under-specified; "tracks + vias" muddles it

- **Evidence:** Goal 3 (line 44): "D-drag keeps 45-degree postures (tracks
  + vias) with byte-exact undo." Parity row 60: "drag track segment keeping
  45° (D), drag via ✗ — today: translate only."
- **Rationale:** pcbnew's D-drag splits a segment and inserts corner
  pairs; the brief never says whether segment splitting is in scope.
  "Tracks + vias" in the goal implies via-drag is in scope, but parity row
  60 marks it missing and the brief's own analysis (line 27) only claims
  "connected 45-degree drag". A naive reader cannot reconcile the three
  statements. No geometric oracle is named either — phase 1 set the
  precedent ("rotation identical to pcbnew's (oracle test)"), phase 4
  names none for drag.

### F7 — Major — Red-test inventory doesn't add up to goal 1

- **Evidence:** Goal 1 (lines 40–41): "all tests green (pytest, vitest,
  typecheck, Playwright)." Overview (lines 17–18): "Six tests are red"
  (4 API, 2 search), all attributed to the server crash. The diff touches
  `walk.ts` and `editor.ts` (+458/-40, line 16).
- **Rationale:** If only the crash causes the reds, fixing one handler
  turns all six green — then what does the walkaround/shove/drag work get
  tested by? The brief contains no test plan: no new tests listed for
  walk, shove, drag or rules, no statement of which suites currently pass.
  Goal 5 promises Playwright "for each tool" without enumerating the tools
  (add-track? add-via? drag-track? walk/shove as one tool?).

### F8 — Major — Crash root cause not named

- **Evidence:** Lines 17–18: "the API server crashes on GET (traceback in
  `view_api_v1.py` handle path)". No function, line, or excerpt.
- **Rationale:** Slice 1 is "fix crash + red tests" (line 55) — the phase's
  first action — yet the brief doesn't identify the broken handler. Every
  implementer re-derives it from a live run. A traceback or function name
  is one line of evidence that costs nothing.

### F9 — Major — kicad-cli DRC oracle: assertion content undefined

- **Evidence:** Goal 5 (line 46): "Oracle tests against kicad-cli DRC."
  Known corners (line 33): "net CODES vs names in clearance checks."
- **Rationale:** What does the oracle assert — zero violations on a routed
  fixture after walkaround/shove? Preview clearance equal to kicad-cli's
  reported value? Parity row 58's "fixed 0.2 mm preview" implies the
  natural oracle is "netloom clearance == kicad-cli clearance", but the
  brief never says so. Combined with the net-codes-vs-names pitfall (the
  brief names the pitfall but not the required correct behaviour), an
  oracle test could pass while comparing the wrong identifiers.

### F10 — Major — Width/via "presets": source and scope undefined

- **Evidence:** Goal 2: "with width/via presets." Parity row 59: "track
  width / via size from net class, width presets — ◐ S" (already partial).
- **Rationale:** Partially-done work needs a completion definition the
  brief never gives: presets from where (net-class defaults? a user preset
  list like pcbnew's track/via properties panel? a config file)? Do
  presets apply when the net class says nothing? "Presets" is doing heavy
  lifting in one clause.

### F11 — Nit — "From the skill" reference unlinked; forward reference only

- **Evidence:** Lines 32–35 cite "Known corners (from the skill)"; only
  line 47 names it ("skill `netloom` re-synced"), without path or link.
- **Rationale:** The four corners are summarized inline so no information
  is lost, but the brief is not self-contained; a new team member cannot
  find the source document.

### F12 — Nit — Non-goal boundary: net classes readable but not editable

- **Evidence:** Line 51 excludes "board setup UI"; parity row 69 puts "net
  classes editor" inside board setup.
- **Rationale:** The router now depends on net classes that users cannot
  edit anywhere in netloom (hand-editing `.kicad_pro`?). Fine as a
  boundary, but the brief should say where users change net classes during
  this phase, or accept the limitation explicitly.

### F13 — Nit — Blocked-route UX and `force` feedback unspecified

- **Evidence:** Goals mention no error surface. Parity's goal is
  "everyday routing".
- **Rationale:** When walk fails and shove is refused, what does the user
  see? When a gesture is `force`-applied and DRC-flagged, how is the user
  told? The brief defines mechanics with no user-facing behaviour — for a
  parity-with-pcbnew phase, error UX is part of parity.

### F14 — Nit — Fixture boards unnamed

- **Evidence:** Oracles (goal 5) need inputs; no fixture is named anywhere
  in the brief. Phase 3 text references "the sample", but phase 4 never
  does.
- **Rationale:** A `.kicad_pro` with net classes + a `.kicad_dru` with
  custom rules + a cluttered board for walkaround tests are prerequisites;
  an implementer shouldn't have to discover which project exercises
  net-class-vs-rule precedence, the codes-vs-names pitfall, and shove
  ceilings.

## Explicit answers to the caller's questions

- **"Rules end to end" concretely:** Not answerable from the brief — F1.
  Needs: which paths resolve rules, which fields, net-class fallback, and
  the `.kicad_dru`-vs-net-class precedence.
- **Walkaround/shove acceptance criteria:** Do not exist — F2. Needs
  trigger conditions, geometric oracle, ceiling definition, undo story
  (F4).
- **"Merge-ready" requires:** Parity doc lines 80–82 (commands in
  `view_commands.py` validated/undoable/agent-attributed; UI in both
  editors where applicable; kicad-cli oracle tests where one exists;
  Playwright coverage). The brief relies on that contract without restating
  it — F3. Test suites named: pytest, vitest, typecheck, Playwright (goal
  1); oracles: kicad-cli DRC (goal 5), content undefined — F9.
- **Undefined/missing for an implementer:** F1 (rules scope), F2 (walk/
  shove), F4 (shove undo), F6 (drag semantics), F7 (test plan), F8 (crash
  location), F9 (oracle assertions), F10 (presets), F14 (fixtures). In
  short: everything the phase adds beyond fixing the crash.
- **Parity contract check:**
  - Commands in `view_commands.py`: present and stated (decision 2);
    add-track/add-via/drag-track verified in repo.
  - Validated server-side first: stated (line 58).
  - Undoable: stated, but walk/shove undo undefined — F4.
  - Agent-attributed: stated, but `force: true` bypass vs agent calls
    undefined — F5.
  - Oracle tests vs kicad-cli: named (goal 5), assertion content
    undefined — F9.
  - Playwright per tool: named (goal 5), tool list unenumerated — F7.

## Tally

| Severity | Findings |
|---|---|
| Blocker | F1, F2, F3, F4 |
| Major | F5, F6, F7, F8, F9, F10 |
| Nit | F11, F12, F13, F14 |
