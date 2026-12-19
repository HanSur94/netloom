> Status: APPLIED - resolutions in docs/designs/agent-bom-import-drc.md 5c.
> B1/B2 reused the existing kicad_bom.py / kicad_drc.py, B3 refuses a
> filter that hides parity, B4 fixed in part_fetch.symbol_for_lcsc,
> M1-M10 applied as documented. Nits: refill numbers dropped from the
> spec (they did not reproduce), import holds the flock while fetching.

# Readiness review — `docs/designs/agent-bom-import-drc.md`

Persona: egm-implementation-readiness (REVIEW). Scope: whole document (101 lines,
3 slices). Method: read `scripts/netloom/agent_core.py`, `netloom.py`, `kicad_drc.py`,
`kicad_bom.py`, `view_parts.py`, `part_fetch.py`, `mcp_server.py`, tests; ran the
real commands on `samples/rc_led`, `samples/rc_led_zone` and on throwaway copies
in `/tmp`; imported C25804 and C57541 into a temp project with the interpreter that
runs `agent_core` (`~/anaconda3/bin/python3`).

Verdict: 4 blockers, 10 majors, 3 nits. The three slices are individually small, but
two of them ("what already exists") are premised on things the repo already has, and
the DRC slice as written puts the flags on the wrong command line.

---

## Blockers

### B1 [Blocker] S1 re-implements a BOM wrapper that already exists; the §2 table says the opposite
Affected: §2 table row "BOM" (line 20), §3 S1 (lines 29-40), §6 acceptance.

Evidence:
- `scripts/netloom/kicad_bom.py` is exactly that wrapper: `[kicad-cli, sch, export, bom,
  --output, --fields, ...]` (`kicad_bom.py:77-95`), `csv.reader` with `utf-8-sig`,
  `--join PARTS-INDEX.json` to add the LCSC column, `--group-by`, `--exclude-dnp`,
  `--json` returning `{csv_path, rows, columns}` (`kicad_bom.py:94-101`).
- It is already wired into the viewer: `netloom.py:2793` `build_bom()` runs it and
  parses the CSV for the status panel.
- `kicad-cli sch export bom` is only the bottom layer; the doc's "no wrapper needed"
  is false, and the spec therefore plans a second BOM code path (agent_core argv +
  CSV parsing) next to a tested one that also knows about `parts-index.json`.

Why it blocks: the change site and the whole S1 design decision rest on that row. As
written, an implementer writes a parallel wrapper, loses `--join`, and the two BOM
outputs diverge (`VIEWDIR/bom.csv` vs `bom/<stem>.csv`). The document also has no
alternatives section at all, while the two sibling designs do (`agent-activity.md` §3
"Options", `mcp-server.md` §2 "Options"); `feature-spec-standard.md` says a spec
"fails this standard" without one.

What must be pinned: call `kicad_bom.py` from `run.bom` (add `-o <project>/bom/<stem>.csv`,
read the CSV back for the capped rows), or state why a second path is worth it. Add a
short Options section covering at least: (a) `kicad_bom.py` vs raw kicad-cli,
(b) `kicad_drc.py` flags vs `build_run_argv` growth (B2), (c) `view_api_v1.refill_board`
(`view_api_v1.py:766-791`, `--save-board` + unconditional `.bak` + ledger barrier) as
the existing refill writer that the agent path deliberately does not use.

### B2 [Blocker] S3's change site is not kicad-cli; the flags must go through `kicad_drc.py` and `build_run_argv`
Affected: §3 S3 (lines 60-72), §6 acceptance "change the argv as documented".

Evidence:
- `agent_core._run_check` (`agent_core.py:701-714`) does not call kicad-cli. It calls
  `ev.build_run_argv(tool, project_dir, board=board)`, and for `drc` that returns
  `[sys.executable, <HERE>/kicad_drc.py, <board>, "--json"]` (`netloom.py:1634-1636`,
  `1694-1728`). Appending `--severity-error` / `--schematic-parity` in `_run_check`
  (the reading §3 invites) lands them on the *Python script* → argparse exit 2 →
  `{"ok": false, "exit": 2}`.
