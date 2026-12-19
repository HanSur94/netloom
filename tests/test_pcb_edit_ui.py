#!/usr/bin/env python3
"""assert tests for netloom.build_pcb_edit_argv (the only new python helper
behind POST /pcb-edit; the JS UI layer is not asserted here).

Run: python3 tests/test_pcb_edit_ui.py
"""
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts", "netloom"))
import netloom  # noqa: E402

TMP = BOARD = None
build = netloom.build_pcb_edit_argv
PY = sys.executable
SCRIPT = os.path.join(netloom.HERE, "pcb_edit.py")
U1 = "12345678-1234-1234-1234-123456789abc"
U2 = "abcdefab-cdef-abcd-efab-cdefabcdefab"


def setUpModule():
    global TMP, BOARD
    TMP = tempfile.mkdtemp(prefix="pcb-edit-ui-")
    BOARD = os.path.join(TMP, "demo.kicad_pcb")
    with open(BOARD, "w", encoding="utf-8") as fh:
        fh.write("(kicad_pcb)\n")
    os.makedirs(os.path.join(TMP, "sub"))


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


def tail(op, params, board="demo.kicad_pcb"):
    av = build(op, params, TMP, board)
    assert av is not None, (op, params)
    assert av[:3] == [PY, SCRIPT, BOARD], av
    return av[3:]


class TestBuildPcbEditArgv(unittest.TestCase):
    def test_parameterless_ops(self):
        # -- parameterless ops ---------------------------------------------------- #
        for op in ("items", "undo", "redo", "cleanup-loops"):
            assert tail(op, {}) == [op, "--json"], op

    def test_add_track(self):
        # -- add-track ------------------------------------------------------------ #
        assert tail("add-track", {"points": [[0, 0], [1.5, 0]], "net": "GND"}) == \
            ["add-track", "--points", "0,0 1.5,0", "--net", "GND", "--json"]
        assert tail("add-track", {"points": [[0, 0], [1, 1], [2, 1]], "net": "VCC",
                                  "layer": "B.Cu", "width": 0.25}) == \
            ["add-track", "--points", "0,0 1,1 2,1", "--net", "VCC",
             "--layer", "B.Cu", "--width", "0.25", "--json"]

    def test_add_via(self):
        # -- add-via -------------------------------------------------------------- #
        assert tail("add-via", {"at": [2, 3], "net": "GND"}) == \
            ["add-via", "--at", "2,3", "--net", "GND", "--json"]
        assert tail("add-via", {"at": [2.5, -3], "net": 7, "size": 0.8, "drill": 0.4,
                                "layers": ["F.Cu", "B.Cu"]}) == \
            ["add-via", "--at", "2.5,-3", "--net", "7", "--size", "0.8",
             "--drill", "0.4", "--layers", "F.Cu,B.Cu", "--json"]

    def test_move_delete(self):
        # -- move / delete -------------------------------------------------------- #
        assert tail("move-track-end", {"uuid": U1, "which": "end", "to": [4, 5]}) == \
            ["move-track-end", "--uuid", U1, "--which", "end", "--to", "4,5", "--json"]
        assert tail("move-segment", {"uuid": U1, "dx": -1.25, "dy": 0}) == \
            ["move-segment", "--uuid", U1, "--dx", "-1.25", "--dy", "0", "--json"]
        assert tail("delete-items", {"uuids": [U1, U2]}) == \
            ["delete-items", "--uuid", U1, "--uuid", U2, "--json"]

    def test_refusals(self):
        # -- refusals (trust boundary): everything malformed -> None --------------- #
        assert build("rm", {}, TMP, "demo.kicad_pcb") is None
        assert build("add-track --force", {}, TMP, "demo.kicad_pcb") is None
        assert build("add-track", {}, TMP, "demo.kicad_pcb") is None          # no points/net
        assert build("add-track", {"points": [[0, 0], [1, 0]]}, TMP, "demo.kicad_pcb") is None
        assert build("add-track", {"points": [[0, 0], [1, 0]], "net": ""}, TMP, "demo.kicad_pcb") is None
        assert build("add-track", {"points": [[0, 0], [1, 0]], "net": "-GND"}, TMP, "demo.kicad_pcb") is None
        assert build("add-track", {"points": [[0, 0], [1, 0]], "net": "G\nND"}, TMP, "demo.kicad_pcb") is None
        assert build("add-track", {"points": [[0, 0]], "net": "GND"}, TMP, "demo.kicad_pcb") is None
        assert build("add-track", {"points": [[0, 0], [1, 0], [2, 0]] * 40, "net": "GND"},
                     TMP, "demo.kicad_pcb") is None                          # polyline too long
        assert build("add-track", {"points": [[0, 0], [1e9, 0]], "net": "GND"},
                     TMP, "demo.kicad_pcb") is None                          # out of board range
        assert build("add-track", {"points": [["x", 0], [1, 0]], "net": "GND"},
                     TMP, "demo.kicad_pcb") is None                          # not numeric
        assert build("add-track", {"points": [[0, 0], [1, 0]], "net": "GND", "width": -1},
                     TMP, "demo.kicad_pcb") is None
        assert build("add-track", {"points": [[0, 0], [1, 0]], "net": "GND", "layer": "F.Cu;rm"},
                     TMP, "demo.kicad_pcb") is None
        assert build("add-via", {"at": [2, 3]}, TMP, "demo.kicad_pcb") is None
        assert build("add-via", {"at": [2, 3], "net": "GND", "layers": ["F.Cu", "../../etc"]},
                     TMP, "demo.kicad_pcb") is None
        assert build("move-track-end", {"uuid": "nope", "which": "end", "to": [0, 0]},
                     TMP, "demo.kicad_pcb") is None
        assert build("move-track-end", {"uuid": U1, "which": "middle", "to": [0, 0]},
                     TMP, "demo.kicad_pcb") is None
        assert build("move-track-end", {"uuid": U1, "which": "end"}, TMP, "demo.kicad_pcb") is None
        assert build("move-segment", {"uuid": U1, "dx": float("nan"), "dy": 0},
                     TMP, "demo.kicad_pcb") is None
        assert build("move-segment", {"uuid": U1, "dx": 1}, TMP, "demo.kicad_pcb") is None
        assert build("delete-items", {"uuids": []}, TMP, "demo.kicad_pcb") is None
        assert build("delete-items", {"uuids": [U1] * 40}, TMP, "demo.kicad_pcb") is None
        assert build("items", {}, TMP, "../demo.kicad_pcb") is None           # traversal
        assert build("items", {}, TMP, "sub/../../demo.kicad_pcb") is None    # traversal
        assert build("items", {}, TMP, "/etc/passwd") is None                 # absolute
        assert build("items", {}, TMP, "missing.kicad_pcb") is None           # absent
        assert build("items", {}, TMP, "") is None
        assert build("items", {}, TMP, "sub") is None                         # not a board


if __name__ == "__main__":
    result = unittest.main(argv=[sys.argv[0]], exit=False, verbosity=0).result
    if not result.wasSuccessful():
        sys.exit(1)
    print("test_pcb_edit_ui ok")
