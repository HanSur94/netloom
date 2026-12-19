# Style review — `phase5-board-shapes.md` (Mode: REVIEW)

Target: `docs/designs/phase5-board-shapes.md` (168 lines, draft 2026-10-28).
Scope: tone, terminology, measurable claims, formatting against the other
design docs in `docs/designs/`. Design substance is covered separately in
`review_comprehension_report.md`; overlap is called out where a wording fix
and a design fix are the same fix.

Counts: 3 Blocker, 8 Major, 9 Nit.

---

## Blockers

### B1 [Blocker] "pours" carries three meanings, and the phase's central acceptance line cannot be parsed

**Evidence**
- L9: "zones and text render (fills only)"
- L15-17: "pours are NOT clearance obstacles … a zone only flags when its fill is stale"
- L70-71: "Pour-occlusion avoidance … (fills yield; staleness is a warning, not a clearance rule)"
- L99-100: "`keepout?: {tracks, vias, pads, copperpour, footprints}`"
- L163-164: "Keep-out outline blocks tracks/vias/pads/pours of every net in both stacks; pours do not."

**Why**: one word covers three objects — the copper a zone's filler writes (`filled_polygon`), the zone object itself, and the keep-out `copperpour` permission flag. Goal 5 (L54-55) excludes pours from clearance enforcement; the acceptance box (L163) blocks pours. Both statements can be true only if the word changes meaning mid-sentence, so the reader has to pick an interpretation and the reviewer cannot tick the box either way. The second clause of L163 ("pours do not") has no verb and no subject marker: it is a fragment, not a criterion.

**Fix**: add `## 3. Terminology` after §2 and renumber the following sections 3-8 → 4-9. Define one line each: `zone` (outline + parameters + fill), `fill` / `pour` (the copper the filler writes, stored as `filled_polygon`), `keep-out` (a zone with `keepout` flags, no fill), `copperpour` (the keep-out permission flag for fills). Then:
- L9 → "render their fills only; zone outlines do not render".
- L54-55 → "Keep-out outlines block tracks, vias, pads and fills of every net, net 0 included. The `copperpour` flag is the only switch for fills."
- L163 → one sentence per subject: what the outline blocks, and what fills do not do.

### B2 [Blocker] "both stacks" names nothing; a third consumer exists and is left out

**Evidence**
- L32: "both clearance stacks treat keep-out outlines as hard obstacles"
- L54: "Keep-out clearance in both stacks"
- L106: "both stacks block every net (no pair clearance for keep-outs — absolute)"

**Why**: three consumers read obstacles today — `scripts/netloom/pcb_edit.py:124` (numeric `--clearance`), `scripts/netloom/view_commands.py:120` (`_route_check` with project pair rules), and `web/src/pcb/scene.ts:224` (`_clearanceScan`, the pointer-move preview, which never calls the server). "Both" silently selects two and never says which; if the preview is the excluded one, it keeps drawing legal geometry through a keep-out the server refuses. That is the preview/enforcement split phase 4 §4.1 spends a whole goal closing, so leaving it unnamed reads as an oversight rather than a decision.

**Fix**: name the consumers at first use, including the preview: "both server paths (`pcb_edit.py --clearance`, `view_commands._route_check`) plus the client preview (`scene.ts _clearanceScan`)". Then one acceptance line per path.

### B3 [Blocker] 0 of 8 acceptance boxes state a metric, a command or an oracle

**Evidence**: L157-168. Every box asserts an outcome; none says how to observe it.

| Box | Line | Missing | Write instead |
|---|---|---|---|
| visible / selectable / agent-visible / "truthful" | 157-158 | field list, endpoint, hit-test case | "`_geom` emits `zone{net,layers}`, `gr{kind,layer}`, `text{text,layer}`; `/model-items` returns those counts on `samples/rc_led_zone`; `hitAt` returns `zone` inside an outline and `null` 1 px outside" |
| Edge.Cuts drawn in-app, DRC clean | 159 | baseline, whether it replaces the existing outline | "`kicad-cli pcb drc --format json` on rc_led_zone → 0 violations after the drawn outline replaces the existing `gr_rect`; baseline today is 0" |
| undo byte-exact; zone edit carries `filled_polygon` | 160-161 | "pour survives" has no metric | "sha256(file) equal before edit and after undo; `filled_polygon` child count + sha equal across `edit-zone`" |
| keep-out blocks … both stacks; pours do not | 162-164 | per-kind assertions, named paths, parseable second clause | one line per kind per path, e.g. "`pcb_edit.py --clearance` add-track at the outline → exit 2, `items_not_allowed`"; same shape for add-via and `_route_check` → 400 |
| refill: barrier semantics, idempotent, DRC from JSON, counts + version | 164-165 | ordered checks; "2nd run zero diff" has no reference state | "`.bak` byte-equal to the pre-refill file; ledger has no entry with `target == basename`; `save2 == save1` byte-equal; response keys `fills_before`, `fills_after`, `kicad_cli_version`, `drc`" |
| `samples/rc_led_zone/` exists and hosts oracles | 166 | existence is not behaviour | file list (`rc_led_zone.kicad_pcb`, `.kicad_pro`) + which test module runs which oracle |
| parity ticked, row 69 ✗ | 167 | file name, row text | `docs/design/netloom-v6-parity.md` + the quoted row text per row |
| all suites green | 168 | commands | `python3 -m pytest tests`, `npm test` (vitest), `npm run typecheck`, `npm run build`, `npm run e2e` — exit 0 each, kicad-cli version recorded |

