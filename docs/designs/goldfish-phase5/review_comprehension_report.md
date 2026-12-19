# Comprehension Review — phase5-board-shapes.md (Mode: REVIEW)

Persona: egm-comprehension (naive reader, no institutional memory). Target:
`docs/designs/phase5-board-shapes.md`, all 168 lines, against
`phase5-board-shapes-brief.md` (revised) and the swarm record in
`goldfish-phase5/`. Every code claim below was checked by opening the file in
the working tree; line numbers are from that tree, not from the document's
summary of it.

Verdict, first: the document reads well as a plan and not at all as a spec.
For the two slices that carry the work (S1, S3) it spends its words on code
that already exists and omits the code that must change. For the two
mechanisms that carry the risk (keep-out clearance, refill) it states the
outcome and none of the contract. An implementer following it literally
would rewrite a renderer that already works, fail S1's own acceptance
criterion, 500 on the first keep-out, and either destroy the schematic's
undo or leave post-refill bytes undoable. Findings: 4 blockers, 11 majors,
8 nits.

## 1. Explain-back — what I understand will be built

Four merges, green individually, in order.

- **S1** — the client and the agent learn that zones, graphics and texts
  exist. The scene data gains the three arrays; `allItems`, `itemsInBox` and
  `hitAt` include them; `PcbHit` gains `zone`/`graphic`/`text` members;
  render draws zone outlines (keep-outs currently draw nothing); the Python
  side adds the three item kinds to `MODEL_EDIT_OPS` and `list-items`; the
  ghost diff learns `gr_*`, text and zone-outline cases so the approval card
  stops saying "0 removed".
- **S2** — draw and edit `gr_line|gr_rect|gr_arc|gr_circle` and PCB text
  through `add-graphic {kind, points|rect, layer, width}` and
  `add-text {text, at, size, layer}`, edited with `replace`, removed with
  `delete`. Templates live in `pcb_model`; the writer round-trips what we
  emit, so the template is the correctness budget. Edge.Cuts is the same
  tool with `layer: "Edge.Cuts"`. Toolbar entries, a polyline/rect/circle/arc
  tool, inspector edit.
- **S3** — `add-zone {points, net, layers[], keepout?: {tracks, vias, pads,
  copperpour, footprints}}`, `edit-zone` as `replace` that carries the
  existing `filled_polygon` children so the pour survives, `delete` as-is.
  Fix zone net parsing in `_geom`. Keep-out outlines become obstacles in
  both clearance stacks, blocking every net absolutely (no pair clearance);
  `_EdgeGrid` is lifted from `netloomcore/board/connectivity.py` to keep the scan
  cheap. Inspector: zone net picker, keep-out flag matrix, vertex dragging.
- **S4** — `POST /api/v1/pcb/refill`, not an `apply()` command: `_LOCK`,
  session `.bak` via `backup_once`, `kicad-cli pcb drc --refill-zones
  --save-board --format json`, ledger closed for the file, model cache
  invalidated, `{fills_before, fills_after, kicad_cli_version, drc}` back.
  Idempotence oracle (second refill byte-identical). UI: Refill button, fills
  count, stale-fill warning from a fill-vs-outline bbox hash. New
  `samples/rc_led_zone/` fixture hosting the pytest and Playwright oracles.

What I could not recover from the document, and had to guess (all four are
filed below): which *specific* lines in `editor.ts` make zones unselectable;
who serialises the s-expression for an add or an edit; what a keep-out
actually looks like in the file; what "the ledger is closed for the file"
means mechanically.

## 2. Findings

### [Blocker] "Edits by `replace`" has no client half and no command-surface half

**Affected scope:** §2 (L36-37), §5 S2 (L88-90), §5 S3 (L99-101), goal 4.

**Why it blocks:** the document says graphics and zones "ride the existing
`add-items` / `replace` / `delete` ops". Two of those do not exist where the
reader will look. `view_commands._apply_pcb` (L470-545) has no `add-items`
and no `replace` op at all; `netloom.MODEL_EDIT_OPS` has neither;
`pcb_edit.py`'s subparsers have neither. `add-items` and `replace` exist only
as *model* ops (`pcb_model.py:830-880` `_apply_add_items` / `_apply_replace`),
reachable through `m.add_items()` / `m.replace_items()`. Only `delete` is
already wired end to end (it takes any uuid, `item_spec` carries the sexpr and
index for byte-exact undo). Worse, `replace` takes `{uuid, sexpr}` — raw node
text — and there is no s-expression writer anywhere in `web/src` (no hit for
`sexpr` in `web/src/**`). So "edits by `replace`" cannot mean "the client
sends node text" without inventing a TypeScript KiCad serialiser, which is
~300 lines and a second source of truth for every template. Two competent
implementers will build two different architectures from this paragraph.

