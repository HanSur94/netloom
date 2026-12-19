# Structural Review — phase5-board-shapes.md (Mode: REVIEW)

Persona: egm-structural (Structural Validator). Target:
`docs/designs/phase5-board-shapes.md`, all 168 lines. Standard:
`feature-spec-standard.md`. Baseline: `review_zoom_out_report.md`,
`review_comprehension_report.md` in this directory.

Verdict: the skeleton is fine and the content is not. All five mandatory areas
are present and the heading tree is clean, but §1 argues with itself, the
acceptance checklist argues with itself, "Files (all touched)" is false in
both directions (missing owners, phantom count), and two of the eight goals
cannot be checked against any box. An implementer can follow the section
order and still not know which files to open. Findings: 4 blockers, 7 majors,
5 nits.

## Structure as found

- H1 → eight H2 sections (§1-§8), H3 only under §5: four slice headings plus
  one `Files (all touched)` heading. No skipped levels, no broken tables, no
  code fences, bullet marker consistent (`-`), numbering sequential.
- Mandatory areas: Problem §1 ✓, Goals/Non-Goals §3/§4 ✓, Architecture
  §2+§5 ✓ (endpoint contract only as a response-key list, L116-117),
  Alternatives §6 ✓ (five entries, each with a rejection reason), Risks §7
  present but mitigation-free (M7).
- The two structural faults are not layout faults: they are a file inventory
  that does not match the plan and a template that is complete on paper but
  not cross-referenced (no goal→acceptance mapping).

## Findings

### [Blocker] §1 states the current behaviour twice, and the two statements disagree

- **Scope:** §1, L8-11.
- **Evidence:** L8-9 "Graphics, Edge.Cuts, zones and text render (fills only)".
  L10-11 "the client never reads `doc.graphics`/`doc.texts`, so anything drawn
  would be invisible". The second sentence is false and contradicts the first:
  `web/src/pcb/render.ts:102` loops `doc.graphics`, `render.ts:151` loops
  `doc.texts`, `netloomcore/board/document.py:138` ships both in the payload and
  `web/src/api/types.ts:331-332` types them.
- **Rationale:** the problem statement is the only place a fresh reader learns
  what is broken. Here the reader gets two mutually exclusive claims in one
  paragraph and no way to choose; the false one is the one the whole S1 render
  bullet is built on (L80-81). Delete the false sentence, replace it with the
  actual gap (selection and hit resolution, not rendering), and §1 stops
  contradicting its own first clause.

### [Blocker] "Files (all touched)" omits five files that the plan requires, and the count contradicts §7

- **Scope:** §5 Files, L123-131; §7 L153.
- **Evidence:** the list has 18 paths, not the "~12 files" claimed at L153. It
  omits:
  - `netloomcore/board/document.py` — owns the zone payload and forwards
    `keepout` as a bool (`:124`), and assembles `graphics`/`texts` (`:138`).
    Without it, goal 4's five flags never reach the client and the inspector
    matrix at L108 has no source.
  - `scripts/netloom/agent_core.py` — `_arg_schema` (`:88-112`) generates the
    agent's JSON schema from `MODEL_EDIT_OPS` rules; it has no list-of-string,
    object or bool rule, so `add-zone {layers[], keepout{}}` is uncallable by
    the agent until this file changes (goal 2).
  - `scripts/netloom/edit_session.py` — `backup_once` (`:46-65`) and the
    project-wide ledger (`:68`, target filter `:322-327`), i.e. the whole S4
    barrier.
  - `web/src/api/client.ts` — `sendCommands` (`:77`) is board-command only and
    there is no POST helper for a non-command endpoint; the Refill button
    (L119) has nothing to call.
  - `docs/design/netloom-v6-parity.md` — goal 8 (L62-64) requires editing it and
    no path appears anywhere in the document.
- **Rationale:** the heading is a factual claim ("all touched") and it is the
  document's only work breakdown below slice level. A slice cannot merge green
  if the file that owns its payload is not in scope; S4 cannot be reviewed if
  the ledger file is unnamed. Either add the five or retitle the section
  "files named in the slices" — but then the plan has no inventory at all.

