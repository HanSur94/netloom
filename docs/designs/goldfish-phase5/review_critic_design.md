# Design Critic Review — phase5-board-shapes.md (Mode: REVIEW)

Persona: egm-design (Design Critic). Target: `docs/designs/phase5-board-shapes.md`
(168 lines), audited against `references/resources/document_standards/feature-spec-standard.md`.
Baselines read first: `goldfish-phase5/review_zoom_out_report.md` and
`goldfish-phase5/review_comprehension_report.md`. Every code claim below was checked in
the working tree at `~/netloom`; the one
measurement (Edge.Cuts oracle) was run in `/tmp` on a copy. No repo file other than this
report was written.

Verdict: the two load-bearing calls are right. Keep-outs, not pours, are the enforcement
case (pours yield on refill), and refill must be a barrier endpoint rather than an
`apply()` command (`dry()` cannot suppress a subprocess). Everything built on those two
calls is aimed at the wrong code, ordered wrongly, or promises behaviour the interfaces
cannot express. The four slices put the fixture that verifies S2 and S3 in S4. The
clearance design claims an absolute rule that has no item-kind identity, no polygon
branch, no same-net bypass, and no path for pads. The graphics and zone design has no
author for the s-expression and does not name the module that should own it. The refill
recovery story is three primitives that do not do what the sentence says. And two
mechanisms the previous two reviews measured as impossible are still in the document
(the fill/outline hash, the `_EdgeGrid` lift). This is a §5 rewrite, not a revision.

## Blockers

### [Blocker] B1. S1 still targets code that exists and still omits the change that makes zones selectable

**Affected scope:** §1 L10-11, §2 S1 L26-27, §5 S1 L77-85, goal 1, acceptance L157-158.

**Evidence:**
- `web/src/pcb/render.ts:92-100` draws zone fills; `:102` already loops `doc.graphics`;
  `:151` already loops `doc.texts`. `netloomcore/board/document.py:137-138` already ships both
  arrays and `web/src/api/types.ts:201-215` already types them. "The client never reads
  `doc.graphics`/`doc.texts`" (§1 L10-11) is false, and §1 L8 says the opposite in the
  previous sentence.
- `web/src/pcb/scene.ts:8` already has `"zone"` in `PcbHitKind`; `scene.ts:137-141`
  already hit-tests zone outlines. "`PcbHit` gains `zone`" (§5 L78-79) is a no-op.
- The guards that actually make a zone unusable are unmentioned: `editor.ts:120`
  (`select()` clears `sel` for a zone hit), `editor.ts:144` (`toggle()` returns),
  `editor.ts:299` (drag start refuses a zone), `editor.ts:131` (`selectMany` infers `"via"`
  for anything not footprint/track). `editor.ts:84-101 findHit()` has no zone/graphic/text
  case; `render.ts:501-512 flashBox()` resolves footprint/track/via only;
  `scene.ts:146-153 allItems` and `:156-172 itemsInBox` omit all three kinds.
- Graphics/text have no hit test at all: `scene.ts:105-143` returns pad/track/footprint/zone
  only. S1 says `hitAt` includes them, then spends its bullets on renderer work instead.
- `pcb_model._geom` (`pcb_model.py:973-991`) already returns `{net, netname}` for a zone,
  so "the approval card shows 0 removed" holds for `gr_*`/`gr_text` only, not zones.

**Rationale:** three of S1's five bullets are already implemented and the one thing that
makes a zone selectable is absent, so the slice cannot meet its own acceptance ("selectable")
and an implementer following it literally rewrites a working renderer. The real S1 is
smaller: draw outlines (`render.ts:92-100`, fills-only today), drop the four guards, add
resolver cases to `findHit`/`flashBox`, extend `allItems`/`itemsInBox`, add hit tests for
graphics and text, then the agent surface and `_geom`.

**Fix:** replace the S1 bullet list with those seven items by file and symbol; delete the
"PcbHit gains three members" bullet; state that graphics/text render today and lack only
hit-test and selection.

### [Blocker] B2. The command layer and the model layer are conflated, and nothing owns the s-expression

