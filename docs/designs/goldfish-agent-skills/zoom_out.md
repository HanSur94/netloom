# Zoom out: does the in-app EDA agent need a skills system?

Verdict: not now, and probably not in this shape. The proposal adds prose to a
system that cannot measure whether prose helps, while the failures I can
find are a broken feedback loop and a missing rules surface.

Measured: 23 tools, 10.3 KB of schemas (~1.9k tokens), a **651-char** prompt that
already names the loop (inspect, DRC/ERC, place, lookup, SPICE, render, fab), plus
`project_context` files + `STAGE:`.
`docs/designs/deepagents-harness.md` §4 already lists skills as a non-goal with an
explicit trigger — *"add when a task actually decomposes."* It does not meet that
trigger; it redefines "skills" as a knowledge store.

## 1 [Blocker] The agent cannot see its own DRC

Edits are ghosted (`_edit` → `model_edit_preview`, nothing persisted), while
`run.kicad_drc` runs kicad-cli against the `.kicad_pcb` **on disk**. After staging
a track, the agent's DRC describes the board *before* its change, so it cannot
verify its own edit; it must auto-apply, or ask the human to hit Apply and re-run.
The user is the compile step. No markdown fixes this. One tool — DRC against a
temp copy with the ghost queue applied — buys more correctness than the whole
skill set.

## 2 [Major] No eval, so skills are unfalsifiable

`tests/test_agent_core.py` round-trips against a scripted fake LLM: whitelist,
ghost policy, history. Nothing grades an engineering outcome. Without 5–8 golden
tasks with an objective oracle — decoupling cap within N mm of U1's supply pin,
DRC errors zero-or-unchanged, netlist unchanged, BOM footprints complete — you
cannot tell a skill that helps from one that makes replies longer. It also settles
whether (a) or (d) was already enough.

## 3 [Major] The knowledge that matters is per-board

Clearance, track/via size, stackup and DRC severities come from `.kicad_pro` net
classes and `.kicad_dru`; `tool_schemas` has no reader for them (`list-items`
returns geometry, not rules). A skill asserting "0.2 mm clearance" is wrong on the
first board whose net class says 0.15 — and now the wrong number carries the
authority of a checked-in file. Board facts belong in a tool result.

## 4 [Major] Decay is duplication, not neglect

"Rewritten from the user's Hermes electronics skills with provenance lines"
creates a second copy of documents that keep moving (KiCad versions, JLCPCB
capabilities). A provenance comment is a promise, not a mechanism. `pre-fab-check`
and `part-intake` are worse: they narrate `run.export-fab` / `design.import-part`,
so every schema change makes the procedure quietly false. The failure mode is not
"nobody reads them" — it is "everyone reads them and they are wrong", made worse by
the system-prompt listing granting them authority. A lint test on referenced tool
and argument names would catch it — but if you need that test, put the text in the
tool description, where the schema already validates it.

## 5 [Major] Model-chosen loading has a discovery problem

A prompt-level list helps only if the model recognises the need. It knows
"decoupling"; it does not know "this repo stages edits, requires Apply, DRC reads
disk" — that is prompt work, not a skill. Loaded text also competes with a
4000-char result cap and 6000-char history.

## 6 [Major] MCP does not need a second loader

`mcp_server.build` exposes tools only, no prompt or project context. But Hermes and
Claude Code already have skills/instructions; FastMCP's `instructions=` is the
one-line MCP fix. `skill.list`/`skill.load` over stdio duplicates the host's own
facility and leaves two loaders to keep in sync.

## Ranked alternatives

- **(d) Nothing** — defensible. No reported failure is a knowledge failure.
- **(c) Paste per chat** — works today; the transcript is already memory
  (`agent-memory.md`, 12 turns). Persist instead: read `DESIGN-STATE.md` notes or a
  project `AGENTS.md` into `project_context` — ~10 lines, no loader, no convention.
- **(a) Prompt** — 651 chars names the tools but not the order of operations for a
  real task (inspect → propose → ghost → apply → DRC → fab) nor the ghost/disk gap.
- **(b) Golden tasks** — the actual answer; it decides everything above.

Build order: DRC-on-ghost, golden-task harness, project notes in the prompt.
Revisit skills only if a *measured* failure is "the model lacked a procedure not
derivable from tool results" — then as static files.
