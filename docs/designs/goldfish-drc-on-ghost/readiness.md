> Status: APPLIED - resolutions in docs/designs/drc-on-ghost.md 5b.
> B1/B2/B3 changed the sandbox skeleton and the ghost path guard;
> M1-M4 folded into the result shape and the cleanup path; nits applied.

# Implementation Readiness Goldfish — DRC/ERC on staged ghosts, Mode REVIEW

Read cold: `docs/designs/drc-on-ghost.md` (119 lines, sha256 `13ac45af874e…d144d7`,
mtime 2026-10-29 10:01 — the file changed once mid-review; every finding below is
against this hash). Verified against the live tree at HEAD `d7a6246` and the installed
oracle (`kicad-cli` 10.0.7, `/opt/homebrew/bin/kicad-cli`). Scratch experiments ran in
`$TMPDIR`; no repo file was written.

Baseline: `pytest -q tests/test_agent_bom_import_drc.py tests/test_agent_core.py
tests/test_run_tools.py` → 33 passed.

## Verdict

The mechanism is sound and the premise reproduces exactly: replaying the design's
`add-track [[26,26],[36,26]]` ghost in a temp copy yields `0 error / 1 warning`
(`track_dangling`), while the on-disk check yields `0/0`, and the real board's sha256
is unchanged. `.bak` and the undo ledger do land in the sandbox
(`.netloom-workflow/edit-undo.jsonl` + `rc_led.kicad_pcb.bak` appeared there; every file in
`samples/rc_led` hashed identically before and after).

It is not implementable as written. The copy list in §3 is a DRC copy list; ERC on the
same copy reports **twelve violations that do not exist** because two library tables are
missing, and a hierarchical schematic silently loses its child sheets with no error at
all — the exact "the check lies" failure the feature exists to remove. A stored ghost
with an absolute `file` writes through the sandbox into the real project, contradicting
the design's central safety claim. Those three are blockers.

## Blockers

### [Blocker] 1. The ERC sandbox is missing `sym-lib-table`/`fp-lib-table` — the copy reports 12 phantom violations
- **Evidence:** `samples/broken` copied as `erc_fail.kicad_sch` + `.kicad_pro` and run
  through `kicad_erc.py`: `{'error': 3, 'warning': 12}` with `lib_symbol_issues` ×8 and
  `footprint_link_issues` ×4. Adding `sym-lib-table` → 3/4. Adding `fp-lib-table` → 3/8.
  Adding **both** → `3/0`, byte-identical to the in-place run. The copy list is
  `docs/designs/drc-on-ghost.md:53-57` (pcb, pro, dru, sch); both tables are absent.