**What must be pinned:** state that the four new *command* ops
(`add-graphic`, `add-text`, `add-zone`, `edit-zone`) take structured fields,
that `pcb_model` builds the node text, and that `edit-zone` patches the
existing node in place (preserving `filled_polygon`) instead of replacing it
from caller-supplied text. Say explicitly that no new *model* op kinds are
added — the existing `add-items` / `replace` / `delete` do the work — and
that the new names are command-surface vocabulary. Name the three places each
op must be registered (§ see M5).

### [Blocker] S1 is aimed at code that already exists, and omits the change that makes zones selectable

**Affected scope:** §1 (L8-13), §2 S1 (L26-27), §5 S1 (L77-85), goal 1,
acceptance L157.

**Why it blocks:** the document contradicts itself inside §1. L8-9 says
graphics, Edge.Cuts, zones and text "render (fills only)"; L10-11 says "the
client never reads `doc.graphics`/`doc.texts`, so anything drawn would be
invisible". The second claim is false: `render.ts:102` already loops
`doc.graphics`, `render.ts:151` already loops `doc.texts`, and
`netloomcore/board/document.py:137-138` already ships both in the payload
(`types.ts:330-332` already types them). `scene.ts:8` already has `"zone"`
in `PcbHitKind` and `scene.ts:137-141` already hit-tests a zone outline and
returns a zone hit. So three of S1's five bullets are already done, and the
naive reader cannot tell which of the two §1 sentences to believe.

The actual gap is these unmentioned places:
`editor.ts:120` (`select()` clears `sel` for any zone hit),
`editor.ts:144` (`toggle()` returns early for zones),
`editor.ts:299` (drag start refuses a zone hit — so zone dragging silently
becomes a rubber-band box), `editor.ts:131` (selectMany infers the kind as
"via" for anything that is not a footprint or track, so a zone uuid coming
back from a box select or a reload resolves to null), `editor.ts:84-101`
(`findHit` handles track/via/pad/footprint only), `render.ts:501-512`
(`flashBox` resolves footprint/track/via only), `scene.ts:146-153`
(`allItems`) and `:156-172` (`itemsInBox`). The selector test tells you which
of these matters: delete, duplicate and move all read `state.sel`.

**What must be pinned:** drop the false claim; state that graphics/text
*render* today and only lack hit-test/selection; list the four guards and the
three resolver functions by file and symbol; say what `findHit(uuid)` must
return for a zone/graphic/text (kind, uuid, and `net: ""` for graphics/text,
matching the existing footprint convention) and that `flashBox` derives the
box from the item, not from a new `PcbHit` member. Delete the "PcbHit gains
three members" bullet unless something consumes them.

### [Blocker] Keep-out clearance has five independent failure points and the document names one of them

**Affected scope:** §5 S3 (L104-107), goal 5 (L52-54), acceptance L162.

**Why it blocks:** "outline polygon + per-type flags in `obstacles_from`" is
not implementable against the current shapes:

1. `PcbModel.items()` (`pcb_model.py:665-681`) returns only `nets`,
   `segments`, `vias`, `pads`. There are no zones in it, so `obstacles_from`
   (`:1244-1264`) has nothing to read. Either `items()` grows a `zones` key
   plus a `_zone_spec()` builder, or the obstacle list is built from the tree
   directly — the document has to choose, because the same `items()` output
   is the contract for `pcb_edit items`, the collision helpers and the
   `/model-items` payload.
2. `obstacle_gap` (`:269-277`) has branches for `segment` and `via` only and
   falls through to `shape_distance_to_segment(pad_shape(obs), ...)`;
   `pad_shape` (`:214-234`) reads `at`/`size`/`shape`, so an outline dict
   raises `KeyError: 'at'` on the first keep-out. A `polygon` branch is
   required and is not mentioned.