**Why**: Stage-6 §3 (`review_comprehension_report.md` L448-459) lists these same eight defects; the revision left the boxes byte-identical. A box nobody can tick is not an acceptance criterion, and "green" / "truthful" / "survives" are not observations.

**Fix**: replace the list with the table's right-hand column, one checkbox per measurable assertion.

---

## Majors

### M1 [Major] "barrier" is used as an adjective six times and defined zero times
**Evidence**: L33 "dedicated barrier endpoint"; L57 "barrier semantics (own endpoint under `_LOCK`, session .bak, ledger closed for the file, forced reload, no undo)"; L149 "destructive and non-undoable by design (barrier + .bak)"; L164 "Refill: barrier semantics".
**Why**: the term is the whole safety contract for a destructive operation, and it arrives as a modifier without a noun definition. L57 also packs five separate behaviours into one parenthetical, so neither the implementer nor the reviewer knows the order or the boundaries.
**Fix**: define in Terminology — "Barrier operation: an edit that cannot be undone and closes the undo journal for its file; the client is reloaded from disk." Then make L57 a numbered list of five items, and reuse that order in the acceptance box.

### M2 [Major] "hard obstacle" and "absolute" replace the actual clearance rule
**Evidence**: L54 "outline = hard obstacle for all nets (incl. net 0/\"\")"; L105-107 "both stacks block every net (no pair clearance for keep-outs — absolute)".
**Why**: "hard obstacle" can mean gap 0, gap = the routing net's clearance, or gap = the keep-out's own clearance. "Absolute" repeats the ambiguity instead of resolving it. These two parentheticals are the only implementation rule in the document for the phase's new invariant.
**Fix**: state the number and the refusal surface: "obstacle gap = 0 for every (net, keep-out) pair, net 0 included; `_route_check` refuses with 400 `keepout:<type>`, `pcb_edit` with exit 2 and the same text."

### M3 [Major] Adjectives stand where field lists and thresholds belong
**Evidence and replacement**

| Line | Text | Replace with |
|---|---|---|
| 85, 158 | "ghost diffs and the approval card are truthful" | the `_geom` field set per kind, and the `add`/`remove` counts the card must show |
| 93 | "the template is the whole correctness budget" | "the template is the only new correctness surface: a reload round-trip and a `kicad-cli` load are its two tests" |
| 107 | "is lifted to keep the scan cheap when many outlines exist" | the threshold: "lifted when a board has >N outlines; N measured as …" — or delete the clause |
| 136-137 | "measured wrong … and unaffordable" | "DRC is clean with copper crossing a refilled pour; 17 ms per 6,922-point scan is ~857 ms per pointer move" (the numbers are already there; drop the verdict words) |

**Why**: each adjective hides the acceptance test. "Truthful" has no field list, "cheap" has no bound, "whole correctness budget" has no test, "unaffordable" has no budget it exceeds.

### M4 [Major] The exit-code fact is replaced by an opinion about the exit code
**Evidence**: L58 "DRC parsed from JSON (exit code untrustworthy)". The source has the measurement: `goldfish-phase5/consolidated.md` — "exit code lies: 34 violations, exit 0".
**Why**: "untrustworthy" is a judgment a fresh reader must take on faith; "exit 0 with 34 violations" is checkable and is the reason the JSON parse is mandatory rather than tidy.
**Fix**: "kicad-cli exits 0 on a board with 34 DRC violations; results are read from `--format json`, never from the exit code."

### M5 [Major] "Measured context (swarm)" has no anchor a reader can re-run
**Evidence**: L15-20 — five claims (DRC clean across a pour, `items_not_allowed`, 2,421/2,473 lines, 16.6k-line board, no zoned fixture) with no board path, command line, test name or `file:line`. Phase 4 cites `file:line` roughly fifteen times (`editor.ts:588`, `view_commands._route_check`, …); this document cites none.
**Why**: a fresh reader cannot reproduce or challenge the numbers that justify the whole phase premise. Unanchored measurements read as assertions.
**Fix**: give each claim `<board> <command> → <result>` or a pointer into `goldfish-phase5/consolidated.md`; keep the numbers as they are.

