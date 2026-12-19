# Goldfish BRAINSTORM — egm-structural: merge-2 walkaround/shove brief

* **Target:** `docs/designs/merge2-walkaround-shove-brief.md` (the brief)
* **Compared against:** `docs/designs/phase4-board-rules-routing.md` (merge-1 design, merged),
  `docs/design/netloom-v6-parity.md`, and the live tree (`web/src/pcb/walk.ts`,
  `web/src/pcb/editor.ts`, `scripts/netloom/view_commands.py`)
* **Lens:** document structure, template compliance, cross-document drift, in-tree structural debt
* **Date:** 2026-10-26

All findings are Dimension: Long-Term Tech Debt & Maintainability.

---

## Finding 1 — Blocker: goal 1 pins per-diagonal re-validation "against the server's `_route_check`", which is not a thing the client can do

**Evidence:** Brief line 38-39: "output post-processed to 45-degree postures with
per-diagonal re-validation against the server's `_route_check`". `_route_check` is a
server-side Python function in `scripts/netloom/view_commands.py` that validates whole
route commands. The post-processing lives client-side in `web/src/pcb/walk.ts`, which
runs per pointer-move. The phase-4 doc (section 8, step 9) says only "per-diagonal
re-validation" without naming an authority. Read literally, the brief requires an HTTP
round-trip per diagonal per pointer-move — the same brief's Analysis flags
full-board scans per pointer-move as a freeze risk. Read charitably (re-validate
locally with the same clearance semantics), the words "against the server's
`_route_check`" are wrong, and the two documents now describe the same step with
different meanings.

**Rationale:** The brief's stated job is to pin the interaction contract before
Playwright tests have something to drive. A goal that is either infeasible or
mis-worded cannot be drafted or tested against. This is exactly the drift the brief
exists to prevent, present inside the brief itself.

**Maintainability requirement:** State where per-diagonal re-validation executes and
against what authority. One sentence: which function, client or server, and what
"validated" means for a diagonal before commit.

## Finding 2 — Major: shipped `shove:` schema contradicts the single-level contract, and no goal owns fixing it

**Evidence:** `scripts/netloom/view_commands.py:279-281` accepts `shove` as a list of up
to 16 entries; lines 305-309 let a shove entry translate a via. Every document says
single-level means exactly one track moves (phase-4 doc section 3 terminology, brief
Overview and Key Decision 1). The client only ever sends one entry
(`editor.ts:673`), so the shipped server schema is wider than the contract by 15
entries and one object kind. The brief's Analysis says the `shove:` schema "must be
pinned", but none of the five goals names this narrowing; goal 3 covers triggers and
the fallback chain only.

**Rationale:** A schema that accepts 16 shoves today becomes a de-facto cascade API
tomorrow. Any scripted caller can already move 16 tracks in one ledger step, and the
undo oracle then protects a behavior the docs claim does not exist. When the
endpoint guard lands (goal 2), it will be written against a schema whose shape the
docs deny.

**Maintainability requirement:** Pin the schema in the brief: one entry, tracks only,
or state explicitly why the server keeps a wider envelope than the contract. The
goal list must own the narrowing, not just the Analysis section.

## Finding 3 — Major: merge-2 scope exists in three places with no authoritative-source statement, and the copies already diverge

**Evidence:** The same work items appear as (a) brief goals 1-5, (b) phase-4 doc
section 6 "What changes (merge 2)" items 10-13, and (c) phase-4 doc section 8 steps
9-13. Divergences found without looking hard: re-validation authority (Finding 1);
phase-4 step 9 says keep the "`# ponytail:` ceiling header" while brief goal 1 says
"40k-node ceiling stays documented" (compatible but not the same sentence); phase-4
step 11 assigns `render.ts`/`scene.ts` shove-preview work that the brief drops
silently (Finding 4). Neither document says which one wins after merge 2 lands.

**Rationale:** Two maintained copies of one merge's scope drift; three copies drift
faster. Merge 1's own history proves the point: its doc claimed the client default
constants were deleted, yet `editor.ts:14-17` still carries `CLEARANCE = 0.2` and a
hardcoded `DEFAULT_RULE` fallback. The next reader will not know which text to
believe.

**Maintainability requirement:** The brief must declare the relationship: either it
is a delta against the phase-4 doc (and says so, citing section 8 steps 9-13), or it
supersedes those steps (and the phase-4 doc gets a pointer). Pick one; write it in
the brief's header.

## Finding 4 — Major: phase-4 step 11 (shove preview / status UI in `render.ts`/`scene.ts`) has no counterpart in the brief's goals

**Evidence:** Phase-4 doc section 8 step 11: "`web/src/pcb/editor.ts` (+
`render.ts`/`scene.ts`): shove preview and status; walkaround status." The brief's
goals cover walkaround (1), shove guard (2), interaction contract (3), verification
(4), parity bookkeeping (5). Preview rendering work appears nowhere. The live tree
confirms the gap is real: `editor.ts:604` announces a shove only via status text;
there is no preview rendering of the displaced track.

