# Phase 5 — Board shapes: comprehension review

* **Persona:** Goldfish / egm-comprehension (naive reader, zero institutional knowledge)
* **Mode:** BRAINSTORM (concept ergonomics + ambiguity audit)
* **Targets read:** `docs/designs/phase5-board-shapes-brief.md` (76 lines, whole file);
  `docs/design/netloom-v6-parity.md` rows 65-69 and the phase contract (lines 78-82);
  `docs/designs/phase4-board-rules-routing.md` (command / ledger / dry-run contract);
  plus the code and kicad-cli 10.0.7 behaviour the brief depends on.
* **Verdict in one line:** the zone half of this phase rests on a wrong model of what a
  KiCad zone *is*. Pours yield to copper, keep-outs are absolute, and refill is an
  external rewrite of the file. As written, requirement 2 will refuse routes that pcbnew
  accepts and its own oracle will not notice.

---

## 1. Explain-back (what I think phase 5 must build)

Read cold, the brief says: the board editor can route and inspect, but it cannot *shape*
the board. Phase 5 finishes that.

1. **Zones become editable objects.** New commands `add-zone`, `edit-zone`, `delete-zone`
   through the phase-4 command layer (`view_commands.py` + dry-run pre-validation +
   ledger + agent attribution). `add-zone` takes outline points, a net, a layer and a
   keep-out flag; `edit-zone` takes the same; `delete-zone` removes it.
2. **A refill action** (toolbar button + command) that shells
   `kicad-cli pcb drc --refill-zones --save-board`, i.e. kicad-cli is the filler; the app
   never computes copper fill itself.
3. **Outline and graphics drawing.** `add-graphic` for `gr_line|gr_rect|gr_arc|gr_circle`
   on any layer (Edge.Cuts being the one that matters), plus `add-pcb-text` and
   `add-dimension`. Undoable, validated, attributed.
4. **The two clearance stacks learn about zones**, so the router (walkaround/shove) and
   the server's `_route_check` do not route across copper pours.
5. **Board setup, read-only:** show the stackup and layer list. No editing.
6. **Verification** per the phase contract: pytest for commands/oracles, vitest for
   polygon hit tests, Playwright for draw-zone / draw-outline / refill, parity rows
   65-69 updated.
7. **Merge order:** (a) graphics/outline, (b) zones + refill, (c) zone-aware clearance.

What the brief does *not* say, and what an implementer therefore has to invent, is
everything in sections 2 and 3 below.

---

## 2. Findings

### B1 — Blocking: a copper pour is not a clearance obstacle, and the brief's premise is a stale-fill bug

**Severity:** Blocker
**Dimension:** UX & developer ergonomics — the feature refuses work pcbnew accepts.

**Evidence (measured, kicad-cli 10.0.7, on a copy of `samples/rc_led`):**

* Added a GND pour over the board (101,101)-(129,117) plus a short `LED_A` track straight
  across it, then ran `kicad-cli pcb drc --refill-zones --save-board`. Result: **no
  clearance violation against the zone at all**. The only violations were an unrelated
  pre-existing GND track crossing (`tracks_crossing`) and `track_dangling`. The refilled
  `filled_polygon` has **no copper at the crossing point** — the filler carved a channel
  around the track.
* Same experiment with a via of another net inside the pour: `via_dangling` only, and the
  fill has no copper at the via. DRC-clean.
* The same board with a **stale** fill (a `filled_polygon` that does not match the copper)
  and no refill: 12 `clearance` errors, each naming `Zone [GND] ... Priorität 0`. That is
  what the merge-2 review saw. Refilling removes all of them.

