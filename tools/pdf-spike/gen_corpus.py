"""Regenerate the spike corpus: python3 tools/pdf-spike/gen_corpus.py

Standard library only. Each case is one data structure that yields both the PDF
drawing and its ground-truth label file, so the two cannot drift apart.
"""

import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
W, H = 400, 300  # page size in points
GENERATOR_VERSION = "1.1"
PRODUCER = "gen_corpus.py " + GENERATOR_VERSION  # recorded in each PDF's Info dictionary


class Case:
    def __init__(self, name):
        self.name, self.ops, self.symbols, self.wires = name, [], [], []

    def text(self, x, y, s, size=8):
        self.ops.append("BT /F1 %d Tf %g %g Td (%s) Tj ET" % (size, x, y, s))

    def line(self, x1, y1, x2, y2):
        self.ops.append("%g %g m %g %g l S" % (x1, y1, x2, y2))

    def wire(self, x1, y1, x2, y2):
        assert (x1, y1) != (x2, y2), "zero-length wire at %r" % ((x1, y1),)
        self.line(x1, y1, x2, y2)
        self.wires.append((x1, y1, x2, y2))

    def part(self, ref, lib, value, x, y, w=40, h=16, unit=None):
        """Two-pin box symbol with its lower-left corner at (x, y).

        unit: the unit letter of a multi-unit part ("A", "B"). The unit prints
        ref + unit (U1A), as KiCad does, and joins the label entry of ref.
        """
        printed = ref + (unit or "")
        self.ops.append("%g %g %g %g re S" % (x, y, w, h))
        self.text(x, y + h + 3, printed)
        self.text(x, y - 9, value)
        for sym in self.symbols:
            if unit and sym[0] == ref:
                sym[3].append(printed)
                break
        else:
            self.symbols.append((ref, lib, value, [printed]))
        return (x, y + h / 2), (x + w, y + h / 2)

    def power(self, lib, value, x, y, up=True):
        """Power symbol: stem and bar, no printed reference. (x, y) is the pin."""
        d = 10 if up else -10
        self.line(x, y, x, y + d)
        self.line(x - 6, y + d, x + 6, y + d)
        self.text(x - 8, y + d + (3 if up else -10), value)
        self.symbols.append((None, lib, value, []))
        return (x, y)

    def pdf(self):
        stream = "0.8 w\n" + "\n".join(self.ops)
        objs = [
            "<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents 4 0 R "
            "/Resources << /Font << /F1 5 0 R >> >> >>" % (W, H),
            "<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            "<< /Producer (%s) /Creator (%s) >>" % (PRODUCER, PRODUCER),
        ]
        out = b"%PDF-1.4\n"
        offsets = []
        for i, body in enumerate(objs, 1):
            offsets.append(len(out))
            out += ("%d 0 obj\n%s\nendobj\n" % (i, body)).encode("latin-1")
        xref = len(out)
        out += ("xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)).encode()
        for off in offsets:
            out += ("%010d 00000 n \n" % off).encode()
        out += ("trailer\n<< /Size %d /Root 1 0 R /Info 6 0 R >>\nstartxref\n%d\n%%%%EOF\n"
                % (len(objs) + 1, xref)).encode()
        return out

    def labels(self):
        # "id" is unique per symbol within the file (the printed reference, or
        # "<net>#<n>" for reference-less power symbols), so entries are distinguishable.
        seen, symbols = {}, []
        for r, lib, v, printed in self.symbols:
            if r is None:
                seen[v] = seen.get(v, 0) + 1
                sid = "%s#%d" % (v, seen[v])
            else:
                sid = r
            symbols.append({"id": sid, "reference": r, "printed_references": printed,
                            "library_part": lib, "value": v,
                            "units_drawn": max(1, len(printed))})
        return {"pdf": self.name + ".pdf", "wire_count": len(self.wires),
                "symbols": symbols}

    def write(self):
        with open(os.path.join(HERE, self.name + ".pdf"), "wb") as f:
            f.write(self.pdf())
        with open(os.path.join(HERE, self.name + ".labels.json"), "w", encoding="utf-8") as f:
            json.dump(self.labels(), f, indent=2)
            f.write("\n")


def divider():
    """Simple case: resistor divider with a filter capacitor, power symbols."""
    c = Case("divider-power")
    top = c.power("power:+3V3", "+3V3", 60, 200)
    r1a, r1b = c.part("R1", "Device:R", "10k", 100, 150)
    r2a, r2b = c.part("R2", "Device:R", "4.7k", 200, 150)
    c1a, c1b = c.part("C1", "Device:C", "100nF", 300, 150)
    g1 = c.power("power:GND", "GND", 60, 90, up=False)
    g2 = c.power("power:GND", "GND", 340, 90, up=False)
    c.wire(60, 200, 60, 158)
    c.wire(60, 158, *r1a)
    c.wire(*r1b, *r2a)
    c.wire(*r2b, *c1a)
    c.wire(*c1b, 340, 90)  # C1's right pin is at (340, 158): straight down to GND
    return c


def opamp():
    """Multi-unit case: a dual op-amp drawn as two units, printed U1A and U1B."""
    c = Case("dual-opamp-multiunit")
    c.part("U1", "Amplifier_Operational:LM358", "LM358", 150, 180, 60, 50, unit="A")
    c.part("U1", "Amplifier_Operational:LM358", "LM358", 150, 70, 60, 50, unit="B")
    ra, rb = c.part("R1", "Device:R", "1k", 40, 197)
    rc, rd = c.part("R2", "Device:R", "2.2k", 40, 87)
    c.power("power:+5V", "+5V", 180, 240)
    c.power("power:GND", "GND", 180, 60, up=False)
    c.wire(*rb, 150, 205)
    c.wire(*rd, 150, 95)
    c.wire(180, 240, 180, 230)
    c.wire(180, 70, 180, 60)
    return c


def dense():
    """Dense wiring: a grid of resistors and capacitors joined by many short wires."""
    c = Case("dense-grid")
    c.power("power:GND", "GND", 30, 40, up=False)
    c.wire(30, 40, 30, 250)
    for row in range(4):
        y = 70 + row * 55
        ref = "R%d" % (row + 1)
        a, b = c.part(ref, "Device:R", "%dk" % (row + 1), 70, y)
        c.wire(30, y + 8, *a)
        cref = "C%d" % (row + 1)
        ca, cb = c.part(cref, "Device:C", "%dnF" % (10 * (row + 1)), 190, y)
        c.wire(*b, *ca)
        c.wire(*cb, 300, y + 8)
        if row < 3:
            c.wire(300, y + 8, 300, y + 63)
        c.wire(300, y + 8, 340, y + 8)
    c.part("J1", "Connector:Conn_01x02", "OUT", 350, 120, 30, 16)
    c.power("power:+12V", "+12V", 360, 160)
    return c


if __name__ == "__main__":
    for build in (divider, opamp, dense):
        build().write()
