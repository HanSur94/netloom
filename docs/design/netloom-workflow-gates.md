# eda-workflow — GJC workflow, minimal port (spec v1)

Goal: bring the **only necessary** GJC mechanisms into the EDA design loop.
Everything below is deliberately borrowed or deliberately refused. Companion
to `netloom-v3.md` (same directory); the viewer half of this spec is the
`gate` / `verify` keys in `status.json`.

## 0. What transfers, what does not

| From GJC | Verdict |
|---|---|
| Durable state on disk, chat history is never state | **Adopt** — you already have it (`DESIGN-STATE.md`, `.netloom-activity.jsonl`); spec adopts them as the phase source of truth |
| Plan before execute, human approves the plan | **Adopt** — `plan.json` + gate G1 |
| Gates: structured question, bounded answer, work resumes | **Adopt** — this is the missing return channel (today's chat→inbox→kanban is fire-and-forget) |
| Verify before "done" (parent checks the artifact itself) | **Adopt** — deterministic checks only, gate G2 |
| Coordinator MCP, event journal, `watch_events`, turn records | **Refuse** — files + mtime polling already work |
| Worktrees per task | **Refuse** — replaced by export-ZIP revisions (§6) |
| Review lane cohorts (RedTeam/Cleaner/Architect) | **Refuse** — 13 generations of micro-nits, zombie sessions; EDA has DRC exit codes instead |
| Consensus planning (`ralplan`) | **Refuse** — plan is one small JSON, one approver |

## 1. State layout (per project directory)

```
<project>/
  DESIGN-STATE.md            # EXISTING — "STAGE: N NAME" + notes = phase truth
  .netloom-activity.jsonl        # EXISTING — append-only run/tool log (viewer RUNS tab)
  .netloom-workflow/
    plan.json                # design plan, written end of Spec
    gate.json                # THE pending gate — absent = none
    answer.json              # latest answer (id must match gate id)
    verify.json              # G2 result (deterministic checks)
    rev/rev-NN-<stage>.zip   # export snapshot per gate pass (§6)
```

One pending gate at a time. No queue, no database. `ponytail:` single-slot
gate — if two approvals genuinely race, the newer overwrites and logs an event;
upgrade to `gates/*.json` queue only if a board actually needs two approvers.

## 2. Phase model — existing stages + two gates

Stages unchanged (`netloom` reads them today): 0 Setup, 1 Spec, 2 Placement,
3 Routing, 4 Validation, 5 Fab.

- **G1 — plan approval.** End of stage 1. Agent writes `plan.json` +
  `gate.json(kind=plan_approval)`, then stops issuing stage-2+ tools until
  `answer.json` matches the gate id. Choice `revise` → edit plan, new gate id.
  Choice `abort` → stage stays 1, log event.
- **G2 — verify gate.** End of stage 4, before Fab. Deterministic only (§5).
  `ok:true` → write `verify.json`, snapshot rev (§6), append
  `STAGE: 5 Fab`, fab exports appear in the EXPORT menu. `ok:false` → stage
  stays 4, agent iterates, viewer NOW card shows the failing check.

Rule (enforced by the workflow skill, not a daemon): **an agent may not write
`STAGE: N+1` unless the gate covering stage N is answered (G1) or passed (G2).**

## 3. Schemas

`plan.json`
```json
{ "id": "plan-001", "project": "rc_led", "stage": 1,
  "parts": [ { "ref": "U1", "value": "AMS1117-3.3", "mpn": "...",
               "footprint": "SOT-223", "source": "lcsc|digikey",
               "supplier_pn": "C6186" } ],
  "rails": ["5V", "3V3", "GND"],
  "outline_mm": [40, 25],
  "constraints": { "layers": 2, "min_track_mm": 0.2, "min_via_mm": 0.4 },
  "notes": "..." }
```

`gate.json`
```json
{ "id": "g1-plan-001", "kind": "plan_approval|verify", "stage": 1,
  "question": "Approve 12 parts · 2 layers · 40×25 mm?",
  "choices": ["approve", "revise", "abort"],
  "refs": ["plan-001"], "ts": "2026-10-11T18:40:00+02:00" }
```

`answer.json`
```json
{ "id": "g1-plan-001", "choice": "approve", "comment": "", "ts": "..." }
```
Stale answer (id ≠ current gate id) = ignored, never an error.

`verify.json`
```json
{ "id": "g2-001", "ok": true,
  "checks": [
    { "name": "drc",   "exit": 0, "detail": "0 violations" },
    { "name": "erc",   "exit": 0, "detail": "0 errors" },
    { "name": "open",  "exit": 0, "detail": "0 unconnected" },
    { "name": "visual", "verdict": "pass", "image": "pcb.png" }
  ], "ts": "..." }
```

### `agent_question` gate (tool `agent.ask`)

The in-app agent asks a design decision (parts, board size, cost) through the
single gate slot. Extra fields on top of `gate.json` above:
```json
{ "id": "a1b2c3d4", "kind": "agent_question", "stage": null,
  "question": "Which 3V3 regulator?\n\n- ldo: LDO AMS1117 - cheap  (recommended)\n- buck: Buck TPS62130 - efficient",
  "choices": ["ldo", "buck"],
  "asked": "Which 3V3 regulator?",
  "options": [ { "id": "ldo", "label": "LDO AMS1117", "why": "cheap" },
               { "id": "buck", "label": "Buck TPS62130", "why": "efficient" } ],
  "recommended": "ldo" }
```
`choices` stays a list of strings (the option ids) so the existing gate card
shows one button per option; `question` is the readable text with label,
reason and the recommended mark. The setting `questions` (`ask` default |
`auto`, in `~/.netloom/settings.json`) decides: `ask` writes this gate and the
tool returns `status: waiting`; `auto` writes no gate, returns the
recommended option at once and appends one line to `.netloom-activity.jsonl`.

The asking turn adds `channel` and `auto_apply` to the gate (the tool may run in
the Claude harness' MCP process, which knows neither), writes the question as a
plain agent line to that channel's transcript and ends with status `waiting`
(no further LLM call, no further tool). `POST /api/v1/chat/answer` with an
option id writes `answer.json` as for any gate, appends the chosen option
(label, plus the comment) as a user line to that channel and starts one new turn
whose user message is that line. A repeated or stale answer changes nothing
(409); a new chat message instead of an answer removes the open question, so a
later answer to its id is stale. Without an agent the answer is kept and one
agent line says so. Other gate kinds are unaffected.

`status.json` additions (viewer contract — nullable, hidden when absent, same
rule as `conv` / `bom`):
```json
"gate":   { "id": "...", "kind": "...", "question": "...",
            "choices": [...], "stage": 1 },
"verify": { "ok": false, "failing": ["drc"] }
```

## 4. Roles

| Actor | Writes | Reads |
|---|---|---|
| Agent (electronics-engineer) | `plan.json`, `gate.json`, `verify.json`, `STAGE:` lines, `.netloom-activity.jsonl` | `answer.json` (poll, by id) |
| netloom (CHAT column) | `answer.json` | `gate`, `verify`, stage ladder |
| Dispatch (chat→inbox→kanban) | unchanged | gates are **not** chat messages |

The agent resumes from `DESIGN-STATE.md` + `gate.json`/`answer.json` after any
crash, restart or compaction — never from conversation history (GJC's core
lesson, and your `gjc-viewer` already proves the pattern).

## 5. Verification gate — deterministic commands only

| Check | KiCad backend | EasyEDA backend |
|---|---|---|
| DRC | `kicad_drc.py` (exit 0 / **5** = violations) | `eda.pcb_Drc.check()` → `d[].list[].list[]` |
| ERC | `kicad_erc.py` | `eda.sch_Drc.check(true,false,true)` |
| Unconnected | `pcb_info` / netlist | `find_unconnected_pins` + `raw.noConnected` |
| Visual | `kicad_render.py` → PNG → vision verdict | `ee_shot.py render r:L,T,R,B` → vision verdict |

Any non-zero exit or non-`pass` verdict ⇒ `verify.json.ok=false`. No LLM review
cohort, no second opinion — DRC is ground truth (skill law: render clean AND
DRC green).

## 6. Revisions (worktree substitute)

On each gate pass: export the project ZIP into `.netloom-workflow/rev/`
(KiCad project zip / EasyEDA export zip / LTspice deck as available). Rollback =
unzip. Keep last 5, prune older. No git requirement — deliberately weaker than
GJC worktrees, sufficient for one human + one agent.

## 7. Failure rules

1. Agent dies with `gate.json` pending → viewer keeps showing it; answer later
   still resumes the work.
2. Answer id ≠ gate id → ignore (idempotent replay safe).
3. Second `gate.json` written while one is unanswered → overwrite + append an
   `.netloom-activity.jsonl` event (`{"tool":"gate","detail":"overwritten g1-..."}`).
4. `answer.json` without `gate.json` → stale, ignored.
5. Stage line and gate disagree → gate wins; agent re-derives stage from disk.

## 8. Acceptance criteria

1. Kill the agent mid-Spec → restart lands on the same stage with the same
   pending gate still answerable.
2. Answer `revise` → `plan.json` changes and a **new** gate id appears; the old
   answer no longer matches.
3. One DRC violation at G2 → stage stays 4, `verify.ok=false`, failing check
   visible in the viewer NOW card.
4. G2 pass → `rev/rev-NN-*.zip` exists, `STAGE: 5 Fab`, fab files in EXPORT.
5. Same file set works for a `source: easyeda` project (different commands,
   identical contract).

## 9. Explicitly out of scope

Coordinator/broker, event journal + `watch_events`, worktrees/git, review lane
cohorts, consensus planning, gate queues or multi-approver flows, model
routing, session registration, anything requiring a daemon. Add only when a
real board run proves the single-slot gate insufficient.

### `board_run` gate (staged whole-board run)

`board_run.py` runs one prompt as seven stages (plan, parts, schematic, ERC,
board, DRC, outputs) and uses the single gate slot after each one:
```json
{ "id": "8da50d79", "kind": "board_run", "stage": "Board run · Plan",
  "question": "Stage 1 of 7, Plan, passed its test: 2 block(s), 3 part role(s).\n\nApprove to go on with Parts, or revise with a comment.",
  "choices": ["approve", "revise", "abort"], "run": "92ec15dd", "channel": "main" }
```
A stage that did not pass its exit test after two attempts, or that the user
stopped, asks with `"choices": ["retry", "abort"]` instead. `POST
/api/v1/chat/answer` writes `answer.json` as for any gate and then moves the
run: approve starts the next stage, revise / retry runs the same stage again
with the comment, abort ends the run. The run itself is
`.netloom-workflow/run.json` (`id, prompt, channel, status, stage, gate,
question, stages[{status, attempts, detail}]`). An `agent.ask` question asked
by a stage turn uses the slot as an `agent_question`; `run.json.question`
holds its id and the answer continues that stage, not a free turn.