- **Why it blocks:** acceptance `:115-116` ("With no pending ghosts the counts equal the
  plain check") fails for every project that keeps lib tables — i.e. every KiCad project.
  The feature would make ERC report a pile of fake library errors on every message.
- **What must be pinned:** copy `sym-lib-table` and `fp-lib-table` verbatim into the
  sandbox root, and copy `local-parts/` when a table entry resolves to
  `${KIPRJMOD}/…` (`part_fetch.py:29-33` writes exactly that for imported parts, so
  tables alone are not enough). Add the ERC "no ghosts → identical counts" case; the
  existing suite has no ERC parity test at all. DRC does **not** need any of this
  (measured: `*.kicad_pcb` alone == whole set for `rc_led` and `broken/drc_fail`).

### [Blocker] 2. ERC hierarchy: a missing child sheet is dropped silently, not reported
- **Evidence:** built a two-sheet fixture (root + `(sheet … (property "Sheetfile"
  "child.kicad_sch"))`). With the child present: `8 error / 24 warning`, sheet paths
  `['/', '/Child/']`. Delete the child file and rerun: `3 error / 12 warning`, only `/`,
  **no error message, exit code still 5**. `kicad-cli` does not complain about the
  missing sheet.
- **Why it blocks:** §3 step 2 copies "`<stem>.kicad_sch` and its companions only when
  parity is requested" — parity is a DRC flag. For ERC the sibling sheets are always
  required, and dropping them does not fail loudly; it reports a plausible subset of the
  real violations. That is worse than the current blind check, because the result now
  claims `base: "staged"`.
- **What must be pinned:** copy the schematic tree recursively by following the root's
  `(sheet … "Sheetfile" …)` properties (all sheets, same relative paths), for ERC always
  and for DRC when `schematic_parity` is on (`kicad_drc.py:69-75` refuses parity without
  a `.kicad_sch` next to the board). Add a fixture with ≥2 sheets; there is none in
  `samples/` today (each sample dir has exactly one `.kicad_sch`).

### [Blocker] 3. A ghost whose `file` is absolute writes into the real project
- **Evidence:** `model_edit_apply` does `path = os.path.join(project_dir,
  request["file"])` (`netloom.py:2012`). `os.path.join` discards the sandbox for an
  absolute path. Demonstrated against a stand-in project: replay of
  `{"file": "/…/victim/rc_led.kicad_pcb", "op":"add-track", …}` returned `{'seq': 1}` and
  the victim board's sha changed. `read_ghosts` returns raw JSON from
  `.netloom-ghosts.json` (`netloom.py:2131-2134`) with no re-validation; the only
  project-relative guard, `_model_file` (`netloom.py:1840-1853`), runs on *create*, not
  on *replay*.
- **Why it blocks:** §Guards `:86` and acceptance `:114` assert the real project is only
  read. A hand-edited queue — or any future/older writer of `.netloom-ghosts.json` — silently
  voids that. The whole feature is sold on "the real project is never touched".
- **What must be pinned:** re-validate each entry with `ev.model_edit_request(entry)`
  before replay (rejects absolute, `~`, `..`, wrong extension) **and** assert
  `os.path.commonpath([real_sandbox, realpath(join)]) == real_sandbox`. Test with a
  hand-written absolute entry asserting the project sha is unchanged.

## Majors

### [Major] 4. Design files in a subdirectory: the replay target does not exist
- **Evidence:** the queue stores the project-relative name, which may be
  `boards/rc_led.kicad_pcb` (`find_boards` / `model_edit_default` produce those,
  `netloom.py:363-378`, `1936-1954`; `project_board` accepts them, `netloom.py:2202-2216`).
  Replaying `{"file": "boards/rc_led.kicad_pcb"}` against a sandbox built from basenames
  raised `ValueError: cannot read design file: …/eda-ghost-check-…/boards/rc_led.kicad_pcb`.
- **Why it blocks:** "copy with the same basenames" (`:53`) flattens the layout, so a
  multi-board project with a subdirectory board can never include its own ghosts. It also
  breaks the `.kicad_pro` lookup: kicad-cli only reads a pro **next to the board with the
  board's stem** (measured: `boards/x.kicad_pcb` + `boards/x.kicad_pro` → rules applied;
  same pro at the project root → ignored, 0 violations instead of 11).
- **What must be pinned:** the copy preserves the design's relative directory
  (`shutil.copytree(project, sandbox, dirs_exist_ok=True, ignore=…)` or an explicit
  mkdir of `dirname(file)`), and the replay passes the same relative name it read. One
  test with a board under `boards/`.

### [Major] 5. Stale ghosts replay as silent no-ops; the abort guard never fires
- **Evidence:** against a fresh sandbox copy — delete a real segment → `{'seq': 1}`;
  delete the same uuid again → `{'seq': 2, 'ghost': {'added': [], 'removed': [],
  'changed': []}}`; `move-track-endpoint` on the deleted segment → `{'seq': 3, 'ghost':
  {'added': [], 'removed': [], 'changed': []}}`; delete a uuid that never existed →
  `{'seq': 4}`, same empty diff. No exception in any case. (`move-items` on the deleted
  segment *does* raise `ValueError: not a movable item` — the ops are inconsistent.)
- **Why it matters:** §Guards `:83-84` assumes "one failing replay aborts the run", so a
  stale queue is assumed impossible. It is not: ghosts are created against the model at
  time T, applied to a copy at T+n after other edits landed. The result will list the
  ghost in `included_ghosts` while the board never changed — the same class of
  unfounded "clean" the design is fixing.