- `kicad_drc.py` already implements `--severity all|error|warning`,
  `--schematic-parity`, `--refill-zones`, `--all-track-errors`
  (`kicad_drc.py:26-31, 54-79`). S3 is plumbing, not new flags — §1's "no severity
  filter, no parity check, no zone refill" is true only of the agent tool, and §2's
  "verified: flags listed by --help" verifies the wrong layer.
- `exclusions` is missing from `SEVERITY_FLAG` (`kicad_drc.py:26-30`), so the doc's
  four-value enum cannot be satisfied without editing that file too.
- The run-tool schema is generated once for both DRC and ERC in a single loop
  (`agent_core.py:249-259`); new args must be DRC-only, which that loop cannot express
  as-is.

Why it blocks: implemented literally, the new args are silently rejected by the
wrapper and every DRC call with them returns `ok:false`.

What must be pinned: the exact signatures — `build_run_argv(tool, project_dir, board=None,
severity=None, schematic_parity=False, refill_zones=False)` with enum/bool validation
(its docstring calls itself a trust boundary, so no free text), `_run_check` forwarding
them, the per-tool schema branch in `tool_schemas`, and `SEVERITY_FLAG["exclusions"] =
"--severity-exclusions"` in `kicad_drc.py`.

### B3 [Blocker] `schematic_parity` reports "clean" when it did not run, and loses results under a severity filter
Affected: §3 S3 `schematic_parity` (line 66), §5 risk (lines 89-90).

Evidence (all exit code 0, JSON report written):
- Board without a `.kicad_sch` (`/tmp/nosch`, pcb+pro only):
  `kicad-cli pcb drc --format json --schematic-parity` prints
  `Failed to fetch schematic netlist for parity tests.` /
  `Schematic parity tests require a fully annotated schematic.` and writes
  `"schematic_parity": []`. There is no error, no non-zero exit, no "error blob".
- Same project *with* a schematic (`samples/rc_led`): 6 parity issues, all severity
  `warning`. Adding `--severity-error` (i.e. the doc's `severity:"error"` +
  `schematic_parity:true`): `included_severities=['error']`, `schematic_parity=[]` —
  6 → 0, and the tool would report parity clean.

Why it blocks: the doc's mitigation ("say so instead of returning a kicad-cli error
blob") addresses a failure mode that does not exist, while the two real ones are
silent false passes. Acceptance "changes the argv as documented" passes while the
result is wrong.

What must be pinned: pre-check a sibling `.kicad_sch` (and treat the
"Failed to fetch schematic netlist" text as an error), and decide the combination
rule — either reject `severity != all` together with `schematic_parity`, or always add
`--severity-warning` when parity is requested. Carry the report's `included_severities`
into the tool result so "clean" is auditable. Add the no-schematic project as a test.

### B4 [Blocker] S2's "the last symbol is the freshly fetched one" is false on re-import; the cache source is unpinned
Affected: §3 S2 hazards (lines 52-55), §6 acceptance "returns lib_id/footprint; second
call is a cache hit".

Evidence (live, temp project copy, anaconda python3):
1. `import_lcsc("C25804")` → `{"lib_id": "parts:0603WAF1002T5E", "footprint": "parts:R0603"}` — as §2 claims.
2. `import_lcsc("C57541")` → library order `['0603WAF1002T5E', 'XF2M-2015-1A']`.
3. `import_lcsc("C25804")` again → `{"lib_id": "parts:XF2M-2015-1A",
   "footprint": "parts:FPC-SMD_20P-P0.50_XF2M-2015-1A"}` — **the wrong part**.