### [Blocker] Slice order breaks S2's own oracle: the fixture S2 is verified on is built in S4

- **Scope:** §2 L24; §5 S2 L94-95; §5 S4 L33-34; goal 7 L59-61; acceptance L166.
- **Evidence:** L24 "Four slices, each merged green, in this order". L95 "a
  closed outline keeps `kicad-cli drc` clean (fixture: rc_led_zone)". The
  fixture is created by S4 (L33-34, L166), i.e. two merges later;
  `samples/rc_led_zone` does not exist in the tree (`samples/` has `rc_led`
  only).
- **Rationale:** the merge gate and the dependency graph describe different
  plans. As ordered, S2 either merges without its stated oracle or the order
  is wrong. The fixture also needs a keep-out, which is S3 tooling — so the
  honest sequence is fixture-and-S3 before the Edge.Cuts oracle, or S2's
  oracle moves to S4. Say which; do not leave "in this order" and "fixture:
  rc_led_zone" in the same document.

### [Blocker] The keep-out acceptance box contradicts itself inside one sentence

- **Scope:** §8 L162-163; §3 goal 5 L53-54; §4 L70-71; §3 goal 4 L51-52.
- **Evidence:** L162-163 "Keep-out outline blocks tracks/vias/pads/pours of
  every net in both stacks; pours do not." The first clause blocks pours, the
  second says pours are not blocked. §3 goal 5 says "pours excluded", §4
  L70-71 says pours yield and are not a clearance rule.
- **Rationale:** the two "pours" are different objects — a `copperpour` flag
  on a keep-out versus a pour as a routing obstacle — and the sentence uses
  one word for both. As written the merge gate cannot be evaluated either
  way: an implementer who blocks pours satisfies clause one and breaks clause
  two. Split it: "a keep-out blocks tracks/vias/pads/footprints whose flag is
  `not_allowed`, for every net; copper pours are not obstacles to routing."

### [Major] Goal 1 and S1 describe different work, and neither mentions the selection gap the acceptance tests

- **Scope:** §3 goal 1 L41-43; §2 S1 L26-27; §5 S1 L77-85; acceptance L157.
- **Evidence:** goal 1 asks for the payload fields, the item lists and
  `hitAt`, plus zone outline rendering. S1 adds `PcbHit` `zone`/`graphic`/`text`
  members (L78-79) — a data-shape change no goal asks for — and re-specifies
  rendering of graphics and texts (L80-81), which already happens
  (`render.ts:102,151`). Conversely, `hitAt` already returns zone hits
  (`web/src/pcb/scene.ts:137-141`), so goal 1's last clause is satisfied
  before the slice starts, while acceptance L157 demands zones, graphics and
  texts be *selectable* — a capability no goal states, because `editor.ts`
  drops zone hits (`editor.ts:120,144,299`) and `findHit` has no case for any
  of the three (`editor.ts:84-101`).
- **Rationale:** goal and slice are supposed to be the same change at two
  zoom levels; here they differ in both directions, so the acceptance box
  tests something neither of them specifies. Rewrite goal 1 as "selection and
  hit resolution for zones/graphics/texts, plus zone outline rendering" and
  make S1's bullets match it; drop the `PcbHit` members unless a consumer is
  named. §2 L26-27 also gives the agent a "hit-test" role it has no API for —
  the agent reads items, it does not hit-test.

### [Major] §5 S1 names two surfaces that do not exist as described

- **Scope:** §5 S1 L82-83; goal 2 L44-46.
- **Evidence:** `MODEL_EDIT_OPS` is keyed `kind -> op -> {args}`
  (`scripts/netloom/netloom.py:1703`, validated at `:1845-1854`), with top-level
  keys `"pcb"` and `"sch"` — file kinds, not item kinds. "include the three
  kinds" cannot be done to it; what is needed is four new op entries under
  `"pcb"` plus dispatch in `_model_pcb_edit`. Separately, there is no
  `list-items` surface: the agent tool is `model.list-items`
  (`scripts/netloom/agent_core.py:141`, read-only per `:51`) over
  `GET /model-items` (`netloom.py:3232`, handler `:3308`), backed by
  `PcbModel.items()` — the same call the collision helpers use.
