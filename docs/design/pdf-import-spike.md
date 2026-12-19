# PDF to schematic import: spike report

Question for the owner: is a v1 import that rebuilds a schematic from a vector PDF
worth building? This report answers it from one measurement run. Nothing has to be
executed to read it. The numbers below are checked against the committed
`tools/pdf-spike/snapshot.json` by `tests/test_pdf_spike_report.py`.

## Corpus and sources

Three single-page vector PDFs, authored for this repository by
`tools/pdf-spike/gen_corpus.py` (Python standard library only). Each has a
hand-checked ground-truth label file.

| PDF | Case | Label file |
| --- | --- | --- |
| `divider-power.pdf` | R1, R2, C1 in a chain plus power symbols | `tools/pdf-spike/divider-power.labels.json` |
| `dual-opamp-multiunit.pdf` | U1 (LM358) drawn as two units `U1A`/`U1B`, R1, R2, power | `tools/pdf-spike/dual-opamp-multiunit.labels.json` |
| `dense-grid.pdf` | 4 resistors, 4 capacitors, connector, 20 wires, power | `tools/pdf-spike/dense-grid.labels.json` |

## Reproducing

```
python3 tools/pdf-spike/spike.py --json
python3 tools/pdf-spike/spike.py --mismatches
```

Versions used for the snapshot:

- pdfplumber 0.11.11 (pinned in `requirements.txt`; the number of extracted line
  segments depends on the version).
- KiCad symbol library version: KiCad 10.0.8 stock libraries (symbol file format
  `version 20251024`, generator_version 10.0). The `candidates` list in the
  snapshot depends on them.

## Results

One row per value. `symbols_found` is the number of found symbols after clusters of
one multi-unit part are counted once; `symbols_clusters` is the raw cluster count
(dual-opamp: U1A and U1B are two clusters of one symbol). Precision and recall are
TP / found and TP / labelled. Wires are compared by count only, not by position.

| PDF | Metric | Value |
| --- | --- | --- |
| `divider-power.pdf` | symbols_found | 6 |
| `divider-power.pdf` | symbols_clusters | 6 |
| `divider-power.pdf` | symbols_tp | 6 |
| `divider-power.pdf` | symbols_labelled | 6 |
| `divider-power.pdf` | symbols_precision | 1.0 |
| `divider-power.pdf` | symbols_recall | 1.0 |
| `divider-power.pdf` | texts_found | 3 |
| `divider-power.pdf` | texts_tp | 3 |
| `divider-power.pdf` | texts_labelled | 3 |
| `divider-power.pdf` | texts_precision | 1.0 |
| `divider-power.pdf` | texts_recall | 1.0 |
| `divider-power.pdf` | wires_found | 5 |
| `divider-power.pdf` | wires_labelled | 5 |
| `divider-power.pdf` | library_matches | 5 |
| `divider-power.pdf` | wrong_library_matches | 1 |
| `dual-opamp-multiunit.pdf` | symbols_found | 5 |
| `dual-opamp-multiunit.pdf` | symbols_clusters | 6 |
| `dual-opamp-multiunit.pdf` | symbols_tp | 5 |
| `dual-opamp-multiunit.pdf` | symbols_labelled | 5 |
| `dual-opamp-multiunit.pdf` | symbols_precision | 1.0 |
| `dual-opamp-multiunit.pdf` | symbols_recall | 1.0 |
| `dual-opamp-multiunit.pdf` | texts_found | 4 |
| `dual-opamp-multiunit.pdf` | texts_tp | 4 |
| `dual-opamp-multiunit.pdf` | texts_labelled | 4 |
| `dual-opamp-multiunit.pdf` | texts_precision | 1.0 |
| `dual-opamp-multiunit.pdf` | texts_recall | 1.0 |
| `dual-opamp-multiunit.pdf` | wires_found | 4 |
| `dual-opamp-multiunit.pdf` | wires_labelled | 4 |
| `dual-opamp-multiunit.pdf` | library_matches | 2 |
| `dual-opamp-multiunit.pdf` | wrong_library_matches | 2 |
| `dense-grid.pdf` | symbols_found | 11 |
| `dense-grid.pdf` | symbols_clusters | 11 |
| `dense-grid.pdf` | symbols_tp | 11 |
| `dense-grid.pdf` | symbols_labelled | 11 |
| `dense-grid.pdf` | symbols_precision | 1.0 |
| `dense-grid.pdf` | symbols_recall | 1.0 |
| `dense-grid.pdf` | texts_found | 9 |
| `dense-grid.pdf` | texts_tp | 9 |
| `dense-grid.pdf` | texts_labelled | 9 |
| `dense-grid.pdf` | texts_precision | 1.0 |
| `dense-grid.pdf` | texts_recall | 1.0 |
| `dense-grid.pdf` | wires_found | 20 |
| `dense-grid.pdf` | wires_labelled | 20 |
| `dense-grid.pdf` | library_matches | 6 |
| `dense-grid.pdf` | wrong_library_matches | 4 |

