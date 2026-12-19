#!/usr/bin/env python3
"""assert checks for kicad_tools.py routing/interaction verbs.

python3 tests/test_kicad_routing.py

Works on a temp copy of demos/live-demo - the demo project is never mutated.
"""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "scripts", "netloom"))
import kicad_tools as kt  # noqa: E402


def temp_copy():
    src = os.path.join(kt.REPO_DIR, "demos", "live-demo")
    tmp = tempfile.mkdtemp(prefix="kicad-routing-test-")
    os.environ["NETLOOM_ROOTS"] = tmp + os.pathsep + os.environ.get("NETLOOM_ROOTS", "")
    dst = os.path.join(tmp, "live-demo")
    shutil.copytree(src, dst)
    return tmp, dst


def exits(fn, *args):
    try:
        fn(*args)
    except SystemExit as exc:
        return exc.code
    raise AssertionError("expected SystemExit from %s%r" % (fn.__name__, args))


def fmt(v):
    return "%.4f" % v


def main():
    tmp, project = temp_copy()
    try:
        # board_bbox: the canvas scene description
        bbox, _rc = kt.h_board_bbox(project, [])
        assert bbox["count"] == 12 and len(bbox["components"]) == 12, bbox
        assert {"x1_mm", "y1_mm", "x2_mm", "y2_mm"} <= set(bbox["bbox"]), bbox
        assert bbox["bbox"]["x2_mm"] > bbox["bbox"]["x1_mm"], bbox
        for c in bbox["components"]:
            assert {"ref", "x_mm", "y_mm", "rotation_deg", "side"} <= set(c), c

        # copper goes up clear of the outline so hit_test is unambiguous
        x0 = round(bbox["bbox"]["x2_mm"] + 2.0, 4)
        y0 = round(bbox["bbox"]["y1_mm"] + 2.0, 4)
        x1 = round(x0 + 5.0, 4)

        # add_track + .bak- backup convention
        trk, _rc = kt.h_add_track(project, [fmt(x0), fmt(y0), fmt(x1), fmt(y0),
                                            "0.25", "F.Cu"])
        assert trk["added"] == {"kind": "segment", "layer": "F.Cu", "width_mm": 0.25,
                                "start": [x0, y0], "end": [x1, y0]}, trk
        assert os.path.exists(kt.board_of(project) + ".bak-add_track")

        # hit_test at the midpoint finds the new segment at distance 0
        ht, _rc = kt.h_hit_test(project, [fmt(round((x0 + x1) / 2, 4)), fmt(y0)])
        assert ht["hit"] == "track" and ht["track"]["kind"] == "segment", ht
        assert ht["track"]["distance_mm"] < 1e-3, ht
        assert ht["track"]["layer"] == "F.Cu" and ht["track"]["width_mm"] == 0.25, ht

        # add_via lands as a via, hit_test reports it
        vy = round(y0 + 5.0, 4)
        via, _rc = kt.h_add_via(project, [fmt(x0), fmt(vy), "0.8", "0.4"])
        assert via["added"]["kind"] == "via", via
        assert os.path.exists(kt.board_of(project) + ".bak-add_via")
        ht, _rc = kt.h_hit_test(project, [fmt(x0), fmt(vy)])
        assert ht["hit"] == "track" and ht["track"]["kind"] == "via", ht
        assert ht["track"]["distance_mm"] < 1e-3, ht
        assert ht["track"]["size_mm"] == 0.8 and ht["track"]["drill_mm"] == 0.4, ht

        # hit_test on bare board area still reports nearest with distances
        ht, _rc = kt.h_hit_test(project, ["0", "0"])
        assert ht["pad"] is not None and ht["pad"]["distance_mm"] > 0, ht
        assert ht["pad"]["ref"] and ht["pad"]["net"] is not None, ht

        # delete_track removes segments within 0.05mm of the point, exactly once
        d, _rc = kt.h_delete_track(project, [fmt(round((x0 + x1) / 2, 4)), fmt(y0)])
        assert d["deleted"] == 1 and d["tol_mm"] == 0.05, d
        assert os.path.exists(kt.board_of(project) + ".bak-del_track")
        d, _rc = kt.h_delete_track(project, [fmt(round((x0 + x1) / 2, 4)), fmt(y0)])
        assert d["deleted"] == 0, d

        # place_component: exact position + absolute rotation, visible in bbox
        ref = bbox["components"][0]["ref"]
        py = round(y0 + 10.0, 4)
        placed, _rc = kt.h_place_component(project, [ref, fmt(x0), fmt(py), "90"])
        assert placed["placed"]["ref"] == ref, placed
        assert abs(placed["placed"]["x_mm"] - x0) < 1e-3, placed
        assert abs(placed["placed"]["y_mm"] - py) < 1e-3, placed
        assert abs(placed["placed"]["rotation_deg"] - 90) < 0.01, placed
        assert os.path.exists(kt.board_of(project) + ".bak-place")
        bbox, _rc = kt.h_board_bbox(project, [])
        row = [c for c in bbox["components"] if c["ref"] == ref][0]
        assert abs(row["x_mm"] - x0) < 1e-3 and abs(row["y_mm"] - py) < 1e-3, row
        assert abs(row["rotation_deg"] - 90) < 0.01, row

        # CLI dispatch end to end: one JSON object with the verb echoed
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = kt.main(["hit_test", project, fmt(x0), fmt(vy)])
        assert rc == 0, rc
        data = json.loads(out.getvalue())
        assert data["verb"] == "hit_test" and data["track"]["kind"] == "via", data

        # usage guards (trust boundary): bad layer / short argv / bad size
        assert exits(kt.h_add_track, project,
                     ["1", "2", "3", "4", "0.2", "In1.Cu"]) == 2
        assert exits(kt.h_add_track, project, ["1"]) == 2
        assert exits(kt.h_add_via, project, ["1", "2", "-0.8", "0.4"]) == 2
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("PASS")


if __name__ == "__main__":
    main()
