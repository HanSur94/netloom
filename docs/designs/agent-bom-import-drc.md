# Agent tools: BOM, LCSC import, richer DRC (design)

Status: review-resolved + shipped (S1-S3).

## 1. The Problem

Three gaps against the other EDA MCP server (`~/tools/eda_mcp`), all of which
the repo can already do but the agent cannot reach:

1. No BOM. You cannot order what you cannot list.
2. No part import. `design.search-parts` finds an LCSC id, and then the agent
   is stuck: it cannot turn that id into a symbol/footprint it can place.
3. `run.kicad_drc` exposes none of kicad-cli's useful flags: no severity
   filter, no schematic/PCB parity check, no zone refill before checking.

## 2. What already exists (measured, not assumed)

| need | existing code | verified |
|---|---|---|
| BOM | `kicad-cli sch export bom --fields … --labels …` | flags listed by `--help`; no wrapper needed |
| import | `view_parts.import_lcsc(code, root)` -> `part_fetch.py` -> easyeda2kicad | live: `C25804` -> `parts:0603WAF1002T5E`, `parts:R0603`, `${KIPRJMOD}/local-parts/parts.3dshapes/R0603.wrl` |
| DRC flags | `kicad-cli pcb drc --severity-* --schematic-parity --refill-zones` | flags listed by `--help` |

So this is three thin wrappers, not three features. The design work is in the
hazards, not the plumbing.

## 3. Slices

### S1 `run.bom`

`run.bom {file?, fields?}` -> `bom/<stem>.csv` in the project, plus the parsed
rows (capped) so the agent can answer "what do I need for R1".

- Default fields `Reference,Value,Footprint,QUANTITY`; `fields` is an ordered
  list, validated against `^[A-Za-z_][A-Za-z0-9_]*$` and capped at 12 entries
  (kicad-cli would otherwise interpolate arbitrary text into its own CSV).
- `DNP` is exported by default by kicad-cli; keep it, it matters for ordering.
- Return `{path, rows, count, bytes}`; rows capped at 200, with `count` telling
  the truth about the rest.
- No variants, no presets, no sorting: YAGNI until someone asks.

### S2 `design.import-part`

`design.import-part {lcsc}` -> resolves via `view_parts.import_lcsc`, returns
`{lcsc, lib_id, footprint, model}` — everything `design.place-symbol` needs.

Hazards this must handle, because they are real:

- **It writes immediately into `local-parts/`** (parts.kicad_sym, parts.pretty,
  parts.3dshapes, parts-index.json). Library files are not the board, so the
  ghost queue does not apply. The result must say exactly what was touched.
- **Re-import appends**: easyeda2kicad adds to the symbol library and the "last
  symbol" is the freshly fetched one. Importing the same part twice must not
  break the project: check `parts-index.json` first and, when the id is already
  there, return the cached entry without touching the network.
- **Network**: JLC/EasyEDA can be slow or down. The wrapper needs a timeout and
  must report a clear failure (`PartsError` -> `ok:false`), never a traceback.
- LCSC ids are validated as `C[0-9]{3,12}` before any subprocess.

### S3 richer `run.kicad_drc`

Add optional args to the existing tool (same name, same result shape):

- `severity`: `error|warning|all|exclusions` (default `all`, which is today's
  behaviour: no severity flag).
- `schematic_parity`: bool -> `--schematic-parity`.
- `refill_zones`: bool -> `--refill-zones` — refill **in memory for the check
  only**. Never pass `--save-board`: the measured refill rewrites the whole
  board (17.6 kB -> 29.5 kB, 2 421 of 2 473 lines reordered) and has no inverse.
  A comment says so, and a test asserts the flag is absent from the argv.
- `kicad-cli` returns non-zero for violations; the existing `_run_check` already
  parses the JSON report instead of trusting the exit code — keep that.

## 4. Non-goals

