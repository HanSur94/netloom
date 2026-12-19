#!/usr/bin/env python3
"""Checks for scripts/netloom/ir_drop.py (--deck-only paths; no ngspice needed)."""
import contextlib
import io
import json
import math
import os
import re
import sys
import shutil
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
import ir_drop  # noqa: E402

THIN = os.path.join(HERE, "fixtures", "ir_drop", "thin_trace.kicad_pcb")
ZONE = os.path.join(ROOT, "samples", "rc_led_zone", "rc_led_zone.kicad_pcb")
RHO = 1.72e-8

_SAVED_ROOTS = None


def setUpModule():
    global _SAVED_ROOTS
    _SAVED_ROOTS = os.environ.get("NETLOOM_ROOTS")
    os.environ["NETLOOM_ROOTS"] = ROOT


def tearDownModule():
    if _SAVED_ROOTS is None:
        os.environ.pop("NETLOOM_ROOTS", None)
    else:
        os.environ["NETLOOM_ROOTS"] = _SAVED_ROOTS


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = ir_drop.main(list(argv))
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


THIN_ARGS = [THIN, "--net", "+3V3", "--source", "J1.1", "--volts", "3.3",
             "--load", "R1.1=1", "--deck-only"]


class DeckOnlyTests(unittest.TestCase):
    def test_trace_resistance_matches_formula(self):
        code, out, _ = run_cli(*THIN_ARGS)
        self.assertEqual(code, 0)
        self.assertIn(".op", out.splitlines())
        self.assertIn(".options klu", out.splitlines())
        ohms = [float(m.group(1)) for m in re.finditer(r"^R\d+ \S+ \S+ (\S+)$", out, re.M)]
        self.assertEqual(len(ohms), 1)
        expected = RHO * 50e-3 / (0.2e-3 * 35e-6)
        self.assertAlmostEqual(expected, 0.123, delta=0.00123)
        self.assertAlmostEqual(ohms[0], expected, delta=expected * 0.01)

    def test_deck_has_source_and_load(self):
        _, out, _ = run_cli(*THIN_ARGS)
        self.assertRegex(out, r"(?m)^Vsrc src 0 DC 3\.3$")
        self.assertRegex(out, r"(?m)^I1 n1 0 DC 1$")

    def test_copper_thickness_from_stackup_is_reported(self):
        res = ir_drop.analyze(THIN, "+3V3", "J1.1", 3.3, {"R1.1": 1.0})
        self.assertEqual(res["copper"]["source"], "stackup")
        self.assertEqual(res["copper"]["thickness_um"], {"F.Cu": 35.0})
        _, out, _ = run_cli(*THIN_ARGS)
        self.assertIn("from stackup", out)

    def test_fallback_thickness_is_flagged(self):
        # the sample board has no stackup block
        res = ir_drop.analyze(ZONE, "+3V3", "J1.1", 3.3, {"C1.1": 0.1})
        self.assertEqual(res["copper"]["source"], "fallback")
        self.assertEqual(res["copper"]["thickness_um"]["F.Cu"], 35.0)
        _, out, _ = run_cli(ZONE, "--net", "+3V3", "--source", "J1.1", "--volts", "3.3",
                            "--load", "C1.1=0.1", "--deck-only")
        self.assertIn("FALLBACK", out)

    def test_json_output(self):
        code, out, _ = run_cli(*THIN_ARGS, "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["copper"]["source"], "stackup")
        self.assertIn(".op", data["deck"])

    def test_zone_net_notes_upper_bound(self):
        code, out, _ = run_cli(ZONE, "--net", "GND", "--source", "J1.2", "--volts", "3.3",
                               "--load", "D1.1=0.02", "--deck-only")
        self.assertEqual(code, 0)
        self.assertIn("zones not included: the drop shown is an upper bound", out)
        res = ir_drop.analyze(ZONE, "GND", "J1.2", 3.3, {"D1.1": 0.02})
        self.assertIn("zones not included: the drop shown is an upper bound", res["notes"])


class ViaTests(unittest.TestCase):
    def test_via_barrel_uses_annulus_area(self):
        d, t, length = 0.4, 0.025, 1.6
        area = math.pi * ((d + 2 * t) ** 2 - d ** 2) / 4 * 1e-6
        self.assertAlmostEqual(ir_drop.via_resistance(d, t, length),
                               RHO * length * 1e-3 / area, places=9)

    def test_via_connects_layers_in_deck(self):
        pcb = open(THIN).read()
        # F.Cu track to a via at x=125, B.Cu track on to R1, whose pad sits on B.Cu
        pcb = pcb.replace("(end 150 100)", "(end 125 100)")
        pcb = pcb.replace("\t(segment", '\t(via (at 125 100) (size 0.8) (drill 0.4) '
                          '(layers "F.Cu" "B.Cu") (net 1) (uuid "v1"))\n'
                          '\t(segment (start 125 100) (end 150 100) (width 0.2) '
                          '(layer "B.Cu") (net 1) (uuid "t2"))\n\t(segment', 1)
        head, _, tail = pcb.rpartition('(layers "F.Cu" "F.Mask" "F.Paste")')
        pcb = head + '(layers "B.Cu" "B.Mask" "B.Paste")' + tail
        res = ir_drop.build_deck(pcb, "+3V3", "J1.1", 3.3, {"R1.1": 1.0})
        kinds = sorted(r["item"].split()[0] for r in res["resistors"])
        self.assertEqual(kinds, ["track", "track", "via"])
        via = [r for r in res["resistors"] if r["item"].startswith("via")][0]
        self.assertAlmostEqual(via["ohms"], ir_drop.via_resistance(0.4, 0.035, 1.6), places=9)

    def test_via_wall_follows_stackup_copper_thickness(self):
        pcb = open(THIN).read().replace("(thickness 0.035)", "(thickness 0.07)")
        pcb = pcb.replace("(end 150 100)", "(end 125 100)")
        pcb = pcb.replace("\t(segment", '\t(via (at 125 100) (size 0.8) (drill 0.4) '
                          '(layers "F.Cu" "B.Cu") (net 1) (uuid "v1"))\n'
                          '\t(segment (start 125 100) (end 150 100) (width 0.2) '
                          '(layer "B.Cu") (net 1) (uuid "t2"))\n\t(segment', 1)
        head, _, tail = pcb.rpartition('(layers "F.Cu" "F.Mask" "F.Paste")')
        pcb = head + '(layers "B.Cu" "B.Mask" "B.Paste")' + tail
        res = ir_drop.build_deck(pcb, "+3V3", "J1.1", 3.3, {"R1.1": 1.0})
        via = [r for r in res["resistors"] if r["item"].startswith("via")][0]
        self.assertAlmostEqual(via["ohms"], ir_drop.via_resistance(0.4, 0.07, 1.6), places=9)

    def test_layer_helpers_use_physical_order(self):
        file_order = ["F.Cu", "B.Cu", "In1.Cu", "In2.Cu"]
        self.assertEqual(ir_drop._physical_order(file_order),
                         ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"])
        self.assertEqual(ir_drop._via_layers({"layers": ["F.Cu", "B.Cu"]}, file_order),
                         ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"])
        self.assertEqual(ir_drop._via_layers({"layers": ["F.Cu", "In1.Cu"]}, file_order),
                         ["F.Cu", "In1.Cu"])

    def test_four_layer_inner_track_between_through_vias(self):
        pcb = open(THIN).read()
        pcb = pcb.replace('\t\t(2 "B.Cu" signal)\n',
                          '\t\t(2 "B.Cu" signal)\n\t\t(4 "In1.Cu" signal)\n'
                          '\t\t(6 "In2.Cu" signal)\n', 1)
        # F.Cu 100->125, via, In2.Cu 125->140, via, F.Cu 140->150 (R1 pad)
        pcb = pcb.replace("(end 150 100)", "(end 125 100)")
        extra = ('\t(via (at 125 100) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") '
                 '(net 1) (uuid "v1"))\n'
                 '\t(segment (start 125 100) (end 140 100) (width 0.2) (layer "In2.Cu") '
                 '(net 1) (uuid "t2"))\n'
                 '\t(via (at 140 100) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") '
                 '(net 1) (uuid "v2"))\n'
                 '\t(segment (start 140 100) (end 150 100) (width 0.2) (layer "F.Cu") '
                 '(net 1) (uuid "t3"))\n')
        pcb = pcb.replace("\t(segment", extra + "\t(segment", 1)
        res = ir_drop.build_deck(pcb, "+3V3", "J1.1", 3.3, {"R1.1": 1.0})
        vias = [r for r in res["resistors"] if r["item"].startswith("via v1")]
        self.assertEqual(len(vias), 3)   # F-In1, In1-In2, In2-B
        for r in vias:
            self.assertAlmostEqual(r["ohms"], ir_drop.via_resistance(0.4, 0.035, 1.6 / 3),
                                   places=9)
        self.assertAlmostEqual(sum(r["ohms"] for r in vias),
                               ir_drop.via_resistance(0.4, 0.035, 1.6), places=6)
        self.assertTrue(any(r["item"].startswith("track t2") for r in res["resistors"]))


class RotatedPadTests(unittest.TestCase):
    def test_track_ending_inside_rotated_pad_joins_it(self):
        # KiCad writes the pad angle with the footprint rotation already included:
        # footprint at 90 deg -> pad (at 0 0 90). The pad is 1 x 1.45, so its long
        # axis lies along X; a track ending 0.6 mm short of the centre is inside it.
        pcb = open(THIN).read()
        pcb = pcb.replace("(at 150 100)", "(at 150 100 90)")
        head, _, tail = pcb.rpartition("(at 0 0)\n\t\t\t(size 1 1)")
        pcb = head + "(at 0 0 90)\n\t\t\t(size 1 1.45)" + tail
        pcb = pcb.replace("(end 150 100)", "(end 149.4 100)")
        res = ir_drop.build_deck(pcb, "+3V3", "J1.1", 3.3, {"R1.1": 1.0})
        self.assertEqual(len(res["resistors"]), 1)
        self.assertAlmostEqual(res["resistors"][0]["ohms"],
                               RHO * 49.4e-3 / (0.2e-3 * 35e-6), delta=0.002)


class RejectTests(unittest.TestCase):
    def check(self, args, text):
        code, _, err = run_cli(*args)
        self.assertNotEqual(code, 0)
        self.assertIn(text, err)

    def test_unknown_net(self):
        self.check([THIN, "--net", "NOPE", "--source", "J1.1", "--volts", "3.3",
                    "--load", "R1.1=1", "--deck-only"], "unknown net 'NOPE'")

    def test_source_not_on_net(self):
        self.check([THIN, "--net", "+3V3", "--source", "J9.1", "--volts", "3.3",
                    "--load", "R1.1=1", "--deck-only"], "source pad J9.1 is not on net +3V3")

    def test_load_not_on_net(self):
        self.check([THIN, "--net", "+3V3", "--source", "J1.1", "--volts", "3.3",
                    "--load", "R9.1=1", "--deck-only"], "load pad R9.1 is not on net +3V3")


class LegacyFormatTest(unittest.TestCase):
    def test_fp_text_reference_gives_pad_ids(self):
        legacy = os.path.join(HERE, "fixtures", "kicad5", "demo.kicad_pcb")
        with open(legacy, encoding="utf-8") as fh:
            ids = {p["id"] for p in ir_drop.parse_board(fh.read())["pads"]}
        self.assertTrue(ids)
        self.assertFalse([i for i in ids if i.startswith("None.")], ids)
        self.assertIn("R1.1", ids)


FULL_ARGS = [THIN, "--net", "+3V3", "--source", "J1.1", "--volts", "3.3", "--load", "R1.1=1"]
HAVE_NGSPICE = shutil.which("ngspice") is not None


@unittest.skipUnless(HAVE_NGSPICE, "ngspice not installed (brew install ngspice)")
class SolveTests(unittest.TestCase):
    def test_report_for_thin_trace(self):
        rep = ir_drop.solve(THIN, "+3V3", "J1.1", 3.3, {"R1.1": 1.0})
        load = rep["loads"][0]
        self.assertEqual(load["pad"], "R1.1")
        self.assertAlmostEqual(load["volts"], 3.177, delta=0.002)
        self.assertAlmostEqual(load["drop_mv"], 123, delta=2)
        self.assertTrue(load["over_limit"])
        self.assertAlmostEqual(rep["limit_mv"], 66, delta=0.01)
        self.assertEqual(rep["worst_load"], "R1.1")
        self.assertEqual(rep["copper"]["source"], "stackup")
        dens = rep["highest_current_density"]
        self.assertAlmostEqual(dens["a_per_mm2"], 1 / (0.2 * 0.035), delta=0.5)
        fix = rep["correction"]
        self.assertEqual(fix["op"], "set-track-width")
        self.assertEqual(fix["args"]["ids"], [dens["track"]])
        self.assertEqual(fix["args"]["width"], 0.4)
        self.assertAlmostEqual(fix["new_drop_mv"], 61, delta=1)

    def test_text_report_uses_round_millivolts(self):
        text = ir_drop.format_report(ir_drop.solve(THIN, "+3V3", "J1.1", 3.3, {"R1.1": 1.0}))
        self.assertIn("3.177 V", text)
        self.assertIn("drop 123 mV", text)
        self.assertIn("limit 66 mV", text)
        self.assertRegex(text, r"drop 61\.\d\d mV after re-solve")
        self.assertIn("copper with highest current density", text)

    def test_fix_is_smallest_width_and_resolved(self):
        # 0.35 mm would give ~70 mV: too much; 0.40 is the first grid step below 66 mV
        rep = ir_drop.solve(THIN, "+3V3", "J1.1", 3.3, {"R1.1": 1.0})
        self.assertLess(rep["correction"]["new_drop_mv"], rep["limit_mv"])
        res = ir_drop.analyze(THIN, "+3V3", "J1.1", 3.3, {"R1.1": 1.0},
                              {rep["highest_current_density"]["track"]: 0.35})
        with __import__("tempfile").TemporaryDirectory() as d:
            rows, _, _ = ir_drop._evaluate(res, shutil.which("ngspice"), d)
        self.assertGreater(rows[0]["drop_mv"], rep["limit_mv"])

    def test_split_trace_fix_covers_every_segment(self):
        import tempfile
        text = open(THIN, encoding="utf-8").read()
        text = text.replace("(start 100 100)\n\t\t(end 150 100)",
                            "(start 100 100)\n\t\t(end 125 100)")
        seg = re.search(r"\t\(segment.*?\n\t\)\n", text, re.S).group(0)
        second = seg.replace("(start 100 100)", "(start 125 100)").replace(
            "(end 125 100)", "(end 150 100)")
        second = re.sub(r"\(uuid \"[^\"]+\"\)", '(uuid "00000000-0000-4000-8000-000000000099")',
                        second)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "split.kicad_pcb")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text.replace(seg, seg + second))
            rep = ir_drop.solve(path, "+3V3", "J1.1", 3.3, {"R1.1": 1.0})
        fix = rep["correction"]
        self.assertEqual(len(fix["args"]["ids"]), 2)
        self.assertEqual(fix["args"]["width"], 0.4)
        self.assertAlmostEqual(fix["new_drop_mv"], 61, delta=1)

    def test_within_limit_has_no_correction(self):
        rep = ir_drop.solve(THIN, "+3V3", "J1.1", 3.3, {"R1.1": 0.4})
        self.assertFalse(rep["loads"][0]["over_limit"])
        self.assertIsNone(rep["correction"])

    def test_no_width_reaches_limit_gives_note(self):
        # 100 A: even 10 mm of 35 um copper drops far more than 2 %
        rep = ir_drop.solve(THIN, "+3V3", "J1.1", 3.3, {"R1.1": 100.0})
        self.assertIsNone(rep["correction"])
        self.assertTrue(any("no width up to 10 mm" in n for n in rep["notes"]))

    def test_cli_matches_function(self):
        code, out, _ = run_cli(*FULL_ARGS, "--json")
        self.assertEqual(code, 0)
        rep = ir_drop.solve(THIN, "+3V3", "J1.1", 3.3, {"R1.1": 1.0})
        self.assertEqual(json.loads(out), json.loads(json.dumps(rep)))

    def test_text_report_names_thickness_and_fix(self):
        code, out, _ = run_cli(*FULL_ARGS)
        self.assertEqual(code, 0)
        self.assertIn("from stackup", out)
        self.assertIn("OVER LIMIT", out)
        self.assertIn('"op": "set-track-width"', out)

    def test_small_drop_keeps_decimals_in_text(self):
        zone = os.path.join(ROOT, "samples", "rc_led_zone", "rc_led_zone.kicad_pcb")
        text = ir_drop.format_report(ir_drop.solve(zone, "GND", "J1.2", 3.3, {"D1.1": 0.01}))
        self.assertNotIn("drop 0 mV", text)
        self.assertIn("zones not included: the drop shown is an upper bound", text)

    def test_text_report_flags_fallback(self):
        code, out, _ = run_cli(ZONE, "--net", "+3V3", "--source", "J1.1", "--volts", "3.3",
                               "--load", "C1.1=0.01")
        self.assertEqual(code, 0)
        self.assertIn("FALLBACK", out)


@unittest.skipUnless(HAVE_NGSPICE, "ngspice not installed (brew install ngspice)")
class PrecisionTests(unittest.TestCase):
    def test_small_load_current_is_not_inflated_by_rounding(self):
        zone = os.path.join(ROOT, "samples", "rc_led_zone", "rc_led_zone.kicad_pcb")
        rep = ir_drop.solve(zone, "GND", "J1.2", 3.3, {"D1.1": 0.01})
        self.assertAlmostEqual(rep["highest_current_density"]["current_a"], 0.01, delta=1e-6)


class MissingNgspiceTests(unittest.TestCase):
    def test_full_run_needs_ngspice(self):
        env = {k: v for k, v in os.environ.items() if k != "NETLOOM_NGSPICE"}
        env["PATH"] = ""
        with mock.patch.dict(os.environ, env, clear=True):
            code, _, err = run_cli(*FULL_ARGS)
        self.assertNotEqual(code, 0)
        self.assertIn("ngspice", err)
        self.assertIn("brew install ngspice", err)
        self.assertIn("needs ngspice", err)


def make_board(pads=(("J1", 100, 100, "F.Cu"), ("R1", 150, 100, "F.Cu")), items=(), thickness=0.035):
    """Board text on the thin_trace header: pads are (ref, x, y, layer), items raw s-expr."""
    text = open(THIN, encoding="utf-8").read()
    head = text[:text.index("\t(footprint")]
    head = head.replace("(thickness 0.035)", "(thickness %g)" % thickness)
    body = ""
    for i, (ref, x, y, layer) in enumerate(pads):
        body += ('\t(footprint "TestPoint:Pad_1mm" (layer "F.Cu") (uuid "f%d") (at %g %g)\n'
                 '\t\t(property "Reference" "%s" (at 0 -2 0) (layer "F.SilkS") (uuid "p%d"))\n'
                 '\t\t(pad "1" smd rect (at 0 0) (size 1 1) (layers "%s") (net 1 "+3V3") '
                 '(uuid "pad%d"))\n\t)\n' % (i, x, y, ref, i, layer, i))
    return head + body + "".join("\t" + it + "\n" for it in items) + ")\n"


def seg(uuid, x0, y0, x1, y1, w=0.2, layer="F.Cu"):
    return ('(segment (start %g %g) (end %g %g) (width %g) (layer "%s") (net 1) (uuid "%s"))'
            % (x0, y0, x1, y1, w, layer, uuid))


def via(uuid, x, y, drill=0.4):
    return ('(via (at %g %g) (size 0.8) (drill %g) (layers "F.Cu" "B.Cu") (net 1) (uuid "%s"))'
            % (x, y, drill, uuid))


class GeometryTests(unittest.TestCase):
    """Arcs and pads/vias sitting on the body of a track (no ngspice needed)."""

    def test_arc_track_has_arc_length(self):
        # quarter circle of radius 50 around (100,150): (100,100) -> (150,150)
        m = 50 * math.sin(math.radians(45))
        arc = ('(arc (start 100 100) (mid %f %f) (end 150 150) (width 0.2) (layer "F.Cu") '
               '(net 1) (uuid "a1"))' % (100 + m, 150 - 50 * math.cos(math.radians(45))))
        pcb = make_board((("J1", 100, 100, "F.Cu"), ("R1", 150, 150, "F.Cu")), [arc])
        res = ir_drop.build_deck(pcb, "+3V3", "J1.1", 3.3, {"R1.1": 1.0})
        self.assertEqual(len(res["resistors"]), 1)
        self.assertAlmostEqual(res["resistors"][0]["ohms"],
                               RHO * (50 * math.pi / 2) * 1e-3 / (0.2e-3 * 35e-6), delta=0.002)

    def test_arc_either_direction_gives_same_length(self):
        # the same quarter circle written end to start: (150,150) -> (100,100)
        m = 50 * math.sin(math.radians(45))
        arc = ('(arc (start 150 150) (mid %f %f) (end 100 100) (width 0.2) (layer "F.Cu") '
               '(net 1) (uuid "a1"))' % (100 + m, 150 - 50 * math.cos(math.radians(45))))
        pcb = make_board((("J1", 100, 100, "F.Cu"), ("R1", 150, 150, "F.Cu")), [arc])
        res = ir_drop.build_deck(pcb, "+3V3", "J1.1", 3.3, {"R1.1": 1.0})
        self.assertAlmostEqual(res["resistors"][0]["ohms"],
                               RHO * (50 * math.pi / 2) * 1e-3 / (0.2e-3 * 35e-6), delta=0.002)

    def test_pad_on_track_body_splits_it(self):
        pcb = make_board((("J1", 100, 100, "F.Cu"), ("R1", 125, 100, "F.Cu")),
                         [seg("t1", 100, 100, 150, 100)])
        res = ir_drop.build_deck(pcb, "+3V3", "J1.1", 3.3, {"R1.1": 1.0})
        ohms = [r["ohms"] for r in res["resistors"] if r["item"].startswith("track")]
        self.assertEqual(len(ohms), 2)      # J1..R1 and the dead-end stub beyond R1
        self.assertAlmostEqual(ohms[0], RHO * 25e-3 / (0.2e-3 * 35e-6), delta=0.002)
        self.assertAlmostEqual(ohms[1], RHO * 25e-3 / (0.2e-3 * 35e-6), delta=0.002)

    def test_via_on_track_body_connects(self):
        pcb = make_board((("J1", 100, 100, "F.Cu"), ("R1", 150, 100, "B.Cu")),
                         [seg("t1", 100, 100, 150, 100), via("v1", 125, 100),
                          seg("t2", 125, 100, 150, 100, layer="B.Cu")])
        res = ir_drop.build_deck(pcb, "+3V3", "J1.1", 3.3, {"R1.1": 1.0})
        self.assertEqual(sorted(r["item"].split()[0] for r in res["resistors"]),
                         ["track", "track", "track", "via"])   # F.Cu split at the via + B.Cu


class DeckValidityTests(unittest.TestCase):
    CARD = re.compile(r"^(\*|[VRIB]\S* |\.(op|options|end)\b)")

    def test_every_deck_only_line_is_comment_or_card(self):
        for args in (THIN_ARGS,
                     [ZONE, "--net", "GND", "--source", "J1.2", "--volts", "3.3",
                      "--load", "D1.1=0.02", "--deck-only"],
                     [ZONE, "--net", "+3V3", "--source", "J1.1", "--volts", "3.3",
                      "--load", "C1.1=0.01", "--deck-only"]):
            code, out, _ = run_cli(*args)
            self.assertEqual(code, 0)
            for line in filter(None, out.splitlines()):
                self.assertRegex(line, self.CARD, line)

    @unittest.skipUnless(shutil.which("ngspice"), "ngspice not installed (brew install ngspice)")
    def test_zone_sample_deck_runs_in_ngspice(self):
        import subprocess
        import tempfile
        _, out, _ = run_cli(ZONE, "--net", "GND", "--source", "J1.2", "--volts", "3.3",
                            "--load", "D1.1=0.02", "--deck-only")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "z.cir")
            with open(path, "w") as fh:
                fh.write(out)
            proc = subprocess.run(["ngspice", "-b", path], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0)
        self.assertNotIn("Error", proc.stdout + proc.stderr)