- **What must be pinned:** after each replay, require a non-empty `ghost` diff (or record
  the ghost in a new `ignored_ghosts`/`noop_ghosts` list); decide and write down whether
  an empty diff aborts or continues. Note `move-items` *does* raise (`not a movable
  item`), so the ops are inconsistent — pin per-op behaviour rather than "one failing
  replay".

### [Major] 6. `mkdtemp` is outside `NETLOOM_ROOTS` whenever the user sets `NETLOOM_ROOTS`
- **Evidence:** `common.eda_roots()` uses `[~/Projects, ~/Documents, tempfile.gettempdir()]`
  **only when `NETLOOM_ROOTS` is unset** (`common.py:151-155`); `resolve_input` hard-fails
  outside them (`common.py:158-173`). Ran the wrapper on a `$TMPDIR` sandbox with
  `NETLOOM_ROOTS=$HOME/Documents`: `exit 2`, `input is outside NETLOOM_ROOTS
  (~/Documents)`. `:49-52` justifies mkdtemp by the default list, which is
  not the list a user with a custom `NETLOOM_ROOTS` has — and the repo's own e2e harness sets
  it (`web/e2e/serve.py:35`, `tests/test_kicad_routing.py:24`).
- **Why it matters:** the feature dies with a usage error for anyone who pinned
  `NETLOOM_ROOTS`, which is the documented way to widen the roots.
- **What must be pinned:** pass the sandbox root to the child env, precedent at
  `spice_run.py:509-510`: `env = dict(os.environ, NETLOOM_ROOTS=sandbox + ":" +
  os.environ.get("NETLOOM_ROOTS",""))`. One test with `NETLOOM_ROOTS` set to a single unrelated
  root.

### [Major] 7. Concurrent Apply from the viewer is not serialised — the check can report a stale queue
- **Evidence:** `_project_lock` (`.netloom.lock`, flock) is taken only in
  `agent_core.execute_tool` (`agent_core.py:421-423`); `grep -n flock scripts/netloom/netloom.py`
  → nothing. The viewer's Apply path `ghost_resolve` **pops the entry first, then writes**
  (`netloom.py:2179-2185`), so a check that copied the board before the pop and reads
  the queue after it sees no ghost: it reports `base: "disk"`, `included_ghosts: []`, and
  misses the edit that is already on disk.
- **Why it matters:** the answer is wrong in the most confusing direction (claims disk
  parity while the disk just changed), and the MCP path already holds the lock so the
  bug only shows up with the GUI open — the common case.
- **What must be pinned:** read the queue and copy the design set under one lock, and
  either take the same flock in `handle_agent_ghost`/`ghost_resolve` or document that the
  snapshot may be one Apply behind and expose it (e.g. `queue_hash`). "Queue order is the
  same order the user would Apply" (`:106-107`) is only true if Apply cannot interleave.

### [Major] 8. Inside the sandbox the check re-picks the file by mtime — and ERC ignores `board`
- **Evidence:** `build_run_argv` picks `newest_file(project_dir, pattern)`, a **flat**
  glob with `max(mtime)` (`netloom.py:345-349`, `1721`); `board` is only honoured for
  `pattern == "*.kicad_pcb"` (`:1718-1719`), so `run.kicad_erc {"board": …}` is silently
  ignored today. Once the sandbox holds a recursive schematic copy, `newest_file` can
  return a child sheet, and for DRC a `boards/x.kicad_pcb` copy is invisible to the flat
  glob → `ValueError: no design file for drc`.
- **Why it matters:** the checked file is chosen by mtime in a directory the new code
  populated, not by the file the caller asked about. Silent wrong-file checks are exactly
  what this feature is supposed to eliminate.
- **What must be pinned:** build the sandbox argv from the explicit copied path (pass the
  sandbox dir plus the known relative name; do not rely on `newest_file`), and state that
  ERC's `board` argument stays ignored. Keep `build_run_argv`'s signature unchanged —
  its first parameter is already the directory to search.

