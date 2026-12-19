#!/usr/bin/env python3
"""Generate samples/cleanup/: the schematic-cleanup fixture and its manifest.

cleanup.kicad_sch plants junk (dangling wires, single-use labels, stray
no-connects, unconnected power symbols) next to connected look-alikes that
must NOT be reported, and wire pieces that may or may not be merged.
manifest.json states which uuid is what, so the finder and merge planner
tests have an expectation that does not come from the code under test.

The output depends only on this file: uuids are derived from item names, there
are no timestamps, and the library symbols are embedded (no KiCad install
needed).

  python3 samples/generators/gen_cleanup.py      (plain python3)
"""

import json
import os
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
OUT_DIR = os.path.join(REPO, "samples", "cleanup")
ROOT_UUID = "5c1e0a7d-3b2f-4e6a-9d84-1f0c2b3a4d5e"
NS = uuid.UUID(ROOT_UUID)

CELL = 50.8           # grid pitch of the cases on the sheet
COLUMNS = 6
EFFECTS = "(effects (font (size 1.27 1.27)))"
PIN_FX = "(effects (font (size 1.27 1.27)))"


def _pin(etype, at, name, number, hide=False):
    return ('(pin %s line (at %s) (length 1.27)%s (name "%s" %s) (number "%s" %s))'
            % (etype, at, " (hide yes)" if hide else "", name, PIN_FX, number, PIN_FX))


def _lib_symbol(lib_id, body, power=False, extra=""):
    name = lib_id.split(":")[1]
    props = "".join('(property "%s" "%s" (at 0 0 0) %s)' % (k, v, EFFECTS)
                    for k, v in (("Reference", "#PWR" if power else "U"), ("Value", name)))
    return ('\t\t(symbol "%s" %s(pin_numbers (hide yes)) (pin_names (offset 0))'
            ' (exclude_from_sim no) (in_bom yes) (on_board yes) %s\n'
            '\t\t\t(symbol "%s_1_1" %s))'
            % (lib_id, "(power global) " if power else "", props + extra, name, body))


LIB_SYMBOLS = [
    _lib_symbol("Device:R", _pin("passive", "0 3.81 270", "", "1")
                + _pin("passive", "0 -3.81 90", "", "2")),
    # hidden power_in pin "HVCC" names a global net, like a hidden VCC pin
    _lib_symbol("Test:HPWR", _pin("passive", "0 3.81 270", "", "1")
                + _pin("power_in", "0 -3.81 90", "HVCC", "2", hide=True)),
    _lib_symbol("power:+5V", _pin("power_in", "0 0 90", "+5V", "1"), power=True),
    _lib_symbol("power:GND", _pin("power_in", "0 0 270", "GND", "1"), power=True),
]


def fmt(v):
    return ("%.4f" % v).rstrip("0").rstrip(".")