Cause: `view_parts.import_lcsc` takes `symbols[-1]` (`view_parts.py:302-306`), but
easyeda2kicad *replaces an existing symbol in place* (`site-packages/easyeda2kicad/
kicad/export_kicad_symbol.py:92-125`), so a re-import does not move it to the end.
`parts-index.json` cannot stand in as written either: each entry's `symbols` and
`footprints` are snapshots of the **whole library** (`part_fetch.py:56-68, 84-92`), e.g.
the C57541 entry lists both `XF2M-2015-1A` and `R0603`.

Why it blocks: any implementation that derives `lib_id` from the live library (the
current behaviour the doc cites as verified) returns the wrong symbol for every part
imported before the newest one, and the acceptance test (fresh project, one part) will
not catch it. The doc never says where the cache read happens, and the same bug would
be inherited if the cache re-derives from the library.

What must be pinned: the cache lives in `import_lcsc` (the viewer's import path calls
the same function), keyed on the `C\d+` id; the cached `lib_id`/`footprint`/`model`
come from the entry's own `symbols[-1]` or, better, are written explicitly into the
entry by `part_fetch.py`. Add "import A, import B, re-import A" to acceptance.

---

## Majors

### M1 [Major] The default field list drops DNP, contradicting line 37
§3 S1 line 34 vs line 37. `kicad-cli sch export bom --help` (10.0.7) default is
`Reference,Value,Footprint,QUANTITY,DNP`; passing `--fields Reference,Value,Footprint,QUANTITY`
overrides it. Measured: `/tmp/x.csv` header
`"Refs","Value","Footprint","Qty"` (4 columns, no DNP) vs `/tmp/def.csv`
`"Refs","Value","Footprint","Qty","DNP"` (empty DNP column on rc_led). Pin: default
`Reference,Value,Footprint,QUANTITY,DNP`, and state that DNP is a generated field
accepted with or without `${}`.

### M2 [Major] `--labels` is not length-checked; row keys are unpinned
Measured: `--fields Reference,Value,Footprint,QUANTITY --labels Refs,Value,Qty` exits 0
and writes `"Refs","Value","Qty","QUANTITY"` — the third label lands on Footprint and
the fourth column falls back to the field name. No diagnostic. Meanwhile `--fields ...`
with no `--labels` gives `"Reference","Value","Footprint","QUANTITY"`. The doc never
says whether the returned rows are keyed `Refs` or `Reference`, and acceptance
("rows include R1,1k") cannot distinguish. Pin: either omit `--labels` (header = field
names) or generate labels 1:1 and reject a mismatch before spawning, and state the
row-dict keys.

### M3 [Major] `fields` validation is neither safe nor correct, and the stated reason is wrong
§3 S1 line 35. Measured: `--fields 'Reference,Value,Footprint,QUANTITY,foo bar'` exits
0 and writes a blank column — kicad-cli validates nothing, so a typo silently yields
empty data. The regex also rejects real KiCad fields (`Part Number`, `Manf#`). The
justification ("kicad-cli would otherwise interpolate arbitrary text into its own CSV")
is not a shell-injection story: `subprocess.run([...])` passes a list, so the only real
hazard is CSV column corruption. Pin: a permissive field rule (no comma, quote, newline
or control chars), plus a post-parse check that the header has `len(fields)` columns and
that requested generated fields are present; do not claim injection protection.

### M4 [Major] Three different LCSC regexes; the doc's one disagrees with the code it calls
Spec line 58: `C[0-9]{3,12}`. Code: `view_parts.LCSC_CODE = C\d{3,9}`
(`view_parts.py:40`), `netloom.PART_ID_RE = C\d{3,8}` (`netloom.py:1651`),
`part_fetch.py:113` `C\d+`. Measured: `import_lcsc("C1234567890")` (valid per the spec)
→ `PartsError 400 "lcsc must look like C7593"`. Pin: one regex (`LCSC_CODE`), the same
error text and code everywhere, and note it is checked before any subprocess
(that part of the doc is correct).

