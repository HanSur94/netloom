# Comprehension Goldfish — merge 2 (walkaround + shove), Mode BRAINSTORM

Read cold: the brief (`merge2-walkaround-shove-brief.md`), parity doc row 61
and phase contract, phase-4 doc section 8 steps 9-13, and the code it points
at (`web/src/pcb/walk.ts`, `web/src/pcb/editor.ts`,
`scripts/netloom/view_commands.py`). No prior project knowledge assumed.

## Explain-back: what must be built and why

Merge 2 is the second half of routing parity. The router already routes with
45-degree postures and merge 1 landed rules/clearance. What is missing is the
behavior when a route is blocked by existing copper. pcbnew gives users two
escape hatches and this merge ships both:

1. **Walkaround**: an A* search (`walk.ts`) finds a detour around the
   blocking copper on a 0.25 mm grid, capped at 40k node expansions. The
   existing implementation re-sorts its open set on every expansion (slow)
   and returns raw 8-direction staircase paths. The work: replace the sorted
   array with a binary heap, add a bounding-box prefilter to the per-neighbour
   clearance checks, and convert the staircase output into 45-degree
   postures, re-validating each produced diagonal so no invalid segment is
   ever committed.
2. **Single-level shove**: when no detour exists, exactly one blocking track
   may be pushed aside in the same undo step as the new route. Hard rules: a
   track whose endpoints sit on a pad or via must never be shoved (that would
   silently open a circuit), and shoved tracks must be clearance-checked
   against each other, not just exempted from the check against the new
   track. Cascades (shoved track pushing another) are explicitly out of
   scope.
3. **The interaction contract**: walkaround first, shove only if walkaround
   fails, otherwise a 400 refusal that leaves the file untouched.
4. **Verification**: unit tests, a kicad-cli DRC oracle proving the detour is
   DRC-clean, Playwright e2e, parity row 61 ticked, phase-4 marked done.

Why: without these two behaviors the router refuses any blocked route, which
is the most common routing situation on a real board; without the endpoint
guard and cross-check, shove silently corrupts connectivity.

## Findings

### B1 — Blocker — The exact trigger rule for walkaround vs shove is not pinned
**Evidence:** Brief goal 3: "walkaround triggers when a detour exists within
the node bound; shove only when walkaround fails." Phase-4 doc line 61 adds
"where the walkaround is unreasonable, one track is shoved" — "unreasonable"
appears nowhere else and is never defined. In code (`editor.ts:575-609`)
walkaround runs on every pointer-move during routing, and shove is attempted
inline when clearance fails.
**Rationale:** "Fails" has at least three readings: A* returned null (no
path), A* hit the 40k ceiling (board too big — the Risks section says this
should be a *refusal*, not a shove), or the detour exists but is
"unreasonable" (undefined length/cost ratio?). An implementer must guess
whether the trigger is automatic on click, per pointer-move, or a mode, and
must guess the threshold at which a found-but-long detour converts to a
shove attempt. Each guess produces a different router. The brief contradicts
itself on the 40k-ceiling case: refusal (Risks) or shove trigger (goal 3)?

### B2 — Blocker — The `shove:` schema contradicts itself between documents and code
**Evidence:** Phase-4 doc step 10 (line 153) specifies
`shove: {track_uuid, dx, dy}` — a singular object with field `track_uuid`.
The server (`view_commands.py:279-291`) actually accepts a *list* of
`{uuid, dx, dy}` entries (max 16), field name `uuid` not `track_uuid`. The
editor sends a list (`editor.ts:673`). The brief says only "the `shove:`
schema ... must be pinned" without pinning it.
**Rationale:** The one artifact the brief says must exist before Playwright
tests "have something to drive" exists in two incompatible forms. Also
undefined: who computes `dx/dy` (the editor picks a shove `amount` in
`editor.ts:594` from an unspecified formula — clearance? width? half-grid?),
whether diagonal shoves are legal (`shovePlan` returns `{0,0}` for diagonal
tracks and the "caller falls back" — to what?), and whether the server must
reject non-axis-aligned or non-perpendicular shoves.