class Sheet:
    """Collects items; every item is addressed by its name, uuid5 of the name."""

    def __init__(self):
        self.body = []
        self.types = {}
        self.pwr = 0
        self.refs = 0
        self.cell = [0, 0]

    # --- placement --------------------------------------------------------
    def next_cell(self):
        n = self.cell[0]
        self.cell[0] += 1
        self.origin = (25.4 + (n % COLUMNS) * CELL, 25.4 + (n // COLUMNS) * CELL)

    def p(self, x, y):
        return fmt(self.origin[0] + x), fmt(self.origin[1] + y)

    def uid(self, name, kind):
        assert name not in self.types, name
        self.types[name] = kind
        return str(uuid.uuid5(NS, name))

    # --- items ------------------------------------------------------------
    def wire(self, name, a, b, kind="wire"):
        (x1, y1), (x2, y2) = self.p(*a), self.p(*b)
        self.body.append('\t(%s (pts (xy %s %s) (xy %s %s)) (stroke (width 0) (type solid)) '
                         '(uuid "%s"))' % (kind, x1, y1, x2, y2, self.uid(name, kind)))

    def junction(self, name, at):
        self.body.append('\t(junction (at %s %s) (diameter 0) (color 0 0 0 0) (uuid "%s"))'
                         % (self.p(*at) + (self.uid(name, "junction"),)))

    def no_connect(self, name, at):
        self.body.append('\t(no_connect (at %s %s) (uuid "%s"))'
                         % (self.p(*at) + (self.uid(name, "no_connect"),)))

    def label(self, name, text, at, kind="label"):
        shape = "" if kind == "label" else " (shape input)"
        self.body.append('\t(%s "%s"%s (at %s %s 0) (effects (font (size 1.27 1.27)) '
                         '(justify left bottom)) (uuid "%s"))'
                         % ((kind, text, shape) + self.p(*at) + (self.uid(name, kind),)))

    def symbol(self, name, lib_id, value, at, rot=0):
        if lib_id.startswith("power:"):
            self.pwr += 1
            ref = "#PWR%02d" % self.pwr
        else:
            self.refs += 1
            ref = "%s%d" % ("R" if lib_id == "Device:R" else "U", self.refs)
        x, y = self.p(*at)
        hide = " (hide yes)" if ref.startswith("#") else ""
        self.body.append(
            '\t(symbol (lib_id "%s") (at %s %s %d) (unit 1) (exclude_from_sim no) (in_bom yes) '
            '(on_board yes) (dnp no) (uuid "%s")\n'
            '\t\t(property "Reference" "%s" (at %s %s 0)%s %s)\n'
            '\t\t(property "Value" "%s" (at %s %s 0) %s)\n'
            '\t\t(property "Footprint" "" (at %s %s 0) (hide yes) %s)\n'
            '\t\t(instances (project "cleanup" (path "/%s" (reference "%s") (unit 1)))))'
            % (lib_id, x, y, rot, self.uid(name, "symbol"), ref, x, y, hide, EFFECTS,
               value, x, y, EFFECTS, x, y, EFFECTS, ROOT_UUID, ref))

    def res(self, name, at, rot=0):
        """Resistor; unrotated, pin 1 is at (x, y-3.81) and pin 2 at (x, y+3.81)."""
        self.symbol(name, "Device:R", "10k", at, rot)


def top(at):
    return (at[0], at[1] - 3.81)


def bottom(at):
    return (at[0], at[1] + 3.81)


def build():
    s = Sheet()
    junk = {"dangling_wires": [], "single_use_labels": [], "stray_no_connects": [],
            "unconnected_power_symbols": []}
    look_alikes = []
    mergeable, keep_apart = [], []

    def junk_item(cat, item, **kw):
        junk[cat].append(dict(uuid=str(uuid.uuid5(NS, item)), type=s.types[item], **kw))

    def alike(case, *names, note=""):
        for n in names:
            look_alikes.append({"uuid": str(uuid.uuid5(NS, n)), "type": s.types[n],
                                "case": case, "note": note})

    def merge(target, case, *names):
        types = {s.types[n] for n in names}
        assert len(types) == 1
        target.append({"case": case, "type": types.pop(),
                       "uuids": [str(uuid.uuid5(NS, n)) for n in names]})

    # ---- planted junk ------------------------------------------------------
    s.next_cell()
    s.wire("junk_wire_isolated", (0, 0), (10.16, 0))
    junk_item("dangling_wires", "junk_wire_isolated", note="both ends free")

    s.next_cell()
    s.res("r_stub", (0, 0))
    s.wire("junk_wire_stub", bottom((0, 0)), (0, 12.7))
    junk_item("dangling_wires", "junk_wire_stub", note="one end on a pin, one end free")

    s.next_cell()
    s.label("junk_label_local", "JUNK_LOCAL", (0, 0))
    junk_item("single_use_labels", "junk_label_local", name="JUNK_LOCAL")

    s.next_cell()
    s.label("junk_label_global", "PLANTED_GLOBAL_ONLY", (0, 0), kind="global_label")
    junk_item("single_use_labels", "junk_label_global", name="PLANTED_GLOBAL_ONLY")

    s.next_cell()
    s.no_connect("junk_nc_a", (0, 0))
    s.no_connect("junk_nc_b", (7.62, 0))
    junk_item("stray_no_connects", "junk_nc_a")
    junk_item("stray_no_connects", "junk_nc_b")

    s.next_cell()
    s.symbol("junk_pwr_5v_a", "power:+5V", "+5V", (0, 0))
    s.symbol("junk_pwr_5v_b", "power:+5V", "+5V", (10.16, 10.16))
    s.symbol("junk_pwr_gnd", "power:GND", "GND", (20.32, 0))
    junk_item("unconnected_power_symbols", "junk_pwr_5v_a", name="+5V")
    junk_item("unconnected_power_symbols", "junk_pwr_5v_b", name="+5V")
    junk_item("unconnected_power_symbols", "junk_pwr_gnd", name="GND")

    # ---- look-alikes: wires whose both ends touch something ----------------
    s.next_cell()
    s.res("r_wp_a", (0, 0))
    s.res("r_wp_b", (0, 22.86))
    s.wire("wire_pin_pin", bottom((0, 0)), top((0, 22.86)))
    alike("wire_ends_pin", "wire_pin_pin")

    s.next_cell()
    s.wire("wire_label_label", (0, 0), (10.16, 0))
    s.label("label_wl_a", "LBL_WIRE", (0, 0))
    s.label("label_wl_b", "LBL_WIRE", (10.16, 0))
    alike("wire_ends_label", "wire_label_label")
    alike("label_shared_with_label", "label_wl_a", "label_wl_b")

    s.next_cell()
    s.wire("wire_junction_junction", (0, 0), (10.16, 0))
    s.junction("junction_wj_a", (0, 0))
    s.junction("junction_wj_b", (10.16, 0))
    alike("wire_ends_junction", "wire_junction_junction")

    s.next_cell()
    s.wire("wire_nc_nc", (0, 0), (10.16, 0))
    s.no_connect("junk_nc_wire_a", (0, 0))
    s.no_connect("junk_nc_wire_b", (10.16, 0))
    junk_item("stray_no_connects", "junk_nc_wire_a", note="on a wire end, no pin")
    junk_item("stray_no_connects", "junk_nc_wire_b", note="on a wire end, no pin")
    alike("wire_ends_no_connect", "wire_nc_nc",
          note="its two no-connects are junk; the wire is only held by them")

    s.next_cell()      # a no-connect on a pin (kicad would rename a wired net)
    s.res("r_nc_pin", (0, 0))
    s.no_connect("nc_on_pin", top((0, 0)))
    alike("no_connect_on_pin", "nc_on_pin")

    s.next_cell()      # closed loop: every end touches another wire
    for n, a, b in (("wire_loop_1", (0, 0), (10.16, 0)),
                    ("wire_loop_2", (10.16, 0), (10.16, 10.16)),
                    ("wire_loop_3", (10.16, 10.16), (0, 10.16)),
                    ("wire_loop_4", (0, 10.16), (0, 0))):
        s.wire(n, a, b)
    alike("wire_ends_wire", "wire_loop_1", "wire_loop_2", "wire_loop_3", "wire_loop_4")
    merge(keep_apart, "corner", "wire_loop_1", "wire_loop_2")

    s.next_cell()
    s.symbol("pwr_wp_a", "power:+5V", "+5V", (0, 0))
    s.symbol("pwr_wp_b", "power:+5V", "+5V", (10.16, 0))
    s.wire("wire_pwr_pwr", (0, 0), (10.16, 0))
    alike("wire_ends_power_port", "wire_pwr_pwr")
    alike("power_touches_wire", "pwr_wp_a", "pwr_wp_b")

    s.next_cell()      # free end at the left; A and B T-join its interior
    s.res("r_t_a", (7.62, -8.89))
    s.res("r_t_b", (12.7, 8.89))
    s.res("r_t_c", (17.78, 3.81))
    s.wire("wire_t_main", (2.54, 0), (17.78, 0))
    s.wire("wire_t_a", bottom((7.62, -8.89)), (7.62, 0))
    s.wire("wire_t_b", top((12.7, 8.89)), (12.7, 0))
    s.junction("junction_t_a", (7.62, 0))      # kicad joins wire ends to a wire interior
    s.junction("junction_t_b", (12.7, 0))      # only where a junction sits
    alike("wire_t_joined_both_sides", "wire_t_main",
          note="removing it separates the pins of its three resistors")

    # ---- look-alikes: labels, no-connect, power ----------------------------
    s.next_cell()
    s.label("label_shared_a", "SHARED_NAME", (0, 0))
    s.label("label_shared_b", "SHARED_NAME", (20.32, 0))
    alike("label_shared_with_label", "label_shared_a", "label_shared_b")

    s.next_cell()
    s.symbol("pwr_label", "power:+5V", "+5V", (0, 0))
    s.label("label_on_power", "+5V", (0, 0))
    alike("label_shared_with_power", "label_on_power")
    alike("power_touches_label", "pwr_label")

    s.next_cell()
    s.symbol("part_hidden_pwr", "Test:HPWR", "HPWR", (0, 0))
    s.label("label_hvcc", "HVCC", (15.24, 0))
    alike("label_shared_with_hidden_power_pin", "label_hvcc")

    s.next_cell()
    s.res("r_lonely", (0, 0))
    s.label("label_on_pin_net", "ONCE_ON_PIN_NET", top((0, 0)))
    alike("label_on_net_with_pins", "label_on_pin_net")

    s.next_cell()
    s.label("hier_once", "HIER_ONCE", (0, 0), kind="hierarchical_label")
    alike("hier_label_used_once", "hier_once")

    s.next_cell()
    s.res("r_pp", (0, 0))
    s.symbol("pwr_on_pin", "power:GND", "GND", bottom((0, 0)))
    alike("power_touches_pin", "pwr_on_pin")

    # ---- merge cases: pieces run from pin to pin, so none dangles -----------
    def two_parts(tag, extra_y=30.48):
        a, b = (0, 0), (0, extra_y)
        s.res("r_%s_a" % tag, a)
        s.res("r_%s_b" % tag, b)
        return bottom(a), top(b)

    s.next_cell()
    start, end = two_parts("pair")
    s.wire("merge_pair_1", start, (0, 15.24))
    s.wire("merge_pair_2", (0, 15.24), end)
    merge(mergeable, "collinear_pair", "merge_pair_1", "merge_pair_2")

    s.next_cell()
    start, end = two_parts("chain")
    s.wire("merge_chain_1", start, (0, 10.16))
    s.wire("merge_chain_2", (0, 10.16), (0, 17.78))
    s.wire("merge_chain_3", (0, 17.78), end)
    merge(mergeable, "collinear_chain", "merge_chain_1", "merge_chain_2", "merge_chain_3")

    s.next_cell()
    start, end = two_parts("jn")
    s.wire("merge_jn_1", start, (0, 15.24))
    s.wire("merge_jn_2", (0, 15.24), end)
    s.junction("junction_jn", (0, 15.24))
    s.res("r_jn_c", (10.16, 19.05))
    s.wire("merge_jn_third", (0, 15.24), top((10.16, 19.05)))
    merge(keep_apart, "junction_third_wire", "merge_jn_1", "merge_jn_2")

    s.next_cell()
    start, end = two_parts("pin")
    s.wire("merge_pin_1", start, (0, 15.24))
    s.wire("merge_pin_2", (0, 15.24), end)
    s.res("r_pin_m", (3.81, 15.24), rot=90)      # one pin on the shared point
    merge(keep_apart, "pin", "merge_pin_1", "merge_pin_2")

    s.next_cell()
    start, end = two_parts("lbl")
    s.wire("merge_lbl_1", start, (0, 15.24))
    s.wire("merge_lbl_2", (0, 15.24), end)
    s.label("label_merge_mid", "MERGE_MID", (0, 15.24))
    alike("label_on_net_with_pins", "label_merge_mid")
    merge(keep_apart, "label", "merge_lbl_1", "merge_lbl_2")

    s.next_cell()
    s.wire("merge_nc_1", (0, 0), (10.16, 0))      # pin-free loop: kicad renames
    s.wire("merge_nc_2", (10.16, 0), (20.32, 0))  # a pin net holding a no-connect
    s.wire("wire_nc_loop_3", (20.32, 0), (20.32, 10.16))
    s.wire("wire_nc_loop_4", (20.32, 10.16), (0, 10.16))
    s.wire("wire_nc_loop_5", (0, 10.16), (0, 0))
    alike("wire_ends_wire", "wire_nc_loop_3", "wire_nc_loop_4", "wire_nc_loop_5")
    s.no_connect("junk_nc_merge_mid", (10.16, 0))
    junk_item("stray_no_connects", "junk_nc_merge_mid")
    merge(keep_apart, "no_connect", "merge_nc_1", "merge_nc_2")

    s.next_cell()
    s.wire("merge_bus_1", (0, 0), (10.16, 0), kind="bus")
    s.wire("merge_bus_2", (10.16, 0), (20.32, 0), kind="bus")
    merge(keep_apart, "bus_pair", "merge_bus_1", "merge_bus_2")

    s.next_cell()      # overlapping pieces share no endpoint
    start, end = two_parts("gap")
    s.wire("merge_gap_1", start, (0, 17.78))
    s.wire("merge_gap_2", (0, 12.7), end)
    s.junction("junction_gap_1", (0, 17.78))
    s.junction("junction_gap_2", (0, 12.7))
    merge(keep_apart, "no_shared_endpoint", "merge_gap_1", "merge_gap_2")

    rows = (s.cell[0] + COLUMNS - 1) // COLUMNS
    text = ('(kicad_sch\n\t(version 20250114)\n\t(generator "eeschema")\n'
            '\t(generator_version "9.0")\n\t(uuid "%s")\n\t(paper "User" %s %s)\n'
            '\t(lib_symbols\n%s\n\t)\n%s\n\t(sheet_instances (path "/" (page "1")))\n)\n'
            % (ROOT_UUID, fmt(25.4 * 2 + COLUMNS * CELL), fmt(25.4 * 2 + rows * CELL),
               "\n".join(LIB_SYMBOLS), "\n".join(s.body)))
    manifest = {"junk": junk, "look_alikes": look_alikes,
                "merge": {"mergeable": mergeable, "keep_apart": keep_apart}}
    return text, json.dumps(manifest, indent=1) + "\n"


def main():
    text, manifest = build()
    os.makedirs(OUT_DIR, exist_ok=True)
    for fname, data in (("cleanup.kicad_sch", text), ("manifest.json", manifest)):
        with open(os.path.join(OUT_DIR, fname), "w", encoding="utf-8") as fh:
            fh.write(data)
        print("wrote", os.path.relpath(os.path.join(OUT_DIR, fname), REPO))


if __name__ == "__main__":
    main()
