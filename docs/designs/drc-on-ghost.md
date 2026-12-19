# DRC that can see staged edits (design)

Status: review-resolved + shipped (see 5b).

## 1. The Problem

The agent proposes edits as ghosts. Nothing is written until the human clicks
Apply. But `run.kicad_drc` / `run.kicad_erc` run `kicad-cli` against the file
**on disk**. Measured on `samples/rc_led`:

```
board as-is                                 0 error / 0 warning
stage model.pcb.add-track [[26,26],[36,26]] 0 error / 0 warning  <- blind
the same ghost applied in a temp copy       0 error / 1 warning  <- the truth
```

So the agent checks a board that no longer matches what it proposed, and every
"DRC is clean" it reports about its own work is unfounded. The Apply click is
doing the compile step that the tool should do.

## 2. Options

- **A. Apply, check, undo** on the real board. Rejected: an Apply writes a
  `.bak`, a ledger entry and changes the user's file — a check must not.
- **B. Check the in-memory model directly** (pcbnew via `pcb_edit.py`). It
  already loads the board and has a `dry()` mode, but it has no DRC entry
  point; adding one means reimplementing KiCad's rule engine or driving
  pcbnew's `DRC_ENGINE`. Too much for this defect.
- **C. Copy the design into a temp dir, replay the pending ghosts there, run
  the normal wrapper.** Chosen: ~40 lines, reuses `model_edit_apply` and
  `kicad_drc.py` unchanged, and the real project is never touched.

## 3. Design

### Argument

Both check tools gain one optional flag:

```json
{"pending_ghosts": true}
```

`run.kicad_drc {"pending_ghosts": true}` and the same for ERC. Default false —
checking what is on disk stays the default, because that is what a fab order
will contain.

### Sandbox

1. `tempfile.mkdtemp(prefix="eda-ghost-check-")` — **not** `/tmp`. Measured: the
   wrappers refuse inputs outside `NETLOOM_ROOTS`, and the macOS per-user `TMPDIR`
   is on that list while `/tmp` is not (`{"error": {"code": "usage", "message":
   "input is outside NETLOOM_ROOTS"}}`).
2. Copy the design set with the same basenames (`kicad-cli` matches them):
   `<stem>.kicad_pcb`, `<stem>.kicad_pro` (netclasses and severities live
   here — without it the copy is checked with default rules and the result
   lies), `<stem>.kicad_dru` if present, `<stem>.kicad_sch` and its companions
   only when parity is requested.
3. After the run, `netloom._MODEL_CACHE.pop()` every key under the sandbox:
   the model cache is keyed by realpath and never evicted, so a check per
   message would accumulate board-sized instances forever.
4. Replay every pending ghost whose `file` is that design, in queue order,
   through `netloom.model_edit_apply(sandbox, request)`. `.bak` and ledger
   entries land in the temp dir and die with it.
5. Run the existing wrapper (`kicad_drc.py` / `kicad_erc.py`) against the copy
   with the caller's other flags.
6. Delete the temp dir in a `finally`.

### Result

The normal payload plus:

```json
{"base": "staged", "included_ghosts": ["e3f20d70"], "skipped_ghosts": []}
```

`base` is `"staged"` when ghosts were replayed and `"disk"` otherwise.
`skipped_ghosts` lists entries whose `file` is not this design, so a caller can
tell "nothing to include" from "I included nothing that applied to you".

### Guards

- At most 20 ghosts replayed; more is a queue the human should clear first.
- One failing replay aborts the run with the ghost id and the wrapper's error —
  a half-applied board checked silently would be worse than no check.
- The 300 s wrapper timeout stands; the copy adds milliseconds.
- The real project is only read. A test asserts the board's sha256 is unchanged.

## 4. Non-goals

- Auto-applying ghosts, or writing a ledger entry from a check.
- Refilling zones inside the copy (stale fills in the copy are a known
  ceiling; `refill_zones: true` refills in memory there).
- Checking ghosts against a fab package or a BOM — both are file-level tools.
- Changing what Apply does.

## 5b. Review outcome (goldfish-drc-on-ghost/readiness.md, 3 blockers / 7 majors)

Every blocker was measured by the reviewer and changed the sandbox rules:

- **B1 phantom library errors in ERC.** Without `sym-lib-table`/`fp-lib-table`
  the copy reported 8 `lib_symbol_issues` + 4 `footprint_link_issues`
  (3/12 vs the true 3/0). The skeleton now copies both tables and
  `local-parts/`; `test_erc_in_the_sandbox_needs_no_library_tables` pins it.
- **B2 silent hierarchy loss.** A missing child sheet made ERC check only "/"
  (8/24 -> 3/12, exit code unchanged). The skeleton copies every `.kicad_sch`
  in the tree, so a partial hierarchy cannot be mistaken for a clean one.
- **B3 write-through.** A ghost with an absolute `file` would have been applied
  outside the sandbox. `_ghost_path_problem()` rejects absolute paths and `..`;
  `test_an_absolute_ghost_path_is_refused` pins it.
- **M1 stale ghosts as silent no-ops.** A ghost that changes nothing is now
  reported in `noop_ghosts` instead of being counted as applied.
- **M2 placement/timeout.** The sandbox lives inside the project
  (`tempfile.mkdtemp(dir=project_dir)`, prefix `.netloom-check-`), which is inside
  `NETLOOM_ROOTS` by construction and on the same volume; cleanup and the
  `_MODEL_CACHE` purge run in `finally`.
- **M3 mtime ambiguity.** `shutil.copy2` preserves mtimes, so the wrapper's
  newest-file pick selects the same design in the copy.
- **M4 undefined `rules:`.** Dropped in favour of `copied: [...]` — a fact, not
  a computed judgement.
- Nits: the 20-ghost cap applies to the matched set; the flag is a boolean.

## 5. Risks

- A ghost that names a file the sandbox did not copy fails at replay; the error
  must say which file, not just "apply failed".
- Measured on `samples/rc_led`: the `.kicad_pro` makes **no** difference to the
  counts (0/0 with and without) because that project carries no custom rules.
  kicad-cli resolves project settings by basename, so the copy takes
  `.kicad_pro`/`.kicad_dru` anyway — three small files — and reports
  `rules: "project" | "copy-missing"` so a mismatch is visible rather than
  assumed away. A `.kicad_dru` in a parent directory is still out of reach.
- Replay order matters for interacting edits; queue order is the same order the
  user would Apply.
- Zone fill state in the copy is whatever the source file had.

## 6. Acceptance

- Staging the track above and asking for `pending_ghosts` reports ≥1 more
  violation than the plain check, with `base: "staged"` and the ghost id.
- The project's `.kicad_pcb` sha256 is identical before and after.
- With no pending ghosts the counts equal the plain check and
  `included_ghosts` is empty.
- A ghost for another design appears in `skipped_ghosts`, not in `included`.
- A deliberately broken ghost (deleted file) returns `ok:false` naming it.
- Suite green; the flag is validated (boolean, DRC and ERC only).