### B3 — Blocker — "Per-diagonal re-validation against the server's `_route_check`" is undefined and self-contradictory
**Evidence:** Brief goal 1: "output post-processed to 45-degree postures with
per-diagonal re-validation against the server's `_route_check`." Phase-4 step
11 says only "per-diagonal re-validation." `_route_check` is server-side
Python; the walkaround and post-processing run client-side in TypeScript on
pointer-move.
**Rationale:** Literally read, this demands a server round trip per produced
diagonal per pointer-move — vastly worse jank than the A* re-sort the merge
exists to fix. The plausible readings (mirror `_route_check` in JS; validate
only the final committed path; validate once per stable path) are all
different implementations with different latency and consistency properties,
and a JS mirror re-creates the preview-vs-enforcement drift merge 1 just
eliminated. "Which calls, how often" has no answer in any document.

### B4 — Blocker — "Pad/via-attached" endpoint guard and its refusal path are undefined
**Evidence:** Brief goal 2 and phase-4 step 12: "refuse to shove a track
whose endpoints are pad/via-attached." No definition of "attached" exists:
geometric coincidence within an epsilon? Same pad/via uuid in the
connectivity graph? Both endpoints or either? Nor is the refusal behavior
defined: does the router skip that candidate and try the next blocking track
(`editor.ts:589` loops candidates), or refuse the whole route with 400?
**Rationale:** The guard is the safety core of the whole merge ("never open
a circuit") and its trigger condition is a guess. An epsilon-based guess
misses attached tracks; a graph-based guess needs a connectivity source the
documents never name. The skip-vs-refuse choice changes the fallback chain
the brief claims to pin.

### M1 — Major — "Measured jank" has no acceptance criteria
**Evidence:** Brief goal 1 and phase-4 step 9: "spatial index only if
measured jank" / "only when a 40k-node board measurably janks."
**Rationale:** No metric (pointer-move latency ms? frame drops?), no
threshold, no fixture (which board? generated how?), no measurement method
(manual stopwatch? a vitest benchmark?). "Measured" is unverifiable as
written; the implementer decides alone whether the spatial index gets built,
and the reviewer cannot check the decision.

### M2 — Major — "Byte-exact undo oracle" does not say what is compared
**Evidence:** Brief goal 2 and phase-4 step 12: "undo restores byte-exact
(oracle: full-file equality)."
**Rationale:** Full equality of which artifact — the `.kicad_pcb` bytes only,
or also the ledger/undo stack, the `.kicad_pro`, seq counters? Does
"byte-exact" include the ledger entry the undo itself appends (the phase
contract requires entries to be "agent-attributed" and undoable — undo of a
shove writes *something*, so post-undo state cannot equal pre-route state if
the ledger lives in the file)? One sentence resolves it; without it the test
asserts a guess. Separately, the brief (line 17) says undo "is tested"
already from merge 1, while goal 2 lists the byte-exact oracle as work to
do — done or not?

### M3 — Major — The brief cannot decide whether this merge is a build or a hardening pass
**Evidence:** Line 17: "Much is already in the tree ... This merge is the
*correctness and hardening* pass, not a greenfield build." The goals then
read as a build list ("binary heap open set, bbox prefilter ... output
post-processed ..."), and goal 4 lists "routing unit tests + kicad-cli DRC
oracle + Playwright" as if none exist, while line 17 says undo is already
tested and `walk.ts` already has a ponytail ceiling header.
**Rationale:** A naive reader cannot extract the remaining-work delta: which
goals are new code, which are fixes to existing code, which are already done
and only need verification. The acceptance checklist cannot be mapped to the
goals. One "current state vs. delta" table fixes it.

### M4 — Major — "Shoved-track cross-check against each other" is undefined
**Evidence:** Brief goal 2: "shoved-track cross-check against each other";
phase-4 step 12: "cross-checked against each other, not just uuid-exempted."
**Rationale:** Against each other and *what else* — the new track? All other
copper at their new positions? With which clearance (their own net class?
max-of-pair per merge-1 semantics)? "Uuid-exempted" refers to a current
behavior of `_route_check` that is never described, so the reader cannot tell
what is exempted today or what the cross-check adds. Up to 16 shoved entries
are accepted server-side, so a quadratic pairwise gap is a real failure mode
nobody specified a check for.

### M5 — Major — The 45-degree post-processing algorithm is unspecified, including its failure mode
**Evidence:** "Output post-processed to 45-degree postures" and Key Decision
2: "no committed staircases." `walkaround` returns raw 8-direction paths
including diagonals on a 0.25 mm lattice.
**Rationale:** Nothing says how the conversion works: merge collinear runs
only (leaves staircase zigzags — violates "no committed staircases"), or
chamfer staircases into long diagonals (new geometry that never passed the
`blocked` callback — which is why re-validation exists). And when a
chamfered diagonal fails re-validation: keep the original staircase
(violates the decision), refuse the route, or shove? The endpoint of the
chain is undefined. Also unstated: whether the 0.25 mm grid is fixed, and
how grid size interacts with the 40k ceiling on large boards.

### M6 — Major — Parity row 61's tick criteria are unstated
**Evidence:** Row 61: "walkaround, then push-and-shove | ✗ | L | hardest
item; walkaround first." Goal 5: "Parity row 61 ticked ... with the
single-level ceiling note." The phase contract (parity doc lines 78-82)
requires every phase to end with validated/undoable/agent-attributed
commands, "UI in both editors where it applies," oracle tests, and
Playwright coverage.
**Rationale:** pcbnew's push-and-shove is a full cascade; this merge ships
single-level. Ticking the row ✓ with a note is a parity *claim decision*,
not a fact — the brief does not say whether the row becomes ✓ or ◐, and a
reader cannot tell which the ceiling note justifies. Nor does the brief say
whether the phase contract's "both editors" applies to shove preview/status
(`editor.ts` singular in step 11) or what evidence (which test names) checks
the box.

### N1 — Nit — "Rule-sized vias" appears in scope with no definition or reason
**Evidence:** Brief goal 4 and phase-4 step 13 include Playwright for
"rule-sized vias" / "via placement with rule-sized diameters"; the brief
never mentions vias elsewhere.
**Rationale:** A naive reader cannot tell why via sizing is in a
walkaround/shove merge or what "rule-sized" asserts beyond what merge 1
already shipped ("track width / via size from net class" is ticked in row
60). Looks like scope leakage from merge 1's leftovers; say so or cut it.

### N2 — Nit — "netloom skill seams re-synced" is insider vocabulary
**Evidence:** Goal 5 and phase-4 step 13: "re-sync skill `netloom` (single
payload truth, per-pair clearance, dropped-rule refusal, heap+prefilter
walkaround)."
**Rationale:** "Skill," "seams," and "single payload truth" are undefined
for any reader outside this repo's history; no link or path
(`skills/netloom/...`?) is given. The parenthetical lists *what* changed
but not what re-syncing *is* — edit the skill's reference files to match the
new contract? Verify an index?

### N3 — Nit — "40k-node ceiling stays documented" does not say where
**Evidence:** Brief goal 1; phase-4 step 11 keeps "the `# ponytail:` ceiling
header" (present at `walk.ts:4-6`).
**Rationale:** Documented in the code header, the brief, the parity doc row,
the merge notes, or all four? Also the ceiling counts *expansions*, but goal
3's trigger rule says "a detour exists within the node bound" — nodes
expanded vs. path length vs. open-set size are conflated across the two
documents.

### N4 — Nit — "File untouched" refusal does not cover in-flight UI state
**Evidence:** Goal 3: "fallback chain walkaround → shove → 400 refusal, file
untouched"; phase-4 step 10 adds "with a human-readable message."
**Rationale:** Untouched file is clear, but the preview state is not: does a
refusal cancel the in-progress route, leave it dangling for the next click,
or revert the cursor? Playwright needs this to write an assertion.

## What an implementer would have to invent (summary)

The shove direction/amount formula; the walkaround-fail threshold that
switches to shove; the definition of pad/via attachment; the re-validation
call site and cadence; the jank metric; the byte-exact comparison target;
the staircase-conversion algorithm and its failure path; the row-61 tick
standard. Each is a coin flip today, and B1-B4 each change the observable
contract that Playwright is supposed to drive.