### [Major] 9. Replay is outside the 300 s timeout and inside the project flock
- **Evidence:** `AGENT_RUN_TIMEOUT` wraps only `subprocess.run` (`agent_core.py:835`);
  the replay loop calls `model_edit_apply` with no budget, and every call parses,
  mutates and re-serialises the whole board. Measured on `rc_led_zone` (30 KB): 20
  replays = 37 ms total (1.8 ms each), so ~1–2 s per replay on a multi-MB board and tens
  of seconds for 20 — un-timed, while holding `.netloom.lock` (the code's own
  `ponytail:` note at `:394-395` already flags a 300 s check blocking the writer).
- **Why it matters:** `:85` says "the copy adds milliseconds", which is true of the copy
  and false of the replay; the cap of 20 is the only bound.
- **What must be pinned:** state the worst-case cost and add a wall-clock budget for the
  replay (or lower the cap for large boards), and say in the doc that lock is held across
  copy + replay + check.

### [Major] 10. `rules: "project" | "copy-missing"` is not defined and cannot be computed as described
- **Evidence:** §Risks `:104-105` introduces the field with two values and no third. But
  kicad-cli resolves a pro by **board stem in the board's directory** (measured: renaming
  board+pro together applies the rules; a differently named pro is ignored; a pro in the
  parent is ignored). So a project whose `.kicad_pro` has a different stem than the board
  loads no project rules **on disk either** — reporting `copy-missing` there would be a
  false alarm, and a project with no pro at all has no "missing" state.
- **Why it matters:** the field is the only visible guard against the copy being checked
  with default rules; undefined semantics means the implementer invents them.
- **What must be pinned:** define the value set (`"project"` = the copy loaded the same
  pro/dru the on-disk board would load; `"default"` = neither copy nor disk has one;
  `"copy-missing"` = disk had one and the copy does not) and how it is decided (compare
  the candidate file set, not "did we copy something").

## Nits

### [Nit] 11. "The `.kicad_pro` makes no difference" is false; only that sample says so
- **Evidence:** `:100-102`. With `Default` clearance raised to 1.5 mm in a copy of
  `rc_led.kicad_pro`: copy **with** pro → `11 error`; copy **without** → `0 error, 0
  warning`. With `track_dangling: "ignore"` in the pro, the staged board reports `0/0`
  instead of `0/1` — i.e. the very warning this feature was specified from is a pro
  severity. `rc_led` only looks insensitive because its rules equal the defaults.
- **What must be pinned:** keep the copy (it is required) but replace the rationale with
  a measurement that actually exercises a non-default rule, otherwise a reviewer will
  delete the step as dead weight.

### [Nit] 12. `pending_ghosts` boolean validation is unspecified
- **Evidence:** neither existing flag is type-checked — `_run_check` uses
  `arguments.get("schematic_parity")` / `refill_zones` truthiness (`agent_core.py:818,
  833-834`), so `"pending_ghosts": "false"` would turn the feature **on**. Acceptance
  `:119` says "the flag is validated (boolean, …)" but nothing in the codebase does that.
- **What must be pinned:** an `isinstance(value, bool)` guard with `ValueError` (and a
  test), or the acceptance line changed to "truthy".

### [Nit] 13. The 20-ghost cap is described against the queue, not against the matched set
- **Evidence:** `:82`. The queue is per project (`GHOST_CAP = 100`, `netloom.py:2036`,
  `read_ghosts(project_dir)`), so 21 ghosts spread over three boards would refuse a DRC
  on a board with two. Also unspecified: the error shape (raise → `{"ok": false, …}`) and
  whether the cap is checked before the copy.
- **What must be pinned:** cap counts entries whose `file` resolves to the checked design;
  check it before `mkdtemp`; error names the count.

### [Nit] 14. The new props block will copy an existing schema lie: ERC severity
- **Evidence:** the run-tool props advertise `severity: all|error|warning|exclusions` for
  both tools (`agent_core.py:276-277`), but `_run_check` rejects anything but `all` for
  ERC (`:816-817`) and `kicad_erc.py:24-28` has no `exclusions` flag at all.