### M6 [Major] The file count contradicts the file list
**Evidence**: L153 "Real delta ≈ 1,500-1,900 lines over ~12 files"; L123-131 lists 18 paths (12 code, 1 fixture dir, 5 test files: `scene.ts`, `render.ts`, `editor.ts`, `types.ts`, `pcbWorkspace.ts`, `pcb_model.py`, `view_commands.py`, `view_api_v1.py`, `netloom.py`, `pcb_edit.py`, `load.py`, `connectivity.py`, `samples/rc_led_zone/`, `test_view_commands.py`, `test_routing_commands.py`, `test_drc_oracle.py`, `scene.test.ts`, `pcb.e2e.ts`).
**Why**: two different sizes for the same scope in one document. The line range has no stated basis either (measured from what?).
**Fix**: state one count and its basis, or drop the estimate; if it stays, write "18 files; ~1,500-1,900 lines estimated from the six-lens reviews, not measured".

### M7 [Major] "graphics row ticked" points at a row that also contains a non-goal
**Evidence**: L63 "graphics row ticked"; parity `docs/design/netloom-v6-parity.md` L68 = "Edge.Cuts outline drawing, graphics, text, dimensions | ✗ | M"; §4 L68 cuts dimensions.
**Why**: ticking that row as written claims dimensions, which the same document excludes. "Row 69" is also a positional address with no file name; rows shift whenever one is inserted.
**Fix**: name the file, quote the row text, and split the row: graphics/text/Edge.Cuts ✓, dimensions ✗ with the "no parser, no renderer" note.

### M8 [Major] "No new op kinds" and three new command names contradict each other on the page
**Evidence**: L36 "No new op kinds: graphics/zones ride the existing `add-items` / `replace` / `delete` ops"; L88-90 "Commands via the generic ops: `add-graphic {…}`, `add-text {…}`"; L99 "`add-zone {…}`".
**Why**: `add-graphic`, `add-text` and `add-zone` read as new commands or new op kinds depending on the reader. The document never says which layer each name lives in, so the "no new op kinds" claim looks false at first pass — and Stage-6 read it that way.
**Fix**: one sentence after L36: "`add-graphic`, `add-text` and `add-zone` are `view_commands` entries that emit `add-items` with one node; no new op kind, no new payload shape."

---

## Nits

### N1 [Nit] "### Files (all touched)" restates its own heading
**Evidence**: L123.
**Fix**: "### Files".

### N2 [Nit] Command signatures use three incompatible brace/pipe shapes
**Evidence**: L88 "`add-graphic {kind, points|rect, layer, width}`", L89 "`add-text {text, at, size, layer}`", L99 nested "`add-zone {points, net, layers[], keepout?: {tracks, vias, pads, copperpour, footprints}}`".
**Why**: `points|rect` is not valid in either JSON or a type expression; the nested optional object is unreadable in one line; phase 4 writes signatures in prose and puts parameters in the implementation plan.
**Fix**: one small table per command (field, type, required, default), or one field per line.

### N3 [Nit] Capitalised emphasis instead of the repo's bold-term convention
**Evidence**: L15 "NOT", L42 "zone OUTLINES render", L80 "draw zone OUTLINES".
**Why**: `docs/designs/` uses bold for term salience (`**Single-level shove**`) and never caps for emphasis. Caps also substitutes for the definition B1 asks for.
**Fix**: bold the term once, where the Terminology section defines it; plain text everywhere else.

### N4 [Nit] "six-lens swarm" is a metaphor with no referent
**Evidence**: L4 "the six-lens swarm in `goldfish-phase5/`"; L15 "Measured context (swarm)".
**Fix**: "six reviews in `goldfish-phase5/` (2026-10-28)".

### N5 [Nit] "2,421/2,473 lines reordered" does not say what the two numbers count
**Evidence**: L20.
**Why**: a slashed fraction with no unit reads as a ratio of two different things — lines changed over lines compared, or lines moved over total lines.
**Fix**: name each quantity ("2,421 of the 2,473 changed lines are reorderings", or whatever the measurement actually is), or drop the fraction and keep the 16.6k-board figure.

### N6 [Nit] Byte-exactness and "(documented)" are asserted without a pointer
**Evidence**: L36-37 "already round-trip byte-exactly through the ledger"; L55 "pours excluded (documented)"; L93 "Oracle: reload + kicad-cli load".
**Fix**: name the test that proves the round-trip, replace "(documented)" with a section reference, and give the oracle a file path.

### N7 [Nit] "merged green" is looser than the convention it replaces
**Evidence**: L24 "Four slices, each merged green, in this order".
**Why**: phase 4 §2 uses "merge-ready per the parity-doc phase contract" and names the gates. "Green" does not say which suites.
**Fix**: "Four merges, each ending merge-ready per the parity-doc phase contract".

### N8 [Nit] "KiCad deletes minimal nodes" leaves "minimal" undefined
**Evidence**: L68 and L139.
**Fix**: "KiCad drops a `gr_rect` with no stroke or fill children on load" — name the node shape that was tested.

### N9 [Nit] "slices" and "merges" name the same four units
**Evidence**: L24 "Four slices", L153 "four merges", L168 "per slice"; §5 headings say "S1 —".
**Fix**: pick one noun for the unit and use it in §2, §5, §7 and the checklist.