3. `shape_distance_to_segment` (`:258-260`) closes every polygon with
   `corners[(i + 1) % 4]` while iterating `range(len(corners))` — correct
   only for 4-vertex pads. Any keep-out with 5+ points gets one wrong edge.
4. `segment_collisions` (`:286-289`) drops same-net obstacles *before* any
   flag is consulted, so a keep-out (net 0, the normal case) is invisible to
   every net-0 track and via — exactly the case goal 5 says must block.
5. `_route_check` (`view_commands.py:142-152`) then multiplies the result by
   the project's pair clearance (net class max), which "no pair clearance —
   absolute" explicitly forbids; and `_route_check` returns immediately when
   `force` is set (`:111`), so "absolute" is bypassable by `force=true` and
   by `pcb_edit --force`.

The document also never says what `segment_collisions` returns for a keep-out
hit or what the refusal says. Today a hit is
`{uuid, kind, net, gap_mm}` and the refusal is
`"refused: N collision(s) with other-net copper: ..."` — a keep-out reported
as "other-net copper" is wrong text on a user-facing error.

**What must be pinned:** the `items()`/`obstacles_from` source; the
`{"kind": "keepout", "uuid", "outline", "flags"}` obstacle dict; the polygon
branch and the `% (len(corners))` fix; a `blocked` marker that is evaluated
*before* the net comparison and bypasses `_route_check`'s pair clearance; the
exact hit dict and the exact refusal sentence (e.g. "refused 1 keep-out
violation(s): keepout 1a2b3c4d blocks track F.Cu (tracks not_allowed)");
whether `force` overrides it (recommend: no — otherwise "absolute" is a lie);
and the threshold: "absolute" must mean overlap of copper and outline
(gap < 0 after `width/2`), or the zone's clearance, not both by accident.

### [Blocker] "Ledger closed for the file (new session)" does nothing, and a truncate kills sibling undo

**Affected scope:** §5 S4 (L114-116), goals 6, risks L149.

**Why it blocks:** there is one ledger per *project*
(`edit_session.py:68`, `<project>/.netloom-workflow/edit-undo.jsonl`), shared with
`sch_model`. Undo/redo select entries with `accept_entry`
(`:273-276`), which filters on `entry["target"]` only — the `session` field is
never consulted. So "new session" does not close anything: a post-refill
`undo` would happily re-apply a pre-refill edit onto refilled bytes. The
parenthetical in the document is the mechanism an implementer will trust. If
they instead read "closed" as truncation, the schematic and every sibling
board lose their undo history — the same ledger file. Both readings are
plausible from the sentence.

A second trap in the same sentence: `backup_once` (`:46-65`) copies only when
the (session, board) pair changes. If the refill takes a new session *before*
calling it, the `.bak` is the pre-refill bytes (correct). If it copies after
the kicad-cli write, the `.bak` is post-refill (useless). The document says
"session .bak via `backup_once`" with no order, and the `.bak` is the only
recovery path a non-undoable operation has.

**What must be pinned:** the order (new session id → `backup_once` →
kicad-cli → ledger surgery), the exact surgery ("rewrite the ledger keeping
entries whose `target` is not this basename; leave every sibling entry and
`seq` ordering alone"), that undo/redo do not filter by session, and what the
`.bak` means once subsequent edits continue under the refill's session
(they will not take another `.bak`, so recovery lands at pre-refill).

## Majors

### [Major] The stale-fill bbox hash cannot be computed from anything the app has

**Scope:** §5 S4 (L119-121), risks L152.

The zone payload (`document.py:119-126`) carries `outline`, `fills`, `net`,
`layers`, `name`, `keepout` — no refill timestamp, no previous hash. A fill is
inset from the outline by clearance and thermal gap (the document's own §1
L15-18 says the filler carves a channel), so fill-bbox and outline-bbox never
coincide and a hash of one can never equal a hash of the other; `stale` would
be permanently true. No acceptance box mentions staleness. **Pin:** cut it, or
record a refill timestamp in the refill response/file mtime and compare that —
later.

### [Major] Lifting `_EdgeGrid` buys nothing and imports an identity-keyed cache

**Scope:** §5 S3 (L106-107), goal 5.

`connectivity.py:152-165` returns the plain edge list for polygons with
`<= 64` points and only builds a grid above that; keep-out outlines are
hand-drawn, single- to low-double-digit vertices, so the grid branch never
fires for this phase's geometry. `_GRIDS` (`:147`) is keyed by `id(poly)` and
never evicted, so a long-lived server can return another polygon's edges after
id reuse. The document's own §1 calls pours expensive and says nothing
measuring outlines — and the swarm record says outlines are "small/static
(cheap)". **Pin:** delete the bullet, or state the measured trigger and name
the exported function (`keepout_edges(poly)`), not "the class".

### [Major] A keep-out's node is never distinguished from a normal zone's

**Scope:** §5 S3 (L99-104), goal 4 (L50-52), files L127.

Goal 4 says keep-outs carry "the five per-type flags the readers currently
collapse", but the document never says how the *node* differs: no net /
`net_name`, a `keepout` child holding five `allowed|not_allowed` atoms (the
value type is unstated — booleans in the proposed JSON, enums in KiCad), no
`filled_polygon`, and whether a `fill` clause is still emitted (KiCad writes
one even for keep-outs). It also never says the flags must reach the client:
`load.py:315` collapses them to `keepout: bool`, `document.py:124` forwards
the bool, `types.ts:284` types it as `boolean`. `document.py` is missing from
the Files list, so the flag matrix in L108 has no source of truth and would
render defaults and overwrite the real flags on save. **Pin:** the keep-out
node text verbatim, the JSON shape for the five flags (`{tracks: "allowed" |
"not_allowed", ...}` or five bools — pick one and use it in all three
places), `document.py` in the file list, and whether `keepout: bool` stays for
back-compat.

### [Major] `add-graphic` does not map onto the generic add op

**Scope:** §5 S2 (L88-96).

The signature `{kind, points|rect, layer, width}` leaves out everything the
node needs:

- **uuid.** `_apply_add_items` (`:838-850`) requires a `(uuid ...)` and
  rejects a missing or duplicate one. Nothing in the document mints it.
- **fill and stroke type.** `gr_rect` in `rc_led.kicad_pcb:804-814` is
  `(gr_rect (start ..) (end ..) (stroke (width 0.1) (type default))
  (fill no) (layer "Edge.Cuts") (uuid ..))` — start, end, stroke, fill,
  layer, uuid. `gr_line` (`Arduino_Mega.kicad_pcb:3813-3822`) is start, end,
  stroke, layer, uuid — **no fill clause**. One template cannot serve both. A
  missing `fill` or `type` is a guess the reader has to make, and `add-graphic`
  has no `filled` field even though the reader and renderer both expose it.
- **arc and circle.** `points|rect` does not cover `gr_arc` (start/mid/end,
  collinear-checked) or `gr_circle` (center + radius, or center + rim). The
  payload models a circle as `c` + `r` and everything else as `pts`
  (`document.py:38-41`), and the loader reloads an arc as `t: "poly"`
  (`load.py:159-163`), so hit-testing differs before and after reload. The
  document must say what `points` means per kind, or the UI and the template
  disagree.
- **text.** `gr_text` is `("text"` atom first, then `(at x y [angle])`,
  `(layer ..)`, `(uuid ..)`, `(effects (font (size h w) (thickness ..)))`
  (`Arduino_Mega.kicad_pcb:4028-4038`). `add-text` has no angle (and the angle
  lives *inside* `at`, while the payload keeps `at` and `angle` separate), no
  thickness, no justify, no mirror. Six defaults to pin, not one.
- **gr_poly.** The reader handles it and `ITEM_HEADS` accepts it; it is the
  only one-node closed Edge.Cuts outline. Absent from `kind`, so a closed
  outline is N `gr_line` nodes.

**Pin:** one table, kind → exact child order + defaults, plus who generates
the uuid (server, uuid4) and whether `points` is a polyline (N points → one
`gr_poly`) or exactly two (`gr_line`).

### [Major] Command-surface inventory is wrong, and `list-items` does not exist

**Scope:** §5 S1 (L82-83), goal 2, files L123-131.

- `MODEL_EDIT_OPS` is `kind -> op -> args` (`netloom.py:1703-1736`), i.e. it
  contains *ops*, not item kinds. "include the three kinds" is a category
  error; what is needed is `add-graphic` / `add-text` / `add-zone` /
  `edit-zone` entries with arg rules, plus dispatch cases in
  `_model_pcb_edit` (`:1910-1928`), which today raises `ValueError("bad op")`
  for anything unknown.
- There is no `list-items`. The route is `GET /model-items`
  (`handle_model_items`, `:3304-3331`) and the function is
  `PcbModel.items()` — the same one that feeds the collision helpers, so
  adding `zones`/`graphics`/`texts` changes the payload the UI overlays and
  `pcb_edit items` counts read.
- There are four edit surfaces, not one: `view_commands._apply_pcb` (the
  browser, `web/src/api/client.ts:78`), `MODEL_EDIT_OPS` + `_model_pcb_edit`
  (the agent), `PCBEDIT_OPS` + `/pcb-edit` (`netloom.py:2145`, legacy but
  routed), and `pcb_edit.py`'s subparsers (CLI). The Files list names
  `netloom.py` and `pcb_edit.py` without saying which of their paths change.

**Pin:** the op names, the surface each is registered on, and whether the
legacy `/pcb-edit` path is in scope (or explicitly not).

### [Major] The agent arg whitelist cannot express `layers[]` or `keepout{}`

**Scope:** §5 S3 (L99-101), goal 2.

`_model_arg` (`netloom.py:1809-1828`) supports `num`, `point`, `points`,
`ids`, `str`, `enum`, `net` — there is no list-of-strings and no nested
object, and no bool. `_arg_schema` in `agent_core.py:88-112` mirrors that set
and falls back to `{"type": "string"}` for anything unknown, so a `keepout`
object would be advertised to the model as a string. `add-zone` as specified
cannot be called by the agent at all until both functions grow the two rule
types (and a bool). **Pin:** the two new rule types, their validation, and
the generated JSON-schema fragment.

### [Major] Making items selectable quietly changes move and duplicate semantics

**Scope:** §5 S1 (L77-79), §5 S3 (L108-109).

`view_commands` `move-items` (`:492-496`) accepts any uuid and
`pcb_model._translate_node` (`:1035-1044`) already shifts zones and board
graphics via `shift_points`; `pcb_duplicate`
(`view_bulk.py:655-680`) already clones zones and maps their points. But the
agent path `_model_pcb_edit` `move-items` (`netloom.py:1912-1919`) refuses
anything whose head is not `segment`/`via`/`footprint` with "not a movable
item". So after S1 the browser can drag a zone and the agent cannot, for the
same uuid. The document never states whether zones/graphics/texts are
movable, duplicable or rotatable, yet `allItems` is also the "select all"
list (Ctrl+A → delete). **Pin:** per kind and per surface: movable (with the
existing translate), duplicable (existing), rotatable (probably not), and
what happens to `filled_polygon` when a zone moves.

### [Major] "Absolute every net" collides with force, with vias, and with `F&B.Cu`

**Scope:** goal 5, acceptance L162.

Three unrelated rules are mixed in one sentence: per-type flags (item kinds),
"every net incl. 0", and "no pair clearance". Beyond the missing mechanics
(B3), the acceptance itself is not decidable: `_route_check` returns early on
`force`; `via_collisions` (`pcb_model.py:300-302`) calls
`segment_collisions(..., layer=None, ...)` and `layer_match` (`:262-267`)
treats `None` as "any copper layer", so a single-layer keep-out blocks a via
on layers it does not cover; and `layer_match` only recognises `"*.Cu"`, so a
keep-out written as `(layers "F&B.Cu")` matches nothing. **Pin:** block item
kind K when K's flag is `not_allowed`, for every net, on the keep-out's
layers (with `F&B.Cu` expanded), and say whether force overrides.

### [Major] S2's oracle needs the fixture that S4 creates, and the fixture has no build steps

**Scope:** §5 S2 (L94-95), §2 S4 (L33-34), goal 7.

S2's Edge.Cuts acceptance says "keeps `kicad-cli drc` clean (fixture:
rc_led_zone)", but `samples/rc_led_zone/` is created in S4. As ordered, S2
merges before the board it is verified on exists. The fixture section is one
clause long ("refilled rc_led + one keep-out") and gives no commands, no file
list, and no answer to the chicken-and-egg: the keep-out is drawn with the
S3 tooling, so the fixture cannot be committed before S3 either. **Pin:** the
exact steps — which files are copied (`rc_led.kicad_pcb`, `.kicad_pro`,
`.kicad_sch`? `board_rules.rules_for` reads `*.kicad_pro` and the DRC
authority is the project, so a board-only copy silently changes the rules),
the keep-out's corner coordinates and flags, and the two kicad-cli commands
plus their expected output (`0 violations`, refill fills count).

### [Major] Idempotence is stated without a reference state, and the measured baseline is not in the document

**Scope:** §5 S4 (L118), goal 6, acceptance L164.

"Second refill produces a byte-identical board" — identical to what? §1 says
the first refill reorders thousands of lines, so it cannot mean "identical to
the pre-refill board". It must mean "save #2 == save #1", and that has to be
said, because the obvious oracle (sha before vs after) fails by design.
Measured while reviewing: on a zone-less board
(`samples/rc_led` copied to /tmp), `kicad-cli pcb drc --refill-zones
--save-board` leaves the file byte-identical (sha1 unchanged, twice), so the
claim is untested until the fixture has a zone. Also unmeasured/unstated:
whether "zero diff" is the file bytes or the fills, and what `fills_before` /
`fills_after` count (zones? `filled_polygon` nodes? polygon points?).
**Pin:** the reference state, the compared artifact (sha1 of the file), the
counter definition, and the `drc` field shape (`{violations, errors,
warnings}` like `run_check`, or the raw report) plus `kicad_cli_version`
source (`report["kicad_version"]`, which `view_api_v1.run_check` already
reads for the ERC unit hack).

### [Major] "Ghost diffs truthful" is true for zones already and undefined for the rest

**Scope:** goal 2 (L44-46), §5 S1 (L84-85).

"today the approval card shows '0 removed'" holds for `gr_*` and `gr_text`,
whose `_geom` raises `ValueError` so `_ghost` drops the entry — but not for
zones: `_geom` returns `{net, netname}` for a zone (`pcb_model.py:984-991`),
so a zone delete already produces a `removed` entry. A reader told to "add a
zone-outline case" may rewrite working code. Separately, the ghost card
(`web/src/app/chat.ts:301-303`) only counts entries; nothing renders the
geometry, so "truthful" needs a definition. And `classify_request`
(`netloom.py:2004-2031`) has no case for the new ops: every agent
`add-zone`/`add-graphic` falls through to `return True, "unclassified edit
gates"`, so every zone the agent draws parks for approval, and an Edge.Cuts
`add-graphic` is classified "unclassified" rather than "Edge.Cuts". **Pin:**
the `_geom` shape per kind (`{kind, pts|c, r, text, at}`), what the card is
supposed to show, and the classification of each new op.

## Nits

- **[Nit] "Both stacks" is never defined.** Two consumers of
  `obstacles_from` exist (`pcb_edit.py:124-190` with a numeric
  `--clearance`, `view_commands._route_check` with project pair rules). A
  third, `PcbScene._clearanceScan` (`scene.ts:224-258`), is the live preview
  and does not share the obstacle code at all — either include it or say the
  preview will keep showing green through a keep-out until the server refuses.
- **[Nit] Parity has no file name and "row 69" is a moving address.** The
  matrix is `docs/design/netloom-v6-parity.md`; the board-setup row is line 69
  today. Also line 50 already reads "single select, footprint / pad / track /
  via / zone ✓" — S1 says zones are not selectable, so one of the two is
  wrong and the parity edit must reconcile it.
- **[Nit] "Pours" means two things in two adjacent sections.** Goal 5 blocks
  pours *inside a keep-out* (`copperpour` flag); §4 says pours do not
  *obstruct routing*. Both are true; one word makes them look contradictory.
- **[Nit] The zone hit policy is inherited, not chosen.** `scene.ts:137-141`
  tests the interior only (`pointInPoly`), ignores `tol`, returns the first
  zone in file order, and zones are tested after footprints, so a zone under
  a footprint is unclickable. Decide interior-vs-outline-distance and the
  overlap order; "keep-outs must not be invisible" is a rendering statement
  that the hit test does not follow.
- **[Nit] "Forced reload" and "model cache invalidated" are two different
  things and one is free.** The model cache reloads on text change
  (`view_commands._model`) and the document cache keys on `(mtime_ns, size)`
  (`view_api_v1.document`), so neither needs code; what does need code is the
  SSE/bump so the open client refetches. Say which one "forced reload" means.
- **[Nit] UI detail is under-specified where it decides data.** Does a
  polyline become one `gr_poly` or N `gr_line` nodes, and what closes an
  outline? Which existing drag machinery does zone-vertex editing reuse
  (`trackDrag` / `st.translate`)? Is the text tool in scope at all (it is
  polish on a shape nobody draws twice)?
- **[Nit] `add-zone` defaults are missing.** The "full KiCad zone template"
  is ~10 fields with defaults (clearance, min_thickness, hatch, connect_pads,
  thermal gap/bridge, fill mode, island removal, priority). The template is
  described as the whole correctness budget, so list it.
- **[Nit] Name the three readers that collapse the flags.**
  `load.py:315`, `document.py:124`, `types.ts:284` — and say whether
  `keepout: bool` survives alongside the five flags.

## 3. Acceptance boxes that are not measurable as written

| Box (L157-168) | Why it cannot be verified | What it needs |
|---|---|---|
| visible, selectable, agent-visible; ghost diffs truthful | "truthful" has no field list; "agent-visible" does not name the endpoint | per-kind `_geom` fields; the test that reads `/model-items` |
| Edge.Cuts outline drawn in-app keeps drc clean | a second outline inside the existing one also passes | "replaces the existing `gr_rect`"; measured baseline is 0 violations on rc_led today |
| zone edit carries `filled_polygon` (pour survives) | "survives" has no metric | fills count or `filled_polygon` sha before/after |
| keep-out blocks tracks/vias/pads/pours of every net in both stacks | "both stacks" undefined; "blocks pads" has no edit path (pads are not added by any op); "blocks pours" contradicts "pours do not" in the same line | split into per-kind assertions with the refusing surface named |
| refill barrier semantics, idempotent, DRC from JSON, counts + version | "barrier semantics" is a bundle; "2nd run zero diff" has no reference state | ordered checklist: .bak equals pre-refill bytes, ledger has no entry for this file, save2 == save1, response keys |
| `samples/rc_led_zone/` exists and hosts the oracles | existence is not a behaviour | file list + which test file runs which oracle |
| parity rows ticked, row 69 ✗ | no file named | `docs/design/netloom-v6-parity.md` + row text + the row-50 reconciliation |
| all suites green per slice; final full run green | no commands | the three commands (pytest path, vitest, playwright) |

## 4. Direct answers to the implementer's questions

- **What exactly is the S1 gap?** Not rendering, not hit-testing, not the
  payload. It is `editor.ts:120/144/299` (selection and drag refuse zone
  hits), `editor.ts:131` (kind inference defaults to "via"),
  `editor.ts:84-101` + `render.ts:501-512` (no zone/graphic/text resolver),
  `scene.ts:146-172` (item lists), plus drawing zone outlines — and, if it is
  wanted, a hit test for graphics and texts, which does not exist in
  `scene.hit` at all.
- **How does `add-graphic` map to the generic add op?** It does not, yet. The
  generic op takes node text with a caller-supplied uuid; nothing in the
  document mints the uuid, supplies `fill`/`stroke type`, or gives the
  per-kind child order. `gr_line` has no fill, `gr_rect` does, `gr_text` puts
  the angle inside `at`, `gr_arc` reloads as a polyline.
- **How does a keep-out differ from a zone in the node?** The document does
  not say. It must: no net/net_name, a `keepout` child with five
  `allowed|not_allowed` atoms, no `filled_polygon`, and a `fill` clause that
  KiCad still writes.
- **How is "absolute every net" implemented?** Not stated at any layer: not
  the obstacle dict, not the `obstacle_gap` branch, not the return value, not
  the error text, not the force rule. The one sentence in the document cannot
  be executed.
- **What does the refill barrier do to sibling files' undo?** Nothing, under a
  new session id — which is the bug. The projection must be ledger-entry
  deletion filtered by `target == basename`, leaving siblings intact, and the
  document must say so.
- **What are the fixture build steps?** Absent. There is no exact
  `kicad-cli` invocation in the document, no file list, no indicator of how
  the keep-out gets drawn before the tool that draws it exists.
- **Which acceptance boxes are unmeasurable?** All but the fixture-exists
  box, in their current wording; see §3.

Counts: 4 blockers, 11 majors, 8 nits.