- Installing or vendoring easyeda2kicad; `part_fetch.py` already owns that.
- BOM variants/presets, price/stock enrichment (that is `design.search-parts`).
- DRC fixing, waiver files, `--save-board` anything.
- Footprint→3D rendering of imported parts.

## 5. Risks

- `local-parts/` writes are outside the ghost policy: an external MCP client can
  grow the project's libraries. Acceptable (library files are additive and
  git-tracked), but the result must name the files.
- A DRC severity filter can hide violations: the result must always report
  `severity` and the total violation count, so "0 errors" cannot be mistaken for
  "clean".
- `--schematic-parity` needs both files; when the project has no schematic the
  tool must say so instead of returning a kicad-cli error blob.

## 5c. What the review changed (goldfish-agent-bom-import-drc/readiness.md)

4 blockers / 10 majors / 3 nits. The ones that changed the design:

- **B1/B2 — the wrappers already existed.** `kicad_bom.py` (with `--fields`,
  `--join` for the LCSC column) and `kicad_drc.py` (with `--severity`,
  `--schematic-parity`, `--refill-zones`) were already in the repo. S1/S3 are
  therefore argument plumbing, not new wrappers: `run.bom` calls `kicad_bom.py`,
  `run.kicad_drc` forwards to `kicad_drc.py`. `exclusions` was missing from
  `SEVERITY_FLAG` and was added there.
- **B3 — parity is invisible under a severity filter.** Measured: parity issues
  are warnings, so `--severity-error` turns 6 findings into 0 with exit 0. The
  tool now refuses `schematic_parity` with `severity != all`, and the wrapper
  refuses parity when no `.kicad_sch` sits next to the board (kicad-cli answers
  `[]` + exit 0 there, which reads as "clean").
- **B4 — `symbols[-1]` returned the wrong part.** Reproduced: C25804 -> C57541
  -> C25804 came back as the C57541 symbol, because the index stores
  whole-library snapshots. Root fix in `part_fetch.py`: the fetched symbol is
  now pinned by its own `(property "LCSC Part" "C25804")`, with
  `symbol_for_lcsc()`/`footprint_for_symbol()`. Re-import is also a cache hit
  via `view_parts.cached_part()` (0.6 s -> 0.0 s, no second fetch).
- **M1/M2 — labels.** `kicad_bom.py` has no `--labels`; kicad-cli reuses the
  field names as the header, so a typo cannot shift columns. A field that only
  produced blank cells is reported as `empty_columns` instead of failing the
  call (DNP is legitimately empty on some boards).
- **M4 — one LCSC rule**: the tool now uses view_parts' `C\d{3,9}` instead of
  its own `{3,12}`.
- **M5/M6/M7 — honesty about what import touches**: `sym-lib-table`,
  `fp-lib-table`, `local-parts/*` are named in the result; an empty footprint
  comes back as `warning`, not a silent `ok`.
- **M8/M9/M10**: `run.bom`/`design.import-part` in `EXTRA_TOOLS`; `_LABELS` keys
  fixed to `run.kicad_drc`/`run.kicad_erc` (`run.drc` never matched a tool, and
  tests/test_agent_activity.py had enshrined the typo); `bom/` gitignored.
- **Found while implementing (not in the review)**: `_run_check` ran the wrapper
  with `cwd=project_dir` while `build_run_argv` resolves paths against the
  caller's cwd, so every DRC/ERC call outside the project directory failed with
  exit 2. Paths are absolutised now.

## 6. Acceptance

- `run.bom` on `samples/rc_led` writes a CSV whose rows include `R1,1k` and
  `D1`; `fields` is validated; the count is honest above the row cap.
- `design.import-part {"lcsc": "C25804"}` returns `lib_id`/`footprint`; a second
  call is a cache hit (no second fetch); a bad id fails before any subprocess.
- `run.kicad_drc {"severity": "error"}` and `{"schematic_parity": true}` change
  the argv as documented; `refill_zones` never emits `--save-board`.
- All three appear in the whitelist test, the MCP `tools/list`, and the activity
  labels; suite stays green.