class NoExitTests(unittest.TestCase):
    def test_solve_raises_instead_of_exiting_without_ngspice(self):
        env = {k: v for k, v in os.environ.items() if k != "NETLOOM_NGSPICE"}
        env["PATH"] = ""
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ir_drop.IrDropError) as cm:
                ir_drop.solve(THIN, "+3V3", "J1.1", 3.3, {"R1.1": 1.0})
        self.assertEqual(cm.exception.code, "tool_missing")
        self.assertIn("brew install ngspice", str(cm.exception))

    def test_cli_exit_code_is_4_without_ngspice(self):
        env = {k: v for k, v in os.environ.items() if k != "NETLOOM_NGSPICE"}
        env["PATH"] = ""
        with mock.patch.dict(os.environ, env, clear=True):
            code, _, _ = run_cli(*FULL_ARGS)
        self.assertEqual(code, 4)


class FormatTests(unittest.TestCase):
    def test_resolved_drop_keeps_two_decimals(self):
        rep = {"net": "N", "source": "J1.1", "volts": 3.3, "limit_mv": 66.0,
               "copper": {"source": "stackup", "thickness_um": {"F.Cu": 35.0}},
               "loads": [], "worst_load": "R1.1", "notes": [], "highest_current_density": None,
               "correction": {"op": "set-track-width", "args": {"ids": ["a"], "width": 0.4},
                              "old_width_mm": 0.2, "new_drop_mv": 65.98}}
        self.assertIn("65.98 mV", ir_drop.format_report(rep))