- **Rationale:** both names are wrong in a way that sends the implementer to
  the wrong place: editing `MODEL_EDIT_OPS`'s key set breaks the file-kind
  dispatch, and searching for a `list-items` route finds nothing. Name the
  dict path, the four op names, the handler function and the route.

### [Major] §2 says "no new op kinds"; §5 introduces four new ops without saying at which layer

- **Scope:** §2 L36-37; §5 S2 L88-90; §5 S3 L99-101; §2 S2 L28-29.
- **Evidence:** L36-37 "No new op kinds: graphics/zones ride the existing
  `add-items` / `replace` / `delete` ops". §5 then defines `add-graphic`,
  `add-text` (L88-89), `add-zone`, `edit-zone` (L99-101). In the tree
  `add-items`/`replace` exist only as model ops (`pcb_model.py:830-880`),
  `delete` also as a command; the document never says which layer it means.
- **Rationale:** the sentence that is supposed to prevent scope creep is the
  sentence an implementer will cite while adding four ops. It also hides the
  real cost: the swarm record says three command surfaces per op
  (`goldfish-phase5/consolidated.md`, "three command surfaces ... ~250 lines
  for six ops"), and the document names none of them. Add one line: no new
  *model* op kinds; four new *command* ops, registered on `view_commands`,
  `MODEL_EDIT_OPS` + `_model_pcb_edit`, and `pcb_edit.py` subparsers.

### [Major] Goal 8 cannot be executed against the parity matrix it means

- **Scope:** §3 goal 8 L62-64; acceptance L167; Files L123-131.
- **Evidence:** the matrix is `docs/design/netloom-v6-parity.md` and no path
  appears anywhere in the design doc (grep: no `eda-v6-parity`, no `parity.md`).
  In that file:
  - L68 is one combined row: "Edge.Cuts outline drawing, graphics, text,
    dimensions" — "graphics row ticked" would also tick dimensions, which §4
    L68 puts out of scope, and the row's note "rendered only" goes stale.
  - L69 is "board setup: stackup, layers, net classes editor"; the doc's
    "net-class-editor note" covers one of three items that §4 L69 excludes.
  - L50 already reads "single select, footprint / pad / track / via / zone ✓"
    — the matrix claims zone selection ships today, while §1 L8-9 says zones
    "cannot be ... selected". One of the two is wrong and goal 8 orders an
    edit to the same file without reconciling it.
  - "row 69" is a line address in a table that already moves whenever a row
    is added; the doc gives text for one row and a number for another.
- **Rationale:** the parity edit is the phase's only external bookkeeping and
  it is specified in a way that either overclaims (dimensions) or leaves a
  contradiction standing (zone selection). Name the file, quote the three row
  labels to be changed, split L68 before ticking graphics, and state what
  happens to L50.

### [Major] Goals and acceptance have no crosswalk; four goals have no checkable box and one box has no goal

- **Scope:** §3 L41-64 vs §8 L157-168.
- **Evidence:** the counts match (eight and eight) but the mapping does not.
  - Goal 4's template (L49-52: fill clause, `min_thickness`, `connect_pads`,
    `priority`, `layers[]`, five flags) has no box; L160-161 only checks
    `filled_polygon` survives an edit. Nothing verifies a zone round-trips
    with those fields.
  - Goal 2's ghost-diff cases (L44-46) have no box with an observable; L157
    says "truthful", which is not a field list.
  - Goal 6 bundles five mechanisms under one word; L164-165 reduces them to
    "barrier semantics", one checkbox for `.bak` ordering, ledger scope,
    forced reload and no-undo.
  - L157 collapses three item kinds × three surfaces (render, select,
    agent-visible) into one box; a partial pass (zones selectable, graphics
    not) cannot be distinguished.
  - L168 "All suites green per slice; final full run green" maps to no goal
    and names no command, so "green" is undefined.
