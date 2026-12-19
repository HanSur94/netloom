"""The PDF spike report must not drift from the committed measurement.

Reads only docs/design/pdf-import-spike.md and tools/pdf-spike/snapshot.json.
Needs neither pdfplumber nor netloomcore nor KiCad libraries.
"""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORT = ROOT / "docs" / "design" / "pdf-import-spike.md"
SNAPSHOT = ROOT / "tools" / "pdf-spike" / "snapshot.json"

OUTCOMES = ("build a v1 as described", "build it with changes", "stop")

# metric name in the report -> getter on one snapshot result
METRICS = {
    "symbols_found": lambda r: r["symbols"]["found"],
    "symbols_clusters": lambda r: r["symbols_found"],
    "symbols_tp": lambda r: r["symbols"]["tp"],
    "symbols_labelled": lambda r: r["symbols"]["labelled"],
    "symbols_precision": lambda r: r["symbols"]["precision"],
    "symbols_recall": lambda r: r["symbols"]["recall"],
    "texts_found": lambda r: r["texts"]["found"],
    "texts_tp": lambda r: r["texts"]["tp"],
    "texts_labelled": lambda r: r["texts"]["labelled"],
    "texts_precision": lambda r: r["texts"]["precision"],
    "texts_recall": lambda r: r["texts"]["recall"],
    "wires_found": lambda r: r["wires_found"],
    "wires_labelled": lambda r: r["wire_count"],
    "library_matches": lambda r: r["library_matches"],
    "wrong_library_matches": lambda r: sum(
        1 for m in r["mismatches"] if m["kind"] == "wrong_library"),
}

ROW = re.compile(r"^\|\s*`?([\w.-]+\.pdf)`?\s*\|\s*`?(\w+)`?\s*\|\s*([0-9.]+)\s*\|\s*$")


def parse_rows(text):
    """{pdf: {metric: value}} from table rows `| x.pdf | metric | value |`."""
    out = {}
    for line in text.splitlines():
        m = ROW.match(line.strip())
        if m and m.group(2) in METRICS:
            out.setdefault(m.group(1), {})[m.group(2)] = float(m.group(3))
    return out


class PdfSpikeReportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = REPORT.read_text(encoding="utf-8")
        cls.snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        cls.rows = parse_rows(cls.text)

    def test_every_snapshot_pdf_is_in_the_report(self):
        for result in self.snapshot["results"]:
            self.assertIn(result["pdf"], self.rows, result["pdf"] + " missing in report")

    def test_every_number_equals_the_snapshot(self):
        for result in self.snapshot["results"]:
            got = self.rows.get(result["pdf"], {})
            for name, getter in METRICS.items():
                with self.subTest(pdf=result["pdf"], metric=name):
                    self.assertIn(name, got, "report has no row for %s" % name)
                    self.assertAlmostEqual(got[name], float(getter(result)), places=6)

    def test_total_wrong_library_matches_is_stated(self):
        total = sum(METRICS["wrong_library_matches"](r) for r in self.snapshot["results"])
        self.assertRegex(self.text, r"(?m)^total_wrong_library_matches:\s*%d\s*$" % total)

    def test_every_wrong_library_mismatch_is_named(self):
        for result in self.snapshot["results"]:
            for mm in result["mismatches"]:
                found, wanted = [p.strip() for p in mm["detail"].split("!=")]
                with self.subTest(pdf=result["pdf"], ref=mm["reference"]):
                    self.assertRegex(
                        self.text,
                        r"%s.*%s.*%s.*%s" % (re.escape(result["pdf"]),
                                             re.escape(mm["reference"]),
                                             re.escape(found), re.escape(wanted)))

    def test_pins_versions_and_sources(self):
        for needle in ("pdfplumber 0.11.11", "tools/pdf-spike/gen_corpus.py",
                       "python3 tools/pdf-spike/spike.py --json",
                       "python3 tools/pdf-spike/spike.py --mismatches"):
            self.assertIn(needle, self.text)
        for result in self.snapshot["results"]:
            stem = result["pdf"][:-len(".pdf")]
            self.assertIn("tools/pdf-spike/%s.labels.json" % stem, self.text)

    def test_last_heading_is_the_recommendation_with_one_outcome(self):
        headings = [(m.start(), m.group(1)) for m in
                    re.finditer(r"(?m)^#{1,6}\s+(.*?)\s*$", self.text)]
        pos, title = headings[-1]
        self.assertIn("recommendation", title.lower())
        section = self.text[pos:].lower()
        named = [o for o in OUTCOMES
                 if re.search(r"\*\*outcome:\s*%s\*\*" % re.escape(o), section)]
        self.assertEqual(len(named), 1, named)
        self.assertEqual(len(re.findall(r"\*\*outcome:", section)), 1)


if __name__ == "__main__":
    unittest.main()