**Rationale:** Either the UI work was intentionally descoped — in which case the
brief must say so, because the phase-4 doc promises it — or it was lost in the
restating. Silent scope drops between documents are how merges ship half a contract:
Playwright then has nothing visible to assert against.

**Maintainability requirement:** Add the preview/status work to a goal or list it as
an explicit non-goal with a reason. Do not leave it implied.

## Finding 5 — Major: the walkaround lattice constant has two owners, and residual client default constants survive merge 1 undocumented

**Evidence:** `walk.ts:41` defaults `grid = 0.25`; `editor.ts:15` sets
`GRID = 0.25`. The walkaround returns points on its own lattice; the editor snaps to
its own grid; correctness of a committed detour depends on these two numbers
agreeing, and neither file references the other. Separately, `editor.ts:14-17` keeps
`CLEARANCE = 0.2` and `DEFAULT_RULE` as fallbacks and `editor.ts:227,484` keep
literal `0.25`s, after the merge-1 doc (section 6 item 2) said the client stops
re-deriving rules and the divergent constants are deleted. The brief is silent on
both.

**Rationale:** Magic numbers with two owners drift in one file at a time. A grid
mismatch produces detours that miss the editor's snap lattice; a fallback clearance
produces previews that disagree with enforcement — the exact bug class phase 4
exists to kill. "Fallback" constants that outlive their migration are unowned
decisions.

**Maintainability requirement:** One owner for the routing grid (import it, do not
redeclare it), and the brief should either bless the remaining client fallbacks in
writing or schedule their deletion.

## Finding 6 — Nit: section heading truncates the template name

**Evidence:** Brief uses "## Key Decisions & Staging"; the concepts-brief template
(EGM brainstorm skill) names the section "Key Decisions & Staging for Next Steps".
All four required sections (Overview / Analysis / Goals vs. Non-Goals / Key
Decisions) are otherwise present, heading levels are clean (H1 then H2, no skips),
and author/date lines follow the template.

**Rationale:** Template heading names are what downstream tooling and readers grep
for when `/egm-draft` ingests the brief as its Priority-1 source.

**Maintainability requirement:** Match the template heading exactly.

## Finding 7 — Nit: the brief is not self-locating for a fresh reader

**Evidence:** The brief references "parity row 61", "the parity doc", "the phase-4
Goldfish review", and "the `netloom` skill" without a single path. The repo has
both `docs/design/` (parity doc lives here) and `docs/designs/` (phase-4 doc and
this brief live here) — a stateless reader who follows the obvious guess lands in
the wrong directory.

**Rationale:** The brief is the intake for drafting and review by people who were
not in the brainstorm. References without paths are decisions the reader cannot
verify.

**Maintainability requirement:** Cite `docs/design/netloom-v6-parity.md` (row 61),
`docs/designs/phase4-board-rules-routing.md`, and the skill path on first use.

## Finding 8 — Nit: goal 1's "spatial index only if measured jank" has no measurement criterion

**Evidence:** Brief goal 1 and phase-4 step 9 both condition the spatial index on
"measured jank" without a threshold (frame ms? pointer-lag? board size?).

**Rationale:** An unmeasurable condition is decided by whoever is tired that day;
the resulting either/or is a permanent open question in every future review.

**Maintainability requirement:** One number (e.g., pointer-move handler over N ms on
the largest fixture board) or drop the conditional and state "no spatial index this
merge".

## Finding 9 — Nit: `walk.ts` owns the shove planner; the file name lies about its contents

**Evidence:** `web/src/pcb/walk.ts` exports both `walkaround` and `shovePlan`; the
phase-4 doc step 9 scopes `walk.ts` to walkaround fixes only, and the brief follows
that framing. Shove planning has no file of its own.

**Rationale:** The next merge (cascade shove, phase 4.x) will grow shove logic
inside a file named for walking. Small now, annoying later.

**Maintainability requirement:** Rename to `routing.ts`/`router.ts` or split
`shovePlan` out when the endpoint-guard work touches it — one line in the brief's
staging section is enough.

---

## Notes on what was checked and found clean

- "Merge 2" terminology is consistent across the brief, the phase-4 doc, and the
  parity doc's "Merge 1 (2026-10-25)" annotation style; the single-level ceiling is
  stated identically in all three.
- Goals are otherwise testable: heap, bbox prefilter, endpoint-guard refusal,
  byte-exact undo oracle, DRC-clean detour all admit a pass/fail check.
- The hypothesized duplicated *logic* between `walk.ts` and `editor.ts` does not
  exist — `editor.ts` imports `shovePlan`/`walkaround`. The real duplication is
  constants (Finding 5).
- The client zero-push guard exists (`editor.ts:595` skips `dx=dy=0` plans), so
  `shovePlan`'s diagonal fallback cannot commit a no-op shove today; the risk is
  the server schema (Finding 2), not this path.