- **What must be pinned:** either filter `_SEVERITIES` per tool in `tool_schemas`, or add
  one line to the design saying the ERC severity enum is knowingly wrong and out of scope.

### [Nit] 15. The abort message must lead with the ghost id
- **Evidence:** `model_edit_apply`'s failure text names the path, not the ghost
  (`cannot read design file: …`), and `_tool_error` truncates to 200 chars
  (`agent_core.py:386-387`). `:83-84` requires "the ghost id and the wrapper's error".
- **What must be pinned:** `raise ValueError("%s: %s" % (ghost_id, exc))` at the replay
  call site (id first, path second).

### [Nit] 16. An unreadable queue reads as "nothing staged"
- **Evidence:** `read_ghosts` swallows `OSError`/`ValueError` and returns `[]`
  (`netloom.py:2131-2134`), so a corrupt `.netloom-ghosts.json` produces `base: "disk"`,
  `included_ghosts: []` — indistinguishable from a genuinely empty queue.
- **What must be pinned:** when `pending_ghosts` is true, distinguish "queue unreadable"
  (say so in the payload) from "queue empty".

### [Nit] 17. Cache cleanup must be in the `finally`, and cover the failure path
- **Evidence:** `:58-60` says pop after the run. `_MODEL_CACHE` is keyed by realpath and
  never evicted (`netloom.py:1911, 1921-1933`); if the replay aborts (§Guards) the pop
  is skipped and every failed check leaves a board-sized model in the process for the
  life of the MCP server.
- **What must be pinned:** pop in the same `finally` that removes the directory.

### [Nit] 18. Refuse `undo`/`redo` ghosts defensively
- **Evidence:** the agent cannot create them (`NO_HISTORY_OPS`, `agent_core.py:60, 89`),
  but `model_edit_apply` accepts them (`netloom.py:2015-2018`) and would run `undo()`
  against the *sandbox's* fresh ledger, returning `{"undone": false}` — an "included"
  ghost that did nothing.
- **What must be pinned:** one guard that aborts (or skips) `undo`/`redo` entries.

## Plumbing summary (where the flag has to go)

- **Schema:** `agent_core.py:273-293` — the `for name in sorted(RUN_TOOL_MAP)` props loop;
  `additionalProperties: False` means an unlisted key is invisible to the model. Add it
  for both tools (not inside the `if name == "run.kicad_drc"` block).
- **Dispatch:** `_dispatch` (`:453`) needs no change; it forwards `arguments` whole.
- **Check:** `_run_check` (`:810-855`) — branch before `build_run_argv`; build the argv
  against the sandbox and run with `cwd=sandbox` (`:823-836`). Keep `build_run_argv`'s
  signature; its first argument is already the directory.
- **Lock:** `execute_tool` (`:421-423`) already holds the project flock across the whole
  call, so copy + replay + check are serialised against *agent* writers only (see Major 7).
- **Cap/timeout:** the 20-ghost refusal belongs in `agent_core._run_check` (feature
  policy, DRC/ERC only); the replay wall-clock budget belongs next to it. `GHOST_CAP`
  (`netloom.py:2036`) is a queue-retention constant and must not be reused.

## Tests

- Nothing breaks for an additive property plus a branch: `test_tool_names_are_the_whitelist`
  (`tests/test_agent_core.py:49-56`) asserts names only, and no test pins the run-tools'
  property set (33 passed today).
- `tests/test_run_tools.py:15-60` calls `ev.build_run_argv(tool, dir)` positionally and
  asserts argv indices (`a[1]`, `a[2]`, `f[-2:]`, `p[4:6]`) — inserting a parameter or
  changing argv shape breaks it. Another reason to pass the sandbox as `project_dir`.
- New cases belong in `tests/test_agent_bom_import_drc.py`; the sha256-unchanged pattern
  already exists at `:95-101` (`test_refill_zones_never_rewrites_the_board`). Missing
  coverage the design needs: ERC parity (none exists), a two-sheet fixture (none exists),
  a subdirectory board, and an absolute-path ghost.
