# Design Critic — agent skills (BRAINSTORM)

Lens: design coherence and taste. Read-only pass over `agent_core.py`, `mcp_server.py`, `board_rules.py`.

Facts checked: `tool_schemas()` serves 23 tools, 1,594 chars of descriptions, 10,359 chars of schema JSON; `system_prompt()` is 651 chars. `board_rules.py` is live and already has `summary(nets)` — "the API payload" — attached to the viewer document (`view_api_v1.py:173`).

Token economics is therefore not the objection: a six-skill catalog plus two schemas costs ~600 chars of fixed context against a 10 kB tool block, bodies paid on demand. Cap the catalog (say 12, then "N more, call skill.list"). Below is shape, not throughput.

## [Blocker] `board-rules` as a static knowledge skill restates state the repo computes

Rules are per-project, re-derived from `.kicad_pro` / `.kicad_dru` each load. A markdown file cannot hold them. Two outcomes, both bad: stale prose that silently disagrees with the router and the live-DRC preview — the drift you cite, with no diff to detect it — or a body rendered at load, in which case it is not markdown and `kind` is a lie.

Fix: drop it. Add `design.board-rules` returning `board_rules.rules_for(project).summary(nets)` — ~15 lines in `execute_tool`, live numbers, no second source of truth, free over MCP. If a skill belongs here it is a *procedure* ("read the rules before proposing a track"), never the rules themselves.

## [Major] `kind` is decoration until something reads it

Nothing consumes `procedure|knowledge`: the prompt lists name + description, load returns text. A field with no consumer is one users get wrong and no test catches.

Rung 6 — cut it: filename = name, first line = description, rest = body. No frontmatter, no YAML parser. If `kind` stays, it must change the *load envelope*: procedures come back as an ordered checklist, knowledge as reference prose.

## [Major] Override-by-name has no provenance and reads like inheritance

Signal: after a shadow, neither agent nor user knows whether the `pre-fab-check` they ran was the default or a project fork. Load must return `source: "default" | "project:<relpath>"` — one field, and exactly the lesson of vendored `translate_bom_pnp.py` ("do not edit here"), whose failure mode was nobody knowing which copy was live.

Semantics: whole-file override means a project wanting "default + our fab house's two extra checks" forks the file and drifts on the next default update, while users read "override by name" as merge. Name whole-file-replace a non-goal; better, drop override — project skills additive under a prefix, so a default update never loses to a stale copy.

## [Major] MCP: the tools are free, the catalog is not — and that asymmetry is a second code path

`build()` derives every tool from `tool_schemas()`, so both tools reach external harnesses at zero cost. But the catalog lives only in `system_prompt()`, which only the in-app agent and `agent_deep.py` call. An external harness gets two tools and no listing: it must guess `skill.list` is worth calling, and won't. The docstring promises "no second code path"; a catalog on one path is one.

Fix: put the catalog string in the `skill.list` description (`tool_schemas(project_dir=None)` — `build()` holds the project), one sentence in `system_prompt()`. Both surfaces agree, one generator.

## [Nit] Distilled best practices: own them, and forbid restating numbers

Rewriting prose from Hermes skills is *worse* than the verbatim precedent — no diff, so you cannot tell when the source improved, and a provenance line promises updates nothing enforces. Keep the distillation, soften provenance ("adapted from X, may lag"), and adopt one rule that also kills the board-rules mistake: a knowledge skill may not restate a number a tool can compute ("ask design.board-rules", never "keep 0.2 mm"). Only what the tools cannot tell you earns its place — why caps sit at the pin, the order of fab prep.

## [Nit] Skill text can name tools that do not exist

Pasted external prose is the one channel through which a plausible-but-absent `kicad-cli` enters context, against a prompt that says "never invent tool names". Say it once, in the system prompt.

## Verdict

Keep `skill.list` / `skill.load`: two tools and a flat file is the right size; catalog-plus-on-demand-body is the correct shape. Cut `board-rules` and `kind`; add `source` to load; generate the catalog once for both surfaces.