**Affected scope:** §2 L36-37 ("no new op kinds"), §5 S2 L88-93, §5 S3 L99-101, goal 2-4.

**Evidence:**
- `view_commands._apply_pcb` (`view_commands.py:482-545`) has no `add-items` and no
  `replace` op; `netloom.MODEL_EDIT_OPS` (`netloom.py:1703-1736`) has neither;
  `pcb_edit.py` subparsers have neither. `add-items`/`replace` exist only as model ops
  (`pcb_model.py:837-874`), reachable through `m.add_items()` (`:889`) and
  `m.replace_items()` (`:885`). Nothing "already round-trips through the ledger" on any
  command surface.
- `_apply_add_items` requires a caller-supplied `(uuid ...)` and full node text
  (`pcb_model.py:838-850`); `_apply_replace` requires full node text (`:857-866`).
- There is no s-expression writer in `web/src` (no hit for `sexpr`), so "edits by `replace`"
  cannot mean the client sends node text without a second TypeScript serialiser.
- The codebase pattern for building nodes from structured fields already exists:
  `segment_node` (`pcb_model.py:98`), `via_node` (`:112`), `add_track_segment` (`:1125`),
  `place_power_symbol`/`add_net_label` on the schematic side.

**Rationale:** with the text as written, one implementer builds a TypeScript serialiser and
one builds server-side node strings in the HTTP handler; the second one duplicates
`pcb_model`'s job outside `pcb_model`, where the agent path and `pcb_edit` cannot reach it
and the model tests cannot see it. The sentence "graphics/zones ride the existing
`add-items`/`replace`/`delete`" is true of the model vocabulary and false of the command
vocabulary, which is exactly the ambiguity that produced the comprehension review's first
blocker.

**Fix:** state the layering in one paragraph: four new command ops (`add-graphic`,
`add-text`, `add-zone`, `edit-zone`), no new model op kinds, and node text authored by new
`PcbModel` methods (`add_graphic`, `add_text`, `add_zone`, `set_zone`) that compose
`add-items`/a patch op. That is smaller and safer than either generic alternative: one home
for child order, defaults and uuid minting; every caller sends fields; the ledger, `.bak`
and ghost behaviour stay in `edit()`.

### [Blocker] B3. Refill recovery is built on three primitives that do not do what the sentence says

**Affected scope:** §5 S4 L114-117, goal 6, risks L149.

**Evidence:**
- `edit_session.py:273-276 accept_entry` filters on `target` only; `undo()` (`:327-341`) and
  `redo()` select through it. `session` is never consulted, so "new session" closes nothing.
- The ledger is per project (`edit_session.py:68`), shared with `sch_model`; a truncate would
  kill schematic undo.
- `backup_once` (`edit_session.py:46-65`) returns `None` when the recorded
  `(session, board)` pair already matches, and `session` is resolved from the shared
  `edit-session.json` when the caller passes none (`:55-57`). So the intuitive reading
  (refill under the active session, `.bak` via `backup_once`) produces **no backup at all**,
  because any prior edit that session already took one.
- Forcing the backup with a synthetic session id writes that id into the project-level
  session file, which every later UI edit inherits; those edits then match the pair and take
  no `.bak` either.
- `_LOCK` (`view_commands.py:39`) is a `threading.Lock`, not a file lock; `pcb_edit.py` is a
  separate process and takes no lock at all. The server is a `ThreadingHTTPServer`
  (`netloom.py:3933`), so a refill holding `_LOCK` for the kicad-cli run also blocks every
  edit request for the duration.

**Rationale:** the barrier's only recovery path is the `.bak`, and the document specifies it
with a primitive whose whole purpose is to *skip* copies, plus a session mechanism that does
not close the ledger it is supposed to close. An implementer will follow the parenthetical
and ship a destructive, non-undoable operation whose stated safety net is conditional.

**Fix:** prescribe the order and the primitives: copy the board unconditionally (a plain
`copyfile` to a refill-named `.bak`, or `backup_once(..., force=True)`, without touching
`edit-session.json`), then run kicad-cli, then delete ledger entries whose
`target == basename(board)` (leave sibling entries and `seq` alone). Drop "new session"
entirely; it buys nothing here. Say explicitly that a concurrent `pcb_edit` write is not
excluded by `_LOCK`, and either add an advisory lock file both processes honour or record
the race as an accepted limit.