### M5 [Major] Import failures lose the cause; missing venv and network are not distinguishable in the doc's contract
Measured with `view_parts.import_lcsc`:
- nonexistent id `C999999999` → `PartsError 502 "easyeda2kicad failed for C999999999"`.
  `part_fetch.py:80-82` puts the stderr tail in the JSON error, but
  `view_parts.py:296-300` reads only `error.message` and throws the tail away.
- missing venv (`NETLOOM_PYTHON=/tmp/nope/bin/python`) → `PartsError 500
  "easyeda2kicad not found: /tmp/nope/bin/easyeda2kicad"` (not a traceback — good).
Pin: pass `code` + `stderr_tail` through as `{ok:false, error, detail}`, and keep the
missing-dependency case distinct (it is a user-fixable setup error, not a network
failure). Timeouts already nest correctly: 180 s inner (`part_fetch.py:78`), 240 s outer
(`view_parts.py:293`).

### M6 [Major] "What was touched" omits the two lib tables, and the MCP exception list goes stale
§3 S2 line 49-51 lists only `local-parts/*`. Measured diff of a temp project after one
import: `sym-lib-table` +1 `parts` entry, `fp-lib-table` +1 `parts` entry
(`part_fetch.py:34-53, 83`), plus `local-parts/{parts.kicad_sym,parts.pretty/<fp>.kicad_mod,
parts.3dshapes/<fp>.{step,wrl},parts-index.json}`. `part_fetch.py --json` reports only
`{project, part}` — no file list — so the tool must enumerate the touched paths itself.
Separately, `docs/designs/mcp-server.md:78-84` states `design.place-symbol` is "the one
tool an external harness can use to change the board without an Apply click"; adding a
second immediate-write tool (and the `import-part` → `place-symbol` chain) makes that
paragraph wrong. Pin: the exact six-path list in the result, and edit mcp-server.md §4b
in the same change.

### M7 [Major] Partial failure leaves files behind, and an empty footprint passes as success
`part_fetch.fetch` (`part_fetch.py:70-93`) runs easyeda2kicad, then checks only
`parts.kicad_sym` exists; `register()` runs after that, and the index is written last.
A failure after the symbol was written leaves a library file with no lib-table entry
(invisible to KiCad until a later successful import) and no index row. `import_lcsc`
rejects only an empty `symbols` list (`view_parts.py:303-304`); `_footprint_of` returns
`""` when the symbol has no `Footprint` property (`view_parts.py:350-358`) and the call
still returns `ok:true`. The doc's "everything `design.place-symbol` needs" is therefore
not guaranteed. Pin: verify symbol **and** footprint (and the lib-table entry) before
`ok:true`; on failure say which files were left on disk; state the behaviour for
`footprint == ""` (warn vs fail).

### M8 [Major] Whitelist and activity-label plumbing are unspecified — and DRC's label is already broken
`tests/test_agent_core.py:50-56` asserts the schema names are exactly
`MODEL_EDIT_OPS ∪ READONLY_TOOLS ∪ EXTRA_TOOLS`, so both tuples and `tool_schemas()`
must change together. `design.import-part` performs network I/O and writes library
files, so `READONLY_TOOLS` is a false label for it; the doc says "all three appear in
the whitelist test" without saying which tuple or that the schema needs a DRC-only
branch. On labels: `_LABELS` is keyed `run.drc`/`run.erc` (`agent_core.py:801-810`)
while the real names are `run.kicad_drc`/`run.kicad_erc`, so DRC today shows "working";
`tests/test_agent_activity.py:16` asserts the non-existent `run.drc`, enshrining the bug.
Pin: tuple placement for both new tools, `_LABELS` key form (`run.bom`,
`design.import-part`), and fix the DRC key plus its test. MCP needs nothing: `build()`
iterates `tool_schemas()` (`mcp_server.py:60-71`) — verified live, 21 tools listed and
they match the schema set.