@unittest.skipUnless(HAVE_NGSPICE, "ngspice not installed (brew install ngspice)")
class PathFixTests(unittest.TestCase):
    def solve_board(self, pcb, loads):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "b.kicad_pcb")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(pcb)
            return ir_drop.solve(path, "+3V3", "J1.1", 3.3, loads)

    def check_fix(self, rep, n_ids, max_width):
        fix = rep["correction"]
        self.assertIsNotNone(fix, rep["notes"])
        self.assertEqual(fix["op"], "set-track-width")
        self.assertEqual(len(fix["args"]["ids"]), n_ids)
        self.assertLessEqual(fix["args"]["width"], max_width)
        self.assertLessEqual(fix["new_drop_mv"], rep["limit_mv"])

    def test_chain_of_two_loads_widens_both_segments(self):
        pcb = make_board((("J1", 100, 100, "F.Cu"), ("R2", 125, 100, "F.Cu"),
                          ("R1", 150, 100, "F.Cu")),
                         [seg("t1", 100, 100, 125, 100), seg("t2", 125, 100, 150, 100)])
        rep = self.solve_board(pcb, {"R1.1": 1.0, "R2.1": 1.0})
        self.assertEqual(rep["worst_load"], "R1.1")
        self.check_fix(rep, 2, 1.0)
        self.assertEqual(sorted(rep["correction"]["args"]["ids"]), ["t1", "t2"])

    def test_via_path_widens_tracks_on_both_layers(self):
        pcb = make_board((("J1", 100, 100, "F.Cu"), ("R1", 150, 100, "B.Cu")),
                         [seg("t1", 100, 100, 125, 100), via("v1", 125, 100),
                          seg("t2", 125, 100, 150, 100, layer="B.Cu")])
        rep = self.solve_board(pcb, {"R1.1": 1.0})
        self.check_fix(rep, 2, 1.0)

    def test_short_hot_stub_and_long_track_are_widened_together(self):
        pcb = make_board((("J1", 100, 100, "F.Cu"), ("R1", 150, 100, "F.Cu")),
                         [seg("stub", 100, 100, 101, 100, w=0.1),
                          seg("long", 101, 100, 150, 100, w=0.2)])
        rep = self.solve_board(pcb, {"R1.1": 1.0})
        self.assertEqual(rep["highest_current_density"]["track"], "stub")
        self.check_fix(rep, 2, 0.6)

    def test_wider_track_on_path_is_not_narrowed(self):
        pcb = make_board((("J1", 100, 100, "F.Cu"), ("R1", 150, 100, "F.Cu")),
                         [seg("wide", 100, 100, 101, 100, w=3.0),
                          seg("long", 101, 100, 150, 100, w=0.2)])
        rep = self.solve_board(pcb, {"R1.1": 1.0})
        self.assertEqual(rep["correction"]["args"]["ids"], ["long"])

    def test_arc_board_solves(self):
        m = 50 * math.sin(math.radians(45))
        arc = ('(arc (start 100 100) (mid %f %f) (end 150 150) (width 0.2) (layer "F.Cu") '
               '(net 1) (uuid "a1"))' % (100 + m, 150 - 50 * math.cos(math.radians(45))))
        pcb = make_board((("J1", 100, 100, "F.Cu"), ("R1", 150, 150, "F.Cu")), [arc])
        rep = self.solve_board(pcb, {"R1.1": 0.5})
        self.assertAlmostEqual(rep["loads"][0]["drop_mv"],
                               0.5 * RHO * (50 * math.pi / 2) * 1e-3 / (0.2e-3 * 35e-6) * 1000,
                               delta=1)
        self.assertEqual(rep["correction"]["args"]["ids"], ["a1"])

    def test_via_can_be_the_highest_density_copper(self):
        pcb = make_board((("J1", 100, 100, "F.Cu"), ("R1", 150, 100, "B.Cu")),
                         [seg("t1", 100, 100, 125, 100, w=1.0), via("v1", 125, 100, drill=0.1),
                          seg("t2", 125, 100, 150, 100, w=1.0, layer="B.Cu")])
        rep = self.solve_board(pcb, {"R1.1": 0.5})
        dens = rep["highest_current_density"]
        self.assertEqual((dens["kind"], dens["via"]), ("via", "v1"))
        self.assertIn("via v1", ir_drop.format_report(rep))