### [Blocker] B4. "Absolute, every net, both stacks" is not expressible on today's interfaces

**Affected scope:** goal 5 L52-54, §5 S3 L104-107, acceptance L162, risks L150-151.

**Evidence:**
- `via_collisions` (`pcb_model.py:300-302`) delegates as
  `segment_collisions(at, at, size, None, net, ...)`, erasing the fact that it is a via.
  `segment_collisions` therefore cannot honour the `vias` flag separately from `tracks`:
  the per-type flags, which are goal 4's whole point, have no parameter to arrive on.
- `segment_collisions` (`:280-298`) skips `obs["net"] == net` before any flag is read, then
  applies one scalar `clearance`. "Absolute" needs a bypass of both, evaluated before the
  net comparison, with no pair clearance.
- `obstacle_gap` (`:269-277`) has branches for `segment`/`via` and falls through to
  `pad_shape(obs)` (`:214-234`), which raises `KeyError: 'at'` for an outline dict.
- `shape_distance_to_segment` (`:249-260`) closes polygons with `(i + 1) % 4` while iterating
  `len(corners)`, wrong for every outline with more than four points.
- `items()` (`:665-681`) has no zones key, so `obstacles_from` (`:1244-1264`) has no source.
- `_route_check` returns on `force` (`view_commands.py:111`) and `pcb_edit._commit` skips the
  refusal on `--force` (`pcb_edit.py:275`): "absolute" is bypassable by a flag.
- Only three edit paths check at all: `_add_track` (`view_commands.py:341`), `_drag_track`
  (`:477`), `add-via` (`:527`). `move-items` (`:490-497`), `duplicate`/`paste` (`:497-506`),
  `move-footprint` (`:483-485`) and `update-from-schematic` (`:537-540`) never call
  `_route_check`, so dragging a track, pasting copper, or moving a footprint into a keep-out
  is unchecked. Pads have no check path whatsoever, yet acceptance L162 promises "pads".
- Risks L150-151 already concedes "exact only for the flags we model" and "unknown types
  passed through".

