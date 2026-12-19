# Implementation Readiness — in-app agent skills

Mode: BRAINSTORM (migration & compatibility). Read against live code at HEAD; baseline `pytest tests/test_agent_core.py tests/test_agent_activity.py tests/test_mcp_server.py` = 41 passed.

**Verdict: buildable, mostly for free. 2 blockers, 4 majors, 1 nit.** Both blockers are mechanical (a tuple and a char cap), not design gaps.

## Blocker — the 4 000-char tool-result cap silently corrupts skill bodies

`agent_core.py:1089` feeds the model `json.dumps(result)[:TOOL_RESULT_CAP]` with `TOOL_RESULT_CAP = 4000` (line 52). Measured: a 3 002-char body (78-char lines × 38) serializes to 3 127 chars with the envelope — 22 % headroom. A 4 000-char body serializes to ~4 160 and gets cut mid-string, so the model receives **invalid JSON** for the one tool whose whole job is returning prose. Migration requirement: `skill.load` must **reject** bodies over 3 000 chars (`raise ValueError`) rather than truncate, and the doc must state 3 000. MCP is unaffected (`RESULT_CAP = 200_000`, `mcp_server.py:38`) — see the divergence major below.

## Blocker — `test_tool_names_are_the_whitelist` fails unless the tools are registered

`tests/test_agent_core.py:50-56` asserts exact set equality of `tool_schemas()` against edit ops ∪ `READONLY_TOOLS` ∪ `EXTRA_TOOLS`. Adding `skill.list` / `skill.load` without listing them in `READONLY_TOOLS` (line 54) fails this test — which is the correct guard, so register them there and the whitelist invariant stays honest. No other test breaks: `tests/test_mcp_server.py:34-35`, `tests/test_agent_core.py:219` and `:324` all mirror `tool_schemas()` by construction. `activity_of` (line 956) needs two `_LABELS` entries or every skill load shows "working"; no test pins that fallback, so it is polish, not a failure.

## Major — MCP exposure is automatic, and that is fine but not uniform

`mcp_server.py:60` loops `tool_schemas()`, so skills appear on the stdio server with **zero** new code. Desirable: external harnesses never see `system_prompt`, so `skill.list` is their only discovery surface. But it inherits the in-app cap only if the cap lives in the reader, not the loop. Put the 3 000-char check in `agent_skills.body()`. Note a vocabulary collision: `netloom.py:1389` already passes `skills=["pcb-design-workflow", ...]` to Hermes kanban tasks; `<project>/skills/` becomes a third meaning of the word in this repo. Prefix the directory or accept the confusion — say which.

## Major — no YAML in this repo, so the 12-line parser is the correct choice

Zero `yaml` imports across `scripts/`, `tests/`, `netloomcore/`; `requirements-mcp.txt` pins only `fastmcp`. Stdlib-only parser: split on the closing `---`, then `line.split(":", 1)` for exactly `name`, `kind`, `description`; unknown keys ignored; missing frontmatter → name from filename stem, description from first non-empty line. Precedent exists for exactly this shape (`netloom.py:72` `STAGE_RE` parses DESIGN-STATE.md frontmatter-ish headers). Do not add a dependency for three keys.

## Major — path safety: validate the name, never join it

Two reusable guards: `netloom.project_board()` (line 2207: no leading `/`, no `..` part, `isfile`, `realpath`+`commonpath`) and the stricter `validate_deck()` (line 1046: exact membership in the discovered list). Take the deck pattern — `skill.load` looks the name up in `discover()`'s dict, so no user string ever reaches `os.path.join`. Add `^[a-z0-9][a-z0-9-]{0,31}$` for names and dedupe by that key.

## Major — failure modes all collapse into existing machinery

`execute_tool` catches `(ValueError, OSError)` at line 425 → `{"ok": false, "error": str(exc)[:200]}`. So: missing `skills/` → empty list (not an error); unreadable file → `ValueError("unreadable skill: X")`; repo-vs-project duplicate → project wins, one dict `update()` after repo defaults; unknown name on load → `ValueError`, which also forces the model to call `skill.list` and self-correct. A skill naming a dead tool cannot be checked cheaply: **do not** validate at load. Add one test that greps `[a-z]+\.[a-z_-]+` tokens in the three shipped defaults and asserts membership in `tool_schemas()`; user prose stays trusted.

## Sizing (measured, not estimated)

- `system_prompt` today: **651 chars / ~162 tokens**. One skill line ≈ 76 chars, so 3 defaults add **228 chars (+35 %)**, ~57 tokens.
- Caps: 12 skills × ≤160-char description ≈ **2 160 chars worst case**; with the 3 000-char body cap a single load is ≤3 127 chars.
- `tool_schemas()` is already **10 359 chars / ~2 590 tokens** for 23 tools; two more add ~450 chars.
- Steps: `AGENT_MAX_STEPS = 8` in-app (`agent_deep` gets 30). Three sequential `skill.load`s eat 3 of 8 — the prompt must say *"load at most one skill per turn, and only if its description matches"*.
- Repo default dir: `os.path.dirname(os.path.dirname(ac.HERE))` currently resolves correctly, but `netloom.py:112` uses `realpath` precisely because `~/bin/netloom` is a symlink — use `realpath` for the defaults lookup too, one call.

## Nit — the MCP docstring already lies about the tool count

`mcp_server.py:5` says "the same 17 tools"; there are 23. Don't add a literal for skills; keep it "the same tools".

## Smallest shippable slice

`scripts/netloom/agent_skills.py` (~70 lines: fence parse, `discover()`, `body()`, `DEFAULT_DIR`), two spec entries + two `_dispatch` branches, `skill.list`/`skill.load` in `READONLY_TOOLS`, three `.md` defaults under `<repo>/skills/`, one guarded paragraph in `system_prompt`, one test in `test_agent_core.py` (traversal + missing dir + project-overrides-repo). **Skipped:** per-skill tool allowlisting, any skill write/edit tool, `kind` filtering, hooks. **Rollback:** no `skills/` dir → the prompt paragraph must render empty so the old prompt is byte-identical; assert that in the test.