### M9 [Major] "Same result shape" contradicts the promised `severity` and total count
`_run_check` returns `{ok, tool, exit, report}` (`agent_core.py:713-714`) and
`kicad_drc.py` returns `{violations, counts:{error,warning}, report_path}`
(`kicad_drc.py:96-101`); the report's `included_severities` is dropped. Under a filter
the counts are filtered by construction, so "the total violation count" costs a second
unfiltered kicad-cli run (inside the project flock, see N2) or is impossible. With
`severity:"exclusions"`, `counts.error/warning` are 0 and `kicad_drc.py` exits 0 even
when `violations` is non-empty. Pin: where `severity` goes (top level, echoed from the
argument *and* the report), drop the total-count promise or budget the second run, and
either count exclusions or refuse that mode.

### M10 [Major] `bom/` is not ignored by git
`.gitignore` ignores `renders/`, `netlists/`, `fab/` — not `bom/`. `run.bom` on
`samples/rc_led` writes `samples/rc_led/bom/rc_led.csv`, which appears untracked in the
repo's own sample project (`samples/**/.eda*` does not match it). Pin: add `bom/` to
`.gitignore` in the same change (or write under `renders/`).

---

## Nits

### N1 [Nit] The refill measurement does not reproduce on any board in the repo
§3 S3 line 68-69. Measured: `--refill-zones` alone on a copy of
`samples/rc_led_zone/rc_led_zone.kicad_pcb` (30062 B, 1043 lines, has zones) leaves the
sha256 unchanged; `--refill-zones --save-board` also leaves both sample boards
byte-identical. No board here is 2473 lines / 29.5 kB (`rc_led` 880/17302,
`rc_led_zone` 1043/30062, `demos/live-demo` 2122/41650). The conclusion (never pass
`--save-board`; refill otherwise in memory only) is verified and correct — just cite a
reproducible case or drop the numbers.

### N2 [Nit] The import runs inside the blocking project lock for up to 180 s
`execute_tool` wraps every call in `_project_lock` (`agent_core.py:356-375, 389-390`);
`part_fetch` allows 180 s. An import therefore blocks the viewer's board writes for the
duration, and the doc says nothing. Pin: acceptable, or download outside the lock and
take it only for the register/index write.

### N3 [Nit] The result payload is bigger than the four keys the doc promises
`import_lcsc` also returns `symbols` and `footprints` for the whole library
(`view_parts.py:309-311`) — up to every part ever imported. Under MCP that is bounded
only by the 200 kB `RESULT_CAP` (`mcp_server.py:38`). Pin: return exactly
`{lcsc, lib_id, footprint, model, files}` (or keep the arrays, and say why).

---

## Claims I checked that do hold

| doc claim | measured |
|---|---|
| `kicad-cli sch export bom --fields … --labels …` works for rc_led | rc=0, 4 rows + header, `R1,1k` present, `D1` present; every field quoted with `"`, `,` delimiter, LF, no BOM |
| `C25804` → `parts:0603WAF1002T5E` / `parts:R0603` / `${KIPRJMOD}/local-parts/parts.3dshapes/R0603.wrl` | exact match, 1.6 s, run under `~/anaconda3/bin/python3` (part_fetch finds `~/.venvs/eda/bin/easyeda2kicad`) |
| refill without `--save-board` is ephemeral | zone board copy byte-identical, no `.bak` |
| `--labels`/`--fields` are the only BOM knobs needed | labels are optional; omitting them yields field names as the header |
| MCP `tools/list` picks new tools up automatically | `mcp_server.build()` enumerates `tool_schemas()`; live listing returned 21 tools identical to the schema set |
| `_resolve_file` covers the new `file` arg | `agent_core.py:423-427` → `netloom._model_file` (`netloom.py:1840-1856`) rejects absolute/`~`/`..`/drive/control-char paths; `lcsc` and `fields` reach argv as list items, so there is no shell-injection surface |
