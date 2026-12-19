# Two reports lost to the backend outage (2026-10-28)

`codebase_details` and `comprehension` ran to completion, but the ssh host
(a tailnet machine) dropped mid-run and stayed down for ~40 minutes, so their
heredocs never landed. Their returned findings are summarised here verbatim in
substance; the full transcripts are in the delegation log
(`deleg_a8afb089`).

**codebase_details (4 edits, no new module):** `READONLY_TOOLS`/`EXTRA_TOOLS`
(agent_core.py:54-58), a schema dict in `tool_schemas()` (:136-294), a
`_dispatch` branch (:431-458), optional `_LABELS` (:942-953). Only the tuple
is test-enforced (tests/test_agent_core.py:50-56); a forgotten `_dispatch`
branch fails at runtime as `unknown tool`, not in tests. No prompt cache:
`system_prompt` (:902-918) is rebuilt per turn and per deepagents graph.
`skill.load` must return before the project flock (:390-409). Bodies < 4 KB
(TOOL_RESULT_CAP). Defaults `HERE`-relative (`scripts/netloom/skills/*.md`),
project override in `.netloom-workflow/skills/*.md` (outside `SKIP_DIRS`). Hand-parse
frontmatter; pyyaml is installed but unlisted in requirements.

**comprehension (content plan):** a pre-fab skill must name 6-8 of 23 tools and
no edit tools; the two non-obvious facts (DRC flags default false,
`severity:"error"` hides courtyard warnings) have to be written because the
schema cannot enforce them. Truth-keeping is a test, not care (see brief §5).
Keep numbers only (35 µm per oz, ~1 A per 0.5 mm outer trace at 10 °C rise,
100 nF per power pin within ~2-3 mm, 10 µF per rail, 2 oz above ~2 A, JLCPCB
extended-part fee); cut filler the model already knows. Its strongest
objection: a markdown copy of `board_rules.DEFAULTS` would make the model
quote a rule the board does not have — shrink it to an authority pointer and
never state a clearance.
