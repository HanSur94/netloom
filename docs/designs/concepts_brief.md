# Agent skills in the EDA viewer — concepts brief

* **Author:** UltraCoder (EGM brainstorm, 6 Goldfish lenses)
* **Date:** 2026-10-28
* **Status:** brainstorm complete — recommendation: do NOT build a skills loader yet
* **Lenses:** design_critic, codebase_details, zoom_out, comprehension,
  implementation_readiness, structural (reports in `goldfish-agent-skills/`;
  two of them landed late due to a backend outage — see the note there)

## Overview

The idea was to give the in-app EDA agent "skills": short markdown documents
in a project folder, listed in the system prompt, loaded on demand through
`skill.load`, with shipped defaults (pre-fab check, part intake, board rules)
and a distilled best-practice set. Six lenses examined it against the live
code. They agreed: the mechanism is cheap to build, but it does not pay for
itself yet, and the two defects it would paper over matter more than the
documentation.

## Analysis

**1. The agent cannot see the consequences of its own edits (blocker).**
Edits are staged as ghosts and never written until Apply, while
`run.kicad_drc` runs kicad-cli against the `.kicad_pcb` on disk. The check
therefore describes the board *before* the change, and the human Apply click
is effectively the compile step. No skill file closes this loop; a
DRC-on-ghost check does.

**2. Board facts have no reader, so prose about them would lie.**
Clearance, track width, via size and DRC severities live in `.kicad_pro` /
`.kicad_dru`, and nothing in the repo reads them; the router falls back to
`board_rules.DEFAULTS`. A markdown "board rules" page would state numbers the
board may not have, with nothing to detect the drift. Three lenses found this
independently — the knowledge is a **tool**, not a page.

**3. Token economics do not favour a loader as scoped.**
The whole system prompt is 651 chars. The three proposed defaults cost ~228
chars inlined (+35%), while `skill.load` costs a tool round trip out of an
8-step budget (`AGENT_MAX_STEPS`). Hard blocker: `TOOL_RESULT_CAP = 4000`
truncates *after* `json.dumps`, so a 4000-char body would arrive as invalid
JSON — bodies must be capped near 3000 chars, never truncated.

**4. The per-project protocol layer already exists.**
`.netloom-workflow/{plan,gate,verify}.json` and `DESIGN-STATE.md` carry
per-project state, and `netloom.read_stage` already parses a `notes` field.
A root `skills/` folder would be a second, unvalidated version of the same
idea — and it collides with the generated `bom/`, `renders/`, `fab/` dirs.

**5. Prose cannot fail, so it rots silently.**
Tests are round-trips against a scripted fake LLM; a skill's advice is never
exercised. The keeper: a ~25-line test that greps every skill for backticked
tool names and JSON examples and asserts they exist in `tool_schemas()` and
validate — a rename then fails CI instead of teaching the model a tool that
does not exist.

**6. The catalog would live in exactly one place.**
`skill.list` over MCP is only needed because MCP clients never see
`system_prompt()`. Generated once and reused, or the two paths diverge — the
failure `mcp_server.py` already warns about.

## Goals vs Non-Goals

* **In scope (recommended, in order):**
  1. DRC/ERC that can check a staged ghost (feedback the agent lacks).
  2. `design.board-rules`: live clearance/width/via defaults from
     `board_rules` today, from `.kicad_pro`/`.kicad_dru` once a reader exists.
  3. Move the agent's hardcoded instruction lines into
     `scripts/netloom/skills/*.md`, read at prompt build. No tool, no frontmatter:
     `system_prompt()` is rebuilt every turn, so an edit applies next message.
* **Out of scope (now):** `skill.list`/`skill.load`, `kind: procedure|knowledge`,
  shipped procedure skills, distilled stackup/thermal/EMC prose, intent-based
  matching, a skill editor UI, mirroring the Hermes electronics skills.

## Key Decisions & Staging

1. **Do not build the loader yet.** Both blockers are missing *facts*, not
   missing prose. Revisit when a body exceeds the 4 KB prompt budget or when
   skills are genuinely user-authored per project.
2. **If built later, this shape survives review:** `<project>/.eda/skills/<slug>.md`,
   filename = name, first line = description, body < 3000 chars, a project
   file replaces the default whole-file, `skill.load` returns `source`
   (`default` | `project:<relpath>`) and what it shadowed. No `kind`, no
   versions, no merges.
3. **Never restate a number a tool can compute.** That rule alone would have
   caught the board-rules page.
4. **Cost note:** a skill catalog adds ~200-250 fixed tokens per call on the
   DeepAgents harness — the same overhead this session spent cutting.
