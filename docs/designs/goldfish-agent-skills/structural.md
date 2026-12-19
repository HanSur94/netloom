# Goldfish Review — Structural (Mode: BRAINSTORM)

* **Target:** project-level markdown skills for the in-app EDA agent
  (`name/kind/description`, listed in the system prompt, loaded via
  `skill.list`/`skill.load`, project overrides of defaults, served over MCP)
* **Compared against:** `scripts/netloom/agent_core.py`, `scripts/netloom/mcp_server.py`,
  `docs/design/netloom-workflow-gates.md`
* **Reviewer:** egm-structural · **Date:** 2026-10-28

## Verdict

Half of this is already in the tree under another name. The part that needs
*verification* is the part markdown cannot do; interpretation is where markdown
earns its place. Ship skills as data, checks as tools, and put them where
`.netloom-workflow/` already lives. Zero blockers, five majors.

## Findings

### M1 — A skill that "verifies" is a tool with extra steps (Q1)
* **Severity:** Blocker for that one skill
* **Evidence:** the facts pre-fab-check wants already come back from tools:
  `run.export-fab` returns `{dir, zip}` (`agent_core.py:701-706`), DRC/ERC return
  violations, `run.bom` reports its path. `run.*` are idempotent, so "did DRC
  run" is answered by running it and reading the exit. `netloom-workflow-gates.md §5`
  already states the law: *verification = deterministic commands only*.
* **Rationale:** prose cannot fail. "Ensure DRC passed" lets the model write those
  words without calling anything; nothing disagrees. Every pass/fail claim in a
  skill is unverified by construction.
* **Requirement:** skills may only *sequence and interpret* tool calls, and any
  verdict must cite a tool return. Don't ship `pre-fab-check` as a skill — it is
  `run.kicad_drc` + `run.bom` + `run.export-fab`. Only if a fact is genuinely
  missing, add one read-only `run.fab-status`.

### M2 — Two per-project protocol layers, one typed, one prose (Q2)
* **Severity:** Major
* **Evidence:** `.netloom-workflow/{plan,gate,verify}.json` + `DESIGN-STATE.md` is
  already the project-level "how this project works" layer, and deliberately
  structured. A root `skills/` becomes a second, unvalidated one.
  `system_prompt()` (`agent_core.py:900`) also hardcodes procedure; a skill list
  must replace that paragraph, not extend it.
* **Requirement:** one precedence chain, declared once and returned by the loader:
  `<project>/.eda/skills/` > app defaults > nothing. Hermes gets no copy — it
  calls MCP `skill.list`/`skill.load`, same server, same registry.

### M3 — Provenance must be a return field, not a convention (Q2, Q4)
* **Severity:** Major
* **Evidence:** the hypothesis says "defaults overridden per project" but names no
  way to see that an override exists.
* **Rationale:** an override is a fork, forever — that is its whole semantics.
  Section-merging and version pins are where overrides rot.
* **Requirement:** each `skill.list` entry carries `source: default|project`,
  `shadowed: bool`, and short hashes of both copies. Equal hash = not an override;
  differing = visible drift. No `version:`, no migration, no merge.

### M4 — `kind: procedure|knowledge` predicts nothing (Q3)
* **Severity:** Major
* **Evidence:** both values are markdown, same frontmatter, same loader, same
  model; nothing branches on it.
* **Requirement:** delete it. Keep the one axis the loader acts on: `always: true`
  (body in every prompt — board rules only) vs. default (name + description, body
  via `skill.load`).

### M5 — `skills/` at project root: wrong namespace, first unbounded read (Q5)
* **Severity:** Major
* **Evidence:** project root already owns `fab/`, `bom/`, `renders/`, `netlists/`
  — all *generated*, all gitignored. Skills are source. KiCad's "Archive Project"
  pulls only referenced files, so a root `skills/` silently won't travel — while a
  cloned project *does* ship prose the model treats as instruction.
* **Requirement:** `<project>/.eda/skills/<slug>.md`, flat, stem = name, no
  nesting, no `name` field duplicating the filename, reject names resolving outside
  the dir. Inject bodies under a header naming the source.

## Structure I would ship

```
scripts/netloom/skills/board-rules.md     # always: true
scripts/netloom/skills/part-intake.md
scripts/netloom/skills/fab-release.md
<project>/.eda/skills/<slug>.md       # optional, whole-file overrides
```

Two tools registered next to `tool_schemas()` so the MCP server derives them for
free: `skill.list()` → `[{name, description, source, shadowed, hash}]`,
`skill.load(name)` → `{name, source, body}`. One line per skill in the system
prompt; bodies never preloaded except `always`.

## What I would delete

`kind:`; `pre-fab-check` as a skill; per-skill versions; a Hermes-side copy of any
skill; a loader in its own module — this is 80 lines in `agent_core.py`.

## Verified, no action needed

MCP derives every tool from `tool_schemas()` (`mcp_server.py:build`), so skill tools
added there reach Hermes/Claude Code with no second path. `.netloom-workflow/` is not
gitignored, confirming per-project protocol files are meant to be committed —
`.eda/skills/` inherits that correctly.
