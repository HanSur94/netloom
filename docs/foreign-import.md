# Foreign-design import

`scripts/netloom/foreign_import.py` turns an EAGLE, Altium or EasyEDA design
into a KiCad project directory `<name>-kicad/` next to the source, using only
KiCad's own importers. This page records which headless path works; the code
follows it.

**Finding made with KiCad 10.0.7** (`kicad-cli version`, macOS app bundle,
bundled python with `pcbnew`).

## Which path works

| Format | Board | Schematic |
|---|---|---|
| EAGLE (`.brd`, `.sch`) | **kicad-cli** `pcb import --format eagle` (verified with `samples/eagle`). pcbnew `PCB_IO_MGR.Load(EAGLE)` also works (verified). | **not supported**: no headless importer |
| Altium (`.PcbDoc`, `.SchDoc`) | **kicad-cli** `pcb import --format altium`. Reaches the importer; a real `.PcbDoc` could not be checked here (no freely licensed sample), a bogus one is rejected with "Wrong file format". | **not supported** |
| EasyEDA Std (exported `.json`) | **kicad-cli** `pcb import` (format auto-detected from content; verified with a minimal PCB export). | **not supported** |
| EasyEDA Pro (`.epro` / `.epro2` project export) | **kicad-cli** `pcb import` (auto-detected as "EasyEDA / JLCEDA Pro"; reaches the importer, a real archive was not available). | **not supported** |
| EasyEDA Pro single-document `.json` | not supported (kicad-cli finds no plugin) | not supported |

Why schematics are unsupported: `kicad-cli sch` has only `erc`, `export` and
`upgrade` in 10.0.7 and no `import`. `kicad-cli pcb import` given an EAGLE
`.sch` exits 0 but writes nothing ("no plugin for file type"), `sch upgrade` /
`sch export` refuse to load it, and the bundled python has no schematic API
(pcbnew only). Boards are imported; a schematic that is present is listed in
the report as `skipped`. A lone schematic file fails with the error code
`unsupported_type` ("not supported for import") and creates nothing.
The importer probes `kicad-cli sch --help` and will use `sch import` as soon as
a kicad-cli lists it (same flags as `pcb import`; not exercised yet).

`pcbnew` is the board fallback for a kicad-cli without `pcb import` (KiCad
before 10): `PCB_IO_MGR.Load` / `PCB_IO_MGR.Save` run under KiCad's python.
(`pcbnew.SaveBoard` aborts the interpreter after writing the file in
10.0.7; `PCB_IO_MGR.Save` does not.)

## Input detection

By extension and content, never by name alone: `.brd` / `.sch` with `<eagle`
in the first 4 KB are EAGLE; a KiCad legacy `.sch` (`EESchema Schematic File
Version`) and any `.pro` are KiCad 5; any other `.sch` is unsupported. `.PcbDoc` / `.SchDoc` are Altium. A `.json` is
EasyEDA Std when it has `docType` (3 = board, 1 = schematic) plus
`editorVersion`/`shape`, EasyEDA Pro when it starts with `["DOCTYPE","PCB"|"SCH"`;
any other `.json` is unsupported.

## KiCad 5 projects

A `.pro` (or the legacy `.sch` starting with `EESchema Schematic File Version`)
is not imported but **upgraded**; companions are found by the stem in the same
folder: `<name>.sch` (plus hierarchical sub-sheets it names), `<name>.kicad_pcb`,
`<name>-cache.lib`, `<name>-rescue.lib` and `<name>*.mod`. In the scratch
directory, on copies:

- board: `kicad-cli pcb upgrade --force`; a failure is `converter_failed`.
- libraries: `part_archive.convert_legacy` (`.lib` to `.converted.kicad_sym`,
  `.mod` to a `<lib>.pretty` folder), put under `libs/`. The copy's
  `sym-lib-table` / `fp-lib-table` reference them as `${KIPRJMOD}/libs/...`.
  A library that cannot be converted is a report warning, not a failure.
- schematics: `kicad-cli sch upgrade` is tried per sheet. When it fails or
  writes no `.kicad_sch`, the legacy `.sch` is kept in the copy. The result is
  in the report's `schematics` list (`outcome`: `upgraded` / `legacy`, plus
  `reason` for legacy) and in a warning.

The report has the usual keys (`name`, `format` = `kicad5`, `project_dir`,
`sources`, `documents`, `missing`, `warnings`) plus `schematics` and
`libraries`. A missing board or schematic is listed in `missing`.

## API and result

```python
import foreign_import
report = foreign_import.import_design("/path/to/design.brd")   # or the .sch
```

Result: `<name>-kicad/` with `<name>.kicad_pro`, the converted documents and
`import-report.json`, whose content equals the returned report: `format`,
`sources`, per document `converter` (`kicad-cli` / `pcbnew`), `output`,
`warnings` (what KiCad emitted), `missing` (the other half of an EAGLE/Altium
pair when absent) and the flattened `warnings`. The source directory is not
modified; work happens in a scratch directory and is moved into place on
success.

Failures raise `ForeignImportError` with `.code`: `source_missing`,
`unsupported_type`, `kicad_cli_not_found`, `pcbnew_unavailable`,
`converter_failed`, `no_output`, `target_exists` (an existing `<name>-kicad/`
is never touched).

## Command line

```
python3 scripts/netloom/foreign_import.py <source file> [--kicad-cli PATH] [--kicad-python PATH]
```

The source is either document of a pair (the same-stem sibling is picked up).
Like the other netloom wrappers the input path is resolved with `realpath` and
must lie inside `NETLOOM_ROOTS`. On success it exits 0 and prints exactly one
JSON object on stdout: `project_dir` (the created `<name>-kicad/`) and
`report` (the report described above, including `sources`, per-document
`converter` and `warnings`):

```json
{"project_dir": "/work/rc_divider-kicad",
 "report": {"name": "rc_divider", "format": "eagle", "sources": ["/work/rc_divider.brd", "/work/rc_divider.sch"],
            "documents": {"board": {"converter": "kicad-cli", "...": "..."}}, "missing": [], "warnings": []}}
```

On failure nothing is printed on stdout; stderr carries
`{"error": {"code", "message"}}` with the library's message, nothing is left
next to the source, and the exit code is:

| exit | cause |
|------|-------|
| 2 | no/bad arguments, source missing, unsupported or not-supported-for-import type, `<name>-kicad/` exists |
| 4 | `kicad-cli` not found; KiCad python / pcbnew unavailable when the fallback is needed |
| 1 | converter failed or produced no output |

Tools are found via `NETLOOM_KICAD_CLI` / `NETLOOM_KICAD_PYTHON`, `PATH`, then
the macOS app bundle.