**Rationale:** the design names one of seven touch points (`obstacles_from`) and sells a total
rule ("hard obstacle for all nets", acceptance "blocks tracks/vias/pads/pours of every net in
both stacks") that the architecture can only deliver for newly inserted tracks and vias.
That is a correctness promise with a documented hole in the same document; users will trust
the green preview and the refusal wording.

**Fix:** choose one scope and write it down. Recommended: "the editor refuses a *new track or
via* whose copper touches a keep-out whose `tracks`/`vias` flag is `not_allowed`, for every
net including 0/""; everything else (moves, pastes, footprint moves, zones) is left to
kicad-cli DRC, which is the authority". Then the acceptance box names the two surfaces it can
actually assert. Add the DRC-only option to §6 Alternatives with its rejection reason, since
the standard's Alternatives Rule requires the not-building case. If the wider promise stays,
then `segment_collisions` needs an item-kind parameter, a `blocked` obstacle branch ahead of
the net skip, a polygon branch, the `% len(corners)` fix, zones in `items()`, a force
decision, and `_route_check` calls in the four missing paths.

## Majors

### [Major] M1. The fixture is the phase's bootstrap, not S4's tail

**Scope:** §2 S4 L33-34, §5 S2 L94-95, acceptance L159-161 and L166.

**Evidence:** `samples/rc_led/rc_led.kicad_pcb` has exactly one Edge.Cuts node, a `gr_rect`
at `:804-814`, and no `(zone ...)` node; no sample board in the repo has one (only
`zone_connect` pad properties in `.scratch-autoroute/macropad.kicad_pcb`). §1 L20 states "No
zoned fixture exists". S2's only real oracle is "keeps `kicad-cli drc` clean (fixture:
rc_led_zone)" (L94-95), and S3's acceptance is "zone edit carries `filled_polygon` (pour
survives)" (L160-161), which needs a filled zone to exist. Both run before S4 creates it.

**Rationale:** as ordered, two of four slices merge without the artifact their acceptance
names, and the third slice's fixture is coupled to the endpoint merge. The fixture is data
plus a golden run, not refill code: it can be committed first and de-risks everything after.

**Fix:** make it S0: copy `rc_led.kicad_pcb`, `.kicad_pro` and `.kicad_sch` (the DRC authority
is the project), hand-write one zone and one keep-out node, run
`kicad-cli pcb drc --refill-zones --save-board` once, commit the result and the expected
outputs. S4 then contains only the endpoint and the UI.

### [Major] M2. S3 merges the phase's one correctness-critical geometry with its largest UI

**Scope:** §5 S3 L98-109.

**Evidence:** the slice contains the add-zone command, the `_geom` fix, the clearance rule
(`obstacle_gap`, `segment_collisions`, `_EdgeGrid`), and three UI features (net picker, flag
matrix, vertex dragging). The clearance rule is pure Python and headless-testable today; the
UI is not.

**Rationale:** the riskiest change (the invariant the phase exists for) is bundled with the
largest canvas surface, so a defect in either hides behind the other and the merge size
doubles. The standard's risk section is about isolating failure modes; the split does the
opposite.

**Fix:** S3a zone/keep-out data + commands, S3b clearance (Python tests only, can merge with
no canvas change), S3c zone inspector/vertex UI. That also gives the keep-out rule its own
review.

### [Major] M3. Zone editing by whole-node `replace` is the expensive, fragile path; the codebase already has the right one

**Scope:** §2 L36-37, §5 S3 L99-101, goal 4 L49-52.

**Evidence:** `_apply_replace` (`pcb_model.py:857-874`) swaps the entire node for caller text
and stores `old_sexpr` for the inverse. `_apply_set_zone_net` (`:948-972`) already patches a
zone's net fields in place and leaves every child (`filled_polygon` included) untouched.
Zone fills are full point lists in the payload (`document.py:123-127`), and §1 L15-20 puts a
pour at 6,922 points.

**Rationale:** "carry the existing `filled_polygon`" through a replace means the client sends
thousands of points back on a net change, the server trusts them, and the ledger stores the
old whole node as the inverse. That is megabytes per edit and a formatting-drift hazard for a
field the edit does not touch. The in-place patch makes "the pour survives" an invariant
instead of caller discipline, and the inverse is a few field values.

**Fix:** specify an `edit-zone` patch op modelled on `set-zone-net` (net, layers, keepout
flags, priority, clearance), each field with its own inverse, and keep `replace` for
duplicate/paste/undo only.

### [Major] M4. "Editing carries `filled_polygon`" is wrong for outline edits

**Scope:** goal 4 L49-52, §5 S3 L99-101, acceptance L160-161.

**Evidence:** the zone payload carries both `outline` and `fills` (`document.py:123-127`), and
§1 L15-18 says the filler carves a channel around obstacles, so fill geometry is derived from
the outline. The design states the carry rule without qualifying which edits.

**Rationale:** carrying an old fill across a moved vertex ships a fill that does not match
its own outline: the exact stale-fill state DRC reports and the phase's own §1 calls the
warning case. "Pour survives" and "no stale fills" are mutually exclusive if every edit
carries fills.

**Fix:** split the rule: net/layer/flag/priority edits keep `filled_polygon`; outline edits
drop it and mark the zone unfilled (refill is the fix), or refuse the outline edit until
refilled. State which, per edit field.

### [Major] M5. The refill endpoint forks the DRC invocation it already has, and leaves the failure contract open

**Scope:** §5 S4 L111-118.

**Evidence:** `view_api_v1.run_check` (`:361-395`) already builds
`pcb drc --format json --severity-all -o`, adds `--schematic-parity` when a sibling
`.kicad_sch` exists (`:369-370`), parses the JSON and never trusts the exit code; it also
already reads `report["kicad_version"]` (`:383`). `kicad_drc.py:76-77` builds the refill
variant. The design builds a third copy and names neither. `kicad-cli pcb drc --help`
confirms `--save-board` exists and requires `--refill-zones`; it also confirms
`--exit-code-violations`, so the accurate rule is "the default exit code is 0 even with
violations", not "exit code untrustworthy".

**Rationale:** three builders of one command line drift: the Refill report and the Check
button will disagree the moment `--schematic-parity` is on one and not the other. And the
design never says what the endpoint returns when the post-refill DRC has errors, although by
then the board is already rewritten (`--save-board` saves before the check returns).

**Fix:** extend `run_check(refill=True)` with `--save-board`, return
`{fills_before, fills_after, kicad_cli_version, drc}` beside `violations`; define
`fills_before/after` (zones with fills vs `filled_polygon` nodes vs points); define the error
contract (200 with `drc.errors > 0` and `saved: true`, or 409 with the same body); name the
client refresh (an SSE/revision bump, since `_model` and `document` caches are text/mtime
keyed and need no code).

### [Major] M6. The stale-fill bbox hash is still specified, and it cannot be true

**Scope:** §5 S4 L119-121, risks L152.

**Evidence:** the zone payload has `outline`, `fills`, net, layers, name, keepout
(`document.py:119-127`) and no prior hash or timestamp. The fill is inset by clearance and
thermal gap (the document's own §1 L15-18), so a hash of the fill can never equal a hash of
the outline. The acceptance list does not mention staleness at all.

**Rationale:** a `stale` flag computed that way is permanently true, which is worse than no
flag: it trains the user to ignore the warning that is supposed to justify the refill button.
This was measured and cut by both prior reviews; the design still carries it, so it is a
contradiction with its own evidence pack, not an open question.

**Fix:** cut the bullet and the risk line. If a hint is ever wanted, keep the refill
timestamp in the refill response and compare file mtime; later, when someone asks.

### [Major] M7. The `_EdgeGrid` lift is still specified, and it is both dead weight and unsafe

**Scope:** §5 S3 L106-107, goal 5.

**Evidence:** `netloomcore/board/connectivity.py:152-165` returns the plain edge list for
`len(poly) <= 64` and only builds a grid above that; `_GRIDS` (`:147`) is keyed by
`id(poly)` and never evicted. Keep-out outlines are hand-drawn, single to low double digit
vertices, so the grid branch never fires for the geometry this phase adds.

**Rationale:** exporting an identity-keyed, process-lifetime cache into `view_api_v1` buys
nothing measurable and can return another polygon's edges after id reuse. The design repeats
the swarm's own "outlines are small/static" note while adding machinery that contradicts it.

**Fix:** delete the bullet. Walk the polygon edges; if an outline ever exceeds 64 points,
`_edges` already handles it in place.

### [Major] M8. Keep-out flags never reach the client, and `document.py` is missing from Files

**Scope:** goal 4 L49-52, §5 S3 L104, L108, Files L123-131.

**Evidence:** `netloomcore/board/load.py:301-316 _zone` collapses the `keepout` child to a bool;
`netloomcore/board/document.py:123-124` forwards that bool; `web/src/api/types.ts:284` types it
as `boolean`. `document.py` is not in the file list, though `load.py` and `types.ts` are.

**Rationale:** the inspector's flag matrix (L108) has no source of truth, so it will show
defaults and write them back on save, silently rewriting real flags. That is data loss in a
feature whose purpose is to model flags.

**Fix:** add `document.py` to the slice, pin the payload shape (five `allowed|not_allowed`
enum strings or five bools, one choice used in all three places), and say whether
`keepout: bool` survives for back-compat.

### [Major] M9. The agent surface is described by a category error and cannot express the new arguments

**Scope:** §5 S1 L82-83, goal 2.

**Evidence:** `MODEL_EDIT_OPS` (`netloom.py:1703-1736`) is `kind -> op -> args`, and
`_model_pcb_edit` (`:1910-1928`) raises `ValueError("bad op")` for anything absent, so
"include the three kinds" has no meaning. There is no `list-items`: the route is
`/model-items` (`handle_model_items`, `:3304-3331`) and it returns `PcbModel.items()`, the
same payload the collision helpers and `pcb_edit items` consume. `_model_arg`
(`:1809-1828`) supports `num`, `point`, `points`, `ids`, `str`, `enum`, `net` only: no bool,
no list of strings, no nested object, and `agent_core._arg_schema` mirrors that set.

**Rationale:** `layers[]` and `keepout{}` would be advertised to the model as strings and
rejected at the trust boundary, so `add-zone` is uncallable by the agent, which is goal 2.
Adding zones to `items()` also changes the payload of `/model-items` and every collision
call, a consequence the design does not acknowledge.

**Fix:** name the four command ops and their arg rules, add the two missing rule types (and a
bool), state where dispatch happens, and say whether zones enter `items()` or a separate
`keepouts()` accessor. Drop "list-items" in favour of `/model-items`.

### [Major] M10. The acceptance section measures almost nothing, and one box contradicts the goals

**Scope:** acceptance L157-168, goal 5, §4 L70-71.

**Evidence:** L162 reads "blocks tracks/vias/pads/pours of every net in both stacks; pours do
not", while goal 5 says pours are excluded and §4 says pours yield. "Both stacks" is never
defined (`pcb_edit.py:124-190` and `view_commands._route_check`; a third,
`scene.ts:224-258`, is the live preview and has no zones at all). L159 ("Edge.Cuts outline
drawn in-app keeps `kicad-cli drc` clean") passes for a wrong draw: measured on a copy of
`rc_led`, appending a second closed `gr_rect` inside the existing outline gives 0 violations,
and the baseline is already 0. L157 has no field list for "truthful"; L167 names no file;
L168 names no commands.

**Rationale:** an acceptance list is the design's only executable contract, and none of these
can fail for the reason they claim to test. The pours clause is self-contradictory inside one
sentence, so the reviewer cannot tell which rule is being promised.

**Fix:** one box per behaviour with the command and the expected output (pytest node id,
kicad-cli invocation, response keys). Replace the Edge.Cuts oracle with delete-and-redraw: an
outline with one edge missing must fail DRC, the closed redraw must pass. Split pours into
"a pour inside a keep-out with `copperpour: not_allowed` is refused by DRC" versus "pours do
not obstruct routing".

## Nits

- **[Nit] N1. `_geom` zone-net "fix" has no target state.** `pcb_model.py:973-991` already
  returns `{net: 0, netname: "GND"}` for `(net "GND")`, and `_Nets.of`
  (`netloomcore/board/load.py:120-136`) resolves the name for the payload. Say whether the ghost
  card wants a netcode (then `_geom` needs the model's net map) or a name, and whether zone
  `_geom` should carry outline/layers so the S1 ghost case has geometry at all.
- **[Nit] N2. `add-graphic {kind, ...}` omits `gr_poly` and leaves arc/circle points
  undefined.** The loader reloads `gr_arc` as `t: "poly"` (`netloomcore/board/load.py:159-163`)
  and `types.ts:201` has no arc kind, so the tool and the hit test disagree before and after
  reload unless `points` is defined per kind. Say polyline to one `gr_poly` versus N
  `gr_line`.
- **[Nit] N3. `PcbHit` needs no new members.** `kind` plus `uuid` identify the item and
  `flashBox(scene, uuid)` already resolves by uuid (`render.ts:501-512`); a zone member
  already exists. Add lookup cases instead of copying payload into the hit.
- **[Nit] N4. "Model cache invalidated" is free.** `_model` (`view_commands.py:168-180`)
  reloads when the file text differs from `_saved_text`; listing it as work invites a second
  invalidation path that races the first.
- **[Nit] N5. Two UI features carry no acceptance box.** The text tool (L96) and zone vertex
  dragging (L108-109) are polish on shapes nobody draws twice; vertex dragging also needs to
  name the drag machinery it reuses (`trackDrag`/`st.translate`) or it is a second editor
  mode. Cut both or tie them to a box.
- **[Nit] N6. Parity has no file name and one row is already wrong.** The matrix is
  `docs/design/netloom-v6-parity.md`; "row 69" is a line number, and line 50 already reads
  "footprint / pad / track / via / zone" as selectable, which contradicts S1. Name the file
  and reconcile row 50 inside the same edit.

## Direct answers

**Is the four-slice split correct?** The feature boundaries are right; the order and the
fixture placement are not. S1 to S2 to S3 is the correct dependency chain once S1 is rewritten
to fix selection rather than rendering. The fixture must be S0, because S2's DRC oracle and
S3's "pour survives" oracle both need a zoned, refilled board that only S4 creates today. S3
should also be split: the clearance rule is headless geometry and should not ride with the
largest canvas surface in the phase.

**Is keep-out-only clearance the right architecture, versus "keep-outs block, warn on stale
fills"?** The asymmetry is right and measured: pours yield on refill, keep-outs do not, so
modelling pours as obstacles buys an 857 ms pointer path for a rule DRC already enforces by
carving. The simpler architecture is also the correct one, but the design did not write it
down: keep-outs block *new copper insertion* in the one shared function both stacks call
(`pcb_model.segment_collisions`), and stale fills are left to DRC, whose report the app
already parses. What the design wrote instead is a total rule across four edit paths that do
not check, with per-type flags that cannot reach the check, and with a `force` bypass. Scope
the promise to what the interfaces can assert and put the DRC-only option in Alternatives.

**Generic `add-items` or a purpose-built `PcbModel` method?** Purpose-built, and it is both
smaller and safer. Generic `add-items` looks smaller only if you ignore who writes the
node text: either a ~300-line TypeScript serialiser (a second source of truth for every
template, invented for this phase) or string building in the HTTP handler, outside
`pcb_model`, where the agent path and `pcb_edit` cannot reuse it. A method that builds the
node the way `segment_node`/`via_node` already do, and commits through `add-items`, is a few
lines per kind, mints the uuid server-side, keeps defaults next to the template, and leaves
the ledger, `.bak` and ghost behaviour in `edit()` untouched. The same argument applies to
zone edits: patch fields in place like `set-zone-net` rather than round-tripping thousands of
fill points through `replace`.

**What is the refill barrier's correct shape?** Endpoint, yes; `_LOCK`, no; new session, no;
`backup_once`, no. Correct order: unconditional copy of the board to a refill-named `.bak`
(not `backup_once`, which skips when the session/board pair already matches, and not a
synthetic session, which changes what every later UI edit inherits), then
`kicad-cli pcb drc --refill-zones --save-board` through the existing `run_check` builder, then
delete ledger entries whose `target` is this basename (siblings and `seq` untouched), then
drop/bump the cached model and the client revision, then return fills counts, the kicad-cli
version and the parsed report. Say that the board is saved even when DRC then reports errors,
and say whether a concurrent `pcb_edit` write is excluded or accepted.

**What the design still contradicts from Stages 5 and 6.** B1 (S1 phantom work), M6 (fill
hash), M7 (`_EdgeGrid`), M8 (flags never delivered, `document.py` missing), M9 (MODEL_EDIT_OPS
category error and nonexistent `list-items`), M10 (unmeasurable acceptance, pours clause). The
two prior reports proved each of these in the working tree; the document carries them
unchanged, so they are not disagreements about judgment, they are stale text.

## Standard compliance (feature-spec-standard.md)

- **Problem statement:** present and measured. Pass.
- **Goals and non-goals:** present; goal 5 contradicts acceptance L162 and §4 L70-71. Fail as
  written.
- **Proposed architecture:** component list present, data flow and ownership of the
  s-expression absent; the layering between command ops and model ops is not stated. Fail.
- **Alternatives considered:** five entries, all about scope trimming. Missing: the
  DRC-only enforcement option, the generic-op versus purpose-built model method choice, and
  the fixture-first ordering. The Alternatives Rule requires the rejected paths that a
  reviewer would otherwise propose. Fail.
- **Risks and mitigations:** two risk lines are contradicted later (partial keep-out coverage
  versus "absolute"; destructive refill versus a conditional `.bak`). Fail.
- **Acceptance:** unmeasurable in six of eight boxes; one self-contradictory. Fail.

Counts: 4 blockers, 10 majors, 6 nits.