class LegacyTstampTest(unittest.TestCase):
    def test_segment_with_tstamp_only_keeps_identity(self):
        with open(THIN) as f:
            text = f.read()
        text = re.sub(r"\(uuid \"?(00000000-0000-4000-8000-000000000031)\"?\)",
                      r"(tstamp \1)", text)
        self.assertIn("(tstamp 00000000-0000-4000-8000-000000000031)", text)
        board = ir_drop.parse_board(text)
        self.assertEqual([t["uuid"] for t in board["tracks"]],
                         ["00000000-0000-4000-8000-000000000031"])


if __name__ == "__main__":
    unittest.main()


class SolveDeckResourceSummary(unittest.TestCase):
    """Debian/Ubuntu ngspice appends 'Stack = 0 bytes' style lines to the batch log."""

    LOG = ("Circuit: ir drop\n\nNode                                  Voltage\n"
           "----                                  -------\n"
           "  src                                   5\n  n1                                    4.98\n\n"
           "Total analysis time (seconds) = 4.4541E-05\n"
           "Text (code) pages =    5.992 MB.\nStack = 0 bytes.\n"
           "Library pages =    3.051 MB.\n")

    def test_op_table_wins_over_resource_lines(self):
        import tempfile

        def fake_run(cmd, **kw):
            with open(cmd[cmd.index("-o") + 1], "w") as fh:
                fh.write(self.LOG)
            return mock.Mock(returncode=0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(ir_drop.subprocess, "run", fake_run):
            volts = ir_drop.solve_deck("* deck\n.end\n", "ngspice", d)
        self.assertEqual(volts["src"], 5.0)
        self.assertAlmostEqual(volts["n1"], 4.98)