- **Rationale:** the checklist is the merge gate; if it does not enumerate the
  goals, goals ship unchecked. Give each goal one box with an observable
  (field list, count, byte comparison, named command), and either drop the
  unclaimed box or tie it to §2's "each merged green".

### [Major] "Both stacks" is used four times and defined zero times

- **Scope:** §2 S3 L31-32; §3 goal 5 L53-54; §5 S3 L105-107; acceptance L162.
- **Evidence:** two Python consumers of `obstacles_from` exist —
  `scripts/netloom/pcb_edit.py:124` (numeric `--clearance`) and
  `scripts/netloom/view_commands.py:120` (`_route_check`, project pair rules) —
  and a third clearance path in the client, `web/src/pcb/scene.ts:207,224`
  (`clearance` / `_clearanceScan`), which does not share the obstacle code at
  all. The doc picks two and never says which, and never says whether the live
  preview is in or out.
- **Rationale:** the phase's central invariant is scoped by an undefined
  pronoun. Name the two modules, and say explicitly that the TS preview stays
  green through a keep-out until the server refuses (or that it must not).

### [Major] §7 is a limits list and an effort estimate; the standard's risk section requires mitigations

- **Scope:** §7 L147-153; standard "Risks & Mitigations".
- **Evidence:** L149-150 "Refill is destructive ... (barrier + .bak)" names a
  mitigation. L150-151 "Keep-out enforcement is exact only for the flags we
  model" has none. L152 "Zone fill staleness is warned, not fixed" has none.
  L153 "Real delta ≈ 1,500-1,900 lines over ~12 files" is not a risk.
- **Rationale:** the standard asks for failure modes *and how they will be
  mitigated*. Two of the three real risks end at the problem statement, and
  the fourth bullet is schedule data in the wrong section — and it is wrong
  (18 files listed, B2). Add a mitigation per risk (e.g. "unknown keep-out
  types: pass through and surface the DRC report; tracked in the parity row")
  and move the estimate out of §7.

## Nits

- **[Nit] Status line carries no authority trail.**
  §L3-4 gives "Status: draft for review" and dates the *swarm*, not the
  document; there is no author, no revision, no supersedes note, while the
  brief uses an Author/Date bullet block. "Sources: ... the six-lens swarm in
  `goldfish-phase5/`" cites a directory, not the decision record
  (`goldfish-phase5/consolidated.md`) or the two baseline reviews that this
  doc is supposed to answer. Name the files.
- **[Nit] §1's measurements name no board and no command.**
  L19-20 "2,421/2,473 lines reordered on a 16.6k-line board" and L15-18
  "17 ms per 6,922-point scan" match the swarm record's numbers but drop the
  fixture and the invocation, so none of them can be re-run from this
  document. One parenthetical (board file, command) per number.
- **[Nit] `Files (all touched)` is an H3 peer of the slices but is not a slice.**
  It sits between `S4` and `## 6`, reading as S5 with no behavior. Six
  production files in it (`editor.ts`, `types.ts`, `pcbWorkspace.ts`,
  `view_commands.py`, `view_api_v1.py`, `pcb_edit.py`) appear in no slice
  bullet at all, and none of the five test files is tied to the slice that
  runs it — so the list is a wish list, not a plan. Either give it its own
  subsection under a different parent or assign every path to a slice.
- **[Nit] Vocabulary drifts between §2 and §5.**
  §2 S2 L28-29 says "polyline/rect/circle/arc tools"; §5 S2 L88 says
  `gr_line|gr_rect|gr_arc|gr_circle` and L96 says "polyline/rect/circle/arc".
  There is no `polyline` or `gr_poly` anywhere, though a closed Edge.Cuts
  outline is the one thing the phase must draw. Pick the node names and reuse
  them.
- **[Nit] Goal 2's "0 removed" parenthetical is asserted for all three kinds.**
  L45-46 attaches "(today the approval card shows "0 removed")" to
  `gr_*`/zone alike; `PcbModel._geom` already returns `{net, netname}` for a
  zone (`pcb_model.py:984-991`), so a zone delete already produces a removed
  entry. State it per kind or drop the zone half.

Counts: 4 blockers, 7 majors, 5 nits.