So `brief:31-33` ("the router can cross a pour and the server accepts it; kicad-cli DRC
then flags it") and `brief:15-17` ("without this, drawing zones is decorative") describe a
**fill-staleness** defect, not a routing defect — and phase 5 ships the very refill that
makes it go away. Building the requirement as written produces the opposite failure: the
editor blocks a route across a GND pour that pcbnew would refill in one click, and the
named oracle ("refill DRC-clean") passes whether the router crosses the pour or not, so
nothing catches the regression.

The real cost of crossing a pour is electrical (an isolated island, a broken return path,
a thermal spoke short-cut) and shows up as `isolated_copper` warnings, not clearance
errors.

**Rationale / requirement:** split the two zone kinds in the design before any code:

* **Pour (non-keepout):** never a hard obstacle. If the product wants feedback, make it a
  non-blocking preview hint ("this route cuts the <net> pour") with a *fill* oracle, and
  state that the fix is refill-on-edit, not refusal.
* **Keep-out:** absolute, unconditional refusal (see B2).
* If the author disagrees, the brief must name the scenario in which DRC flags a route
  across a *refilled* pour. I could not construct one.

---

### B2 — Blocking: "keep-out flag" cannot carry KiCad keep-out semantics, and editing one would lose data

**Severity:** Blocker
**Dimension:** UX & developer ergonomics — wrong API shape, silent data loss on import.

**Evidence:**

* KiCad's keep-out node is five independent constraints:
  `(keepout (tracks not_allowed) (vias not_allowed) (pads not_allowed)
  (copperpour not_allowed) (footprints not_allowed))` — each `allowed` or `not_allowed`.
* Our reader collapses it to a boolean: `netloomcore/board/load.py:315`
  (`"keepout": ks.child(node, "keepout") is not None`) and the client type agrees
  (`web/src/api/types.ts:284  keepout: boolean`).
* A keep-out carries **no net and no fill**. Measured: a `(keepout ...)` rectangle over
  existing copper produced 15 `items_not_allowed` **errors** naming tracks and pads — no
  clearance value, no `clearance` violation type, no net.
* `brief:44-46` makes `net` a required argument of `add-zone`, which a keep-out does not
  have; and `edit-zone (outline points, net, keep-out)` on a board that came from pcbnew
  would rewrite a tracks-only keep-out as a single all-or-nothing boolean.

**Rationale / requirement:** the payload and the command must carry the five flags
(`keepout: {tracks,vias,pads,copperpour,footprints} | null`), `net` must be rejected or
ignored when a keep-out is set, and a keep-out hit must be an unconditional refusal with
an `items_not_allowed`-style message — never routed through `board_rules.clearance_for`.
`edit-zone` must preserve children it does not understand (priority, name, keep-out
sub-flags) or say clearly that it replaces the whole zone node.

---

### B3 — Blocking: refill is an external file rewrite, and the brief calls it an undoable command

**Severity:** Blocker
**Dimension:** UX & developer ergonomics — the contract contradicts itself.

**Evidence:**

* Goal 1 (`brief:47-48`) says "all undoable"; goal 2 (`brief:49-50`) makes refill a
  "toolbar + command".
* `--save-board` rewrites the whole board from kicad-cli. Measured on rc_led: 17,673 →
  29,528 bytes after the first refill, 30,080 after the second; formatting is reflowed
  (`(xy 101.0000 101.0000)` becomes `(xy 101 101)`), so the text the ledger's inverse ops
  were built against no longer exists.
* There is no refill op in `pcb_model`'s vocabulary and no inverse: `apply()` and the dry
  run (`view_commands.py:183-240`) assume commands are ops on the in-memory tree.
* The cached model detects the external change (`view_commands.py:173`, `_saved_text`
  mismatch) and reloads — so *any* client document or undo cursor held across a refill is
  stale, and "undo restores the file byte-exact" (phase-4 acceptance) silently stops
  holding for anything undone after a refill.

**Rationale / requirement:** say what refill is. Cheapest honest contract: a
**non-ledger action** (like an export) that rewrites the board with kicad-cli, is itself
not undoable, invalidates the model, and requires the client to refetch the document.
Then amend the phase-5 acceptance to "undo is byte-exact for commands; a refill is not
undone and ends the byte-exact chain", and say whether the refill entry appears in the
ledger as a marker.

---

### B4 — Blocking: there is no fixture in the repo that a zone or an outline test can run on

**Severity:** Blocker
**Dimension:** UX & developer ergonomics — verification cannot start.

**Evidence:**

* Zero zones in every board fixture: `grep -c '(zone'` = 0 for
  `samples/rc_led/rc_led.kicad_pcb` and `samples/broken/drc_fail.kicad_pcb`.
* The whole Playwright suite runs on a throwaway copy of `samples/rc_led`
  (`web/e2e/serve.py:16-18`; `web/e2e/helpers.ts:62` defaults to `rc_led.kicad_pcb`).
* The only zoned board in the repo is an inline KiCad-5 string in a parser test
  (`tests/test_netloomcore_board.py:108-121`), not a file a command test can load and DRC.
* rc_led's outline is a single closed `gr_rect` (`samples/rc_led/rc_led.kicad_pcb:804-812`).
  Measured: appending a `gr_line` on Edge.Cuts inside it yields
  `invalid_outline` (error), so "draw an outline" cannot be DRC-clean on the only fixture.
  (A second *closed* rect on Edge.Cuts is clean — that is the cut-out case.)

**Rationale / requirement:** name the fixture work as part of the plan: (a) a zoned board
with one GND pour and one tracks-only keep-out, with its `.kicad_pro`; (b) an Edge.Cuts
board made of `gr_line` segments (no `gr_rect`), so outline editing has a legal target.
Without this the implementer draws a zone on rc_led and the first oracle fails for a
reason unrelated to their code.

---

### M1 — Major: "DRC-clean" is not an acceptance criterion for refill

**Severity:** Major
**Dimension:** UX & developer ergonomics — the success signal is unmeasurable.

**Evidence:** measured, a poured board with the zone left on no net reports
`isolated_copper` (a **warning**), and `kicad-cli pcb drc` still exits 0. The repo wrapper
never passes `--exit-code-violations` (`scripts/netloom/kicad_drc.py:76-80`), so "clean" has
to be read out of the report, and the brief never says whether warnings count. A refill on
a board with an unrelated error would also look like a refill failure if exit code is the
gate.

**Rationale / requirement:** define refill success as geometry ("every zone outline now
has at least one `filled_polygon` on each of its layers, and the fill area changed"), and
report the DRC summary as a byproduct with error/warning counts. State whether a DRC error
fails the refill command or is just shown.

---

### M2 — Major: the zone field set is undefined, and one wrong child is a hard board-load failure

**Severity:** Major
**Dimension:** UX & developer ergonomics — the implementer must guess a versioned file format.

**Evidence:** measured — a zone written with `(fill yes (mode solid) ...)` makes kicad-cli
refuse the whole board: `Fehler beim Laden der Platine: Erwarte segment, hatch or polygon,
habe "'solid'"`, exit 3. Nothing in our writer validates that; the app would happily save a
board pcbnew cannot open.

Unstated by the brief: `min_thickness`, `connect_pads (clearance ...)`, `thermal_gap`,
`thermal_bridge_width`, `island_removal_mode`, `hatch`, `priority`, `name`, `locked`;
outline validity (minimum 3 points, self-intersection, arcs inside the polygon);
`layer` singular vs KiCad's `(layers "F.Cu" "B.Cu")` — a multi-layer keep-out is the normal
case, and the reader already returns a list (`netloomcore/board/load.py:298`; TS `Zone.layers`
is `string[]`); and whether `edit-zone` is a patch (omitted field = keep) or a replace
(omitted field = default).

**Rationale / requirement:** a schema table per command: field, type, units, range,
default, required-ness, keep-out interaction. Plus one rule: **a zone/graphic write is
re-parsed by kicad-cli (or at least `kicad_file_summary.py`) before commit**, so a bad node
is a 400, not a corrupt file.

---

### M3 — Major: which clearance a zone contributes is undefined (it is not just its net class)

**Severity:** Major
**Dimension:** UX & developer ergonomics — preview/enforcement disagreement returns.

**Evidence:** measured on the rc_led pour with `connect_pads (clearance Z)` and the default
net class at 0.2 mm: Z=0.1 → void 0.201 mm (net class wins); Z=0.3 → 0.300; Z=0.5 → 0.501.
So the filler uses `max(zone clearance override, net class)`. `brief:53` says only "the
pair-clearance rule applies", which reads as net class against net class — an
implementation that ignores the zone's own override under-reports for every zone that sets
one, which is exactly the preview≠DRC class of bug phase 4 closed.

**Rationale / requirement:** define the zone side of the pair explicitly (zone
`connect_pads clearance` when present, else the zone net's class clearance, then the usual
pair max), and add the preview==enforcement oracle for one zone with an override.

---

### M4 — Major: two zone readers will exist, and the server's has no zone geometry at all

**Severity:** Major
**Dimension:** UX & developer ergonomics — duplicate model, guaranteed drift.

**Evidence:** `pcb_model.PcbModel.zones()` (`scripts/netloom/pcb_model.py:1114-1120`) returns
net/netname/layer/layers only; `_geom` for a zone (987-996) returns net/netname only — no
outline, no fill, no keepout. The full reader lives elsewhere:
`netloomcore/board/load.py:_zone` (303-317) returns outline, fills, keepout, name.
`_route_check` builds its obstacles from `m.items()` (`view_commands.py:120-121`), and
`items()` (`pcb_model.py:665-681`) returns only nets/segments/vias/pads, so the server
cannot see a zone today even in principle.

Also unstated: after `edit-zone` changes the outline, the old `filled_polygon` is stale
copper. Does the command drop the fill (forcing a refill) or keep it (rendering and
clearance-checking last week's copper)?

**Rationale / requirement:** name `netloomcore.board.load` as the single zone reader, say how
`pcb_model`'s obstacle path gets zone fills, and state the fill-invalidation rule
("outline/net/keepout edits drop `filled_polygon`; the zone renders as outline-only until
refilled").

---

### M5 — Major: shove cannot shove a zone, but scope item 2 says shove must stop crossing pours

**Severity:** Major
**Dimension:** UX & developer ergonomics — an undefined interaction branch.

**Evidence:** `brief:15-17` — "so walkaround/shove stop routing across pours". The shove
contract is exactly one track, no cascade (phase 4 §8.3), and the client planner returns
`{ gap, track?, via? }` (`web/src/pcb/scene.ts:212-221`) — there is no zone slot, and no
definition of what a shove does when the only blocker is a pour.

**Rationale / requirement:** state that zones are never shove targets, and pick one:
a pour is ignored (with the B1 warning), a keep-out blocks with no shove offer. If a zone
hit can reach `clearanceHit`, say what the caller does with it.

---

### M6 — Major: the parity tick the brief claims is broader than the row

**Severity:** Major
**Dimension:** UX & developer ergonomics — the doc's own tracking becomes wrong.

**Evidence:** `brief:61-62` ticks "board setup read-only"; parity row 69 is
`| | board setup: stackup, layers, net classes editor | ✗ | M |` — the row includes the
net-class editor, which the brief explicitly cuts (`brief:22-24`). The document's own
convention marks partial work `◐` with a note (rows 56-62).

**Rationale / requirement:** tick `◐` with "read-only layers/stackup; net-class editing
still pcbnew-only", or split the row. Do not tick a row whose text the phase does not
deliver.

---

### M7 — Major: a zone drawn today is invisible and unselectable

**Severity:** Major
**Dimension:** UX & developer ergonomics — the new object has no affordance.

**Evidence:** `web/src/pcb/render.ts:92-98` draws zones from `z.fills` only — no outline.
`web/src/pcb/editor.ts:120,144,299` deliberately drop zone hits from selection
(`hit.kind !== "zone"`, `if (hit.kind === "zone") return;`). So `add-zone` yields nothing
on screen until someone refills, and the inspector goal (`brief:55-56`) requires reversing
three existing behaviours the brief does not mention.

**Rationale / requirement:** say whether the zone tool draws the outline live while
drawing and what it leaves behind before the first refill, and whether `add-zone`
auto-refills (a kicad-cli round-trip per draw) or the user must press refill. Call out the
three selection sites as part of the work.

---

### N1 — Nit: three command names where the schematic has one

**Severity:** Nit
**Dimension:** UX & developer ergonomics — vocabulary drift for API/agent callers.

**Evidence:** the schematic path already models graphics as a single `add-drawing` with a
`kind` (`view_commands.py:631`; kinds `text`, `text_box`, `polyline`, `rectangle`,
`circle`, `arc`, `image`, `bus_entry` in `tests/test_view_commands.py:157-164`). Phase 5
introduces `add-graphic` (KiCad head names), `add-pcb-text` (not a KiCad name) and
`add-dimension` — three ops, two naming conventions, one concept. The client command type
is `{ op: string } & Record<string, unknown>` (`web/src/api/client.ts:75`), so a typo is a
400 at runtime, not a type error.

**Rationale / requirement:** one `add-drawing { kind: gr_line|gr_rect|gr_arc|gr_circle|text|dimension }`
on the PCB path too, or a stated reason why the board needs its own vocabulary.

---

### N2 — Nit: no terminology section, while the brief uses five local terms

**Severity:** Nit
**Dimension:** UX & developer ergonomics — a fresh reader has to reverse-engineer code.

**Evidence:** "keep-out flag", "the two clearance stacks", "pair-clearance rule",
"refill oracle", "the lazy cut" appear with no definition or link. Phase 4 had a
`## 3. Terminology` section for exactly this, and `_route_check` /
`scene.clearance` are the only places the terms are made concrete.

**Rationale / requirement:** add the six-line glossary, or link the phase-4 section.

---

### N3 — Nit: the refill invocation in the brief is not the one that works, and is not the wrapper that exists

**Severity:** Nit
**Dimension:** UX & developer ergonomics — copy-paste trap.

**Evidence:** `kicad-cli pcb drc --help` (10.0.7) — `--save-board` "must be used with
`--refill-zones`", and a machine-readable result needs `--format json -o <file>`; the
brief's line (`brief:14`, `brief:50`) shows neither. The repo's `kicad_drc.py` never passes
`--save-board` (`scripts/netloom/kicad_drc.py:76-80`), so "`kicad_fab.py` already shells
kicad-cli" is not a reusable path — the refill needs its own call (or the wrapper gains the
flag).

**Rationale / requirement:** state the exact argv and that the existing DRC wrapper does
not save the board.

---

### N4 — Nit: dimensions have no type, no units, and no preview path

**Severity:** Nit
**Dimension:** UX & developer ergonomics — a dimension is a small feature with a large
undefined surface.

**Evidence:** `brief:47` names `add-dimension` with no fields. `ITEM_HEADS` includes
`dimension` (`pcb_model.py:44-45`) but `_geom` has no branch for it (987-996), and
`_ghost` swallows the resulting `ValueError` (`pcb_model.py:824-833`) — so add/delete/move
of a dimension would produce no ghost preview and no diff entry. Type
(aligned/orthogonal/center), text size, precision, units and the embedded `gr_text` child
are all unstated. Also, "create and edit" for graphics has no endpoint-edit command:
`move-items` translates and `rotate-items` rotates; changing a line's end has no op.

**Rationale / requirement:** fix the dimension kinds to the ones you will actually
demonstrate (probably aligned only), give it a geometry summary for the ghost, and say
whether graphic endpoint editing is in scope.

---

### N5 — Nit: zone `priority` is cut, but the writer still has to choose a value

**Severity:** Nit
**Dimension:** UX & developer ergonomics — an inherited board can be silently flattened.

**Evidence:** `brief:65` puts "zone priority resolution" out of scope; DRC output names
zones `Zone [GND] auf F.Cu, Priorität 0`, so priority is part of the board's data. Nothing
says whether `add-zone` writes `(priority 0)` and whether `edit-zone` preserves an
existing non-zero priority.

**Rationale / requirement:** "priority is written as 0 for new zones and preserved for
existing ones; no UI" — one sentence, no feature.

---

## 3. What an implementer would have to guess (ranked by damage)

1. Whether a pour blocks the router at all (B1) — and if so, at what clearance.
2. Whether a keep-out is represented as a boolean or five flags, and what `edit-zone`
   does to flags it does not model (B2).
3. Whether refill is undoable, whether it reloads the model, whether the client refetches (B3).
4. Which fixture to draw on, and what "DRC-clean" means for a refill (B4, M1).
5. The exact node children and defaults for `add-zone` (M2) — a wrong guess is a board
   pcbnew cannot open.
6. Which clearance a zone contributes (M3).
7. Whether a fill is dropped on outline edit, and which reader feeds the server (M4).
8. What `shove` does when a zone is the blocker (M5).
9. Whether `edit-zone` is PATCH or PUT (M2).
10. Whether `add-zone` refills, and whether the zone tool draws its own outline (M7).
11. Dimension type/units/format (N4).
12. Which parity cells may be ticked (M6).

---

## 4. Open questions for the Elephant

1. Is "zone-aware clearance" meant to be *refusal* or *warning*? (Evidence says pours cannot
   be refusals without refusing legal boards; keep-outs can.)
2. Does `force: true` override a keep-out? Phase 4 made force the documented override for
   user gestures, but a keep-out is the user's own hard constraint — and DRC will still
   error.
3. Does `add-zone` refill automatically (whole board) or leave the fill stale until the
   refill button?
4. Multi-layer zones: supported in v1, or is editing an F.Cu+B.Cu keep-out (the normal
   case) a refusal?
5. Is `edit-zone` a merge or a replace?
6. Does the refill command return the new document, and does the client reload?
7. Are dimensions aligned-only in v1?
8. Are graphics allowed on copper layers (where a `gr_line` becomes DRC copper error bait)?

---

## 5. Method / what was actually run

Read-only inspection of the brief, parity doc, phase-4 design and the code paths named
above, plus a series of throwaway experiments on copies of `samples/rc_led` in `/tmp` with
`kicad-cli 10.0.7` (`pcb drc --format json [--refill-zones --save-board]`): pour + crossing
track, pour + via, stale fill vs refilled fill, zone clearance 0.1/0.3/0.5 void
measurement, keep-out over existing copper, `gr_line` on Edge.Cuts, second closed Edge.Cuts
rect, `gr_text` on F.SilkS, and one invalid zone child (`(fill yes (mode solid))`). No repo
file outside this report was created or modified.