Reading: finding symbols, reference texts and wires is exact on all three PDFs. The
weak step is choosing the library part: 13 of 22 labelled symbols (5 + 2 + 6) are
matched to their labelled part.

## Failure modes

**Split or merged clusters** (one symbol reported as several, or two symbols as
one): not observed on the three PDFs. The two clusters of the multi-unit U1 are
scored as one symbol by design and are not a split.

**Reference text attached to the wrong symbol:** not observed on the three PDFs.

**Wrong library match** (observed): a correctly found symbol is matched to another
library part, because matching uses only the box aspect ratio and pin count of
simplified boxes. Capacitors and resistors are drawn as similar boxes, so a
capacitor comes out as a resistor. From the mismatch list of the snapshot:

- `dense-grid.pdf`, C1: found Device:R instead of Device:C
- `dense-grid.pdf`, C2: found Device:R instead of Device:C
- `dense-grid.pdf`, C3: found Device:R instead of Device:C
- `dense-grid.pdf`, C4: found Device:R instead of Device:C
- `divider-power.pdf`, C1: found Device:R instead of Device:C
- `dual-opamp-multiunit.pdf`, U1 (unit A): found Device:C_Polarized instead of Amplifier_Operational:LM358
- `dual-opamp-multiunit.pdf`, U1 (unit B): found Device:C_Polarized instead of Amplifier_Operational:LM358

Count per PDF: divider-power.pdf 1, dual-opamp-multiunit.pdf 2 (both clusters of
U1), dense-grid.pdf 4.

total_wrong_library_matches: 7

Besides these, `library_matches` falls short of the labelled count by 2 in
dual-opamp-multiunit.pdf and 1 in dense-grid.pdf without a mismatch entry (no
candidate was within the match distance, so no part was proposed). These are not
counted as wrong matches; which symbols they are is not recorded in the snapshot.

## Staging the result as ghosts

No product code is added by this spike. The idea uses only the existing agent tools.
An import would not write to the schematic. It would stage each found item as a
ghost (a pending edit) that the user applies or dismisses, as with other agent edits.

Wires and power symbols are staged by the existing edit tools, positions in mm
converted from PDF points:

```
model.sch.add-wire   {"points": [[50.8, 63.5], [76.2, 63.5]]}
model.sch.add-power  {"name": "GND", "at": [76.2, 88.9]}
```

Review and decision by the user:

```
agent.ghosts {"action": "list"}
agent.ghosts {"action": "apply", "id": "<ghost id>"}
agent.ghosts {"action": "dismiss", "id": "<ghost id>"}
agent.ghosts {"action": "apply", "id": "*"}
```

Gap: symbols would be placed with `design.place-symbol {"lib_id": "Device:C",
"at": [63.5, 63.5], "reference": "C1", "value": "100n"}`. That tool applies
immediately and is undoable, but it is not staged as a ghost (see
`docs/designs/mcp-server.md`). A symbol with a wrong library match, as measured
above, would therefore land on the schematic without a review step. A v1 needs a
staged way to add symbols before it can use this flow.

## Limits of the measurement

- The three PDFs were generated synthetically by `gen_corpus.py`: simplified
  boxes with a printed reference and value, not KiCad artwork and not exported from
  a real EDA tool. Real exports (curved symbol outlines, text drawn as glyph paths,
  hierarchical sheets, rotated parts) are not covered.
- Vector PDFs only. Raster scans were not examined.
- Three PDFs with 22 labelled symbols and 28 wires are a small sample. A perfect
  find rate here does not predict the rate on real documents.
- Wires are compared by count, not by position or connectivity.

## Recommendation

**Outcome: build it with changes**

Reason: the extraction is exact on the corpus (symbol precision and recall 1.0,
reference text precision and recall 1.0, wires found 5/5, 4/4 and 20/20), so
rebuilding the schematic from a vector PDF is feasible. The library step is not
ready: only 13 of 22 labelled symbols got their labelled part and 7 were matched
to a wrong one. Changes needed before a v1: (1) choose the library part from the
printed value and reference prefix (C, R, U) instead of box shape alone;
(2) stage symbols as ghosts instead of the immediate `design.place-symbol`;
(3) measure again on PDFs exported from a real EDA tool, since the corpus is
synthetic and raster input is not covered.
