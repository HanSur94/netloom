"""return_path: fast tracks over gaps in their GND/power reference plane."""

import ast
import json
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "netloom", "return_path.py")
FIX = os.path.join(ROOT, "tests", "fixtures", "return_path")


def run(pcb, *extra):
    p = subprocess.run([sys.executable, SCRIPT, pcb, "--json", *extra],
                       capture_output=True, text=True)
    return p.returncode, json.loads(p.stdout), p.stdout + p.stderr


def copy_fixture(tmp_path, name="clock_slot"):
    for ext in (".kicad_pcb", ".kicad_pro"):
        shutil.copy(os.path.join(FIX, name + ext), tmp_path / ("b" + ext))
    return str(tmp_path / "b.kicad_pcb")


def test_slot_reports_one_finding():
    code, out, _ = run(os.path.join(FIX, "clock_slot.kicad_pcb"))
    assert code == 1
    assert len(out["violations"]) == 1
    v = out["violations"][0]
    assert v["type"] == "return_path_gap"
    assert v["severity"] == "warning"
    assert "CLK" in v["description"] and "B.Cu" in v["description"]
    assert "2.9 mm" in v["description"]   # gap samples x=18.6..21.4
    pos = v["items"][0]["pos"]
    assert abs(pos["x"] - 20) <= 0.5 and abs(pos["y"] - 10) <= 0.5
    assert out["counts"] == {"error": 0, "warning": 1}


def test_split_track_is_one_run(tmp_path):
    pcb = copy_fixture(tmp_path)
    text = open(pcb).read()
    old = "(segment (start 10 10) (end 30 10) (width 0.2)"
    assert old in text
    text = text.replace(
        old,
        "(segment (start 10 10) (end 20 10) (width 0.2) (layer \"F.Cu\") (net 2))\n"
        "  (segment (start 20 10) (end 30 10) (width 0.2)")
    open(pcb, "w").write(text)
    code, out, _ = run(pcb)
    assert code == 1
    assert len(out["violations"]) == 1
    v = out["violations"][0]
    assert "2.9 mm" in v["description"]
    pos = v["items"][0]["pos"]
    assert abs(pos["x"] - 20) <= 0.5 and abs(pos["y"] - 10) <= 0.5


def test_solid_is_clean():
    code, out, _ = run(os.path.join(FIX, "clock_solid.kicad_pcb"))
    assert code == 0
    assert out["violations"] == []


def test_no_fast_class(tmp_path):
    pcb = copy_fixture(tmp_path)
    pro = tmp_path / "b.kicad_pro"
    data = json.loads(pro.read_text())
    data["netloom"]["fast_net_classes"] = []
    pro.write_text(json.dumps(data))
    code, out, _ = run(pcb)
    assert code == 0
    assert out["violations"] == []
    assert "no net class is marked fast" in out["message"]


def test_unfilled_zones(tmp_path):
    pcb = copy_fixture(tmp_path)
    text = open(pcb).read()
    start = text.index("(filled_polygon")
    depth, i = 0, start
    while True:
        depth += {"(": 1, ")": -1}.get(text[i], 0)
        i += 1
        if depth == 0:
            break
    open(pcb, "w").write(text[:start] + text[i:])
    code, out, raw = run(pcb)
    assert code == 2
    assert "violations" not in out
    assert "refill zones" in out["error"]


def test_stitching_capacitor_note(tmp_path):
    pcb = copy_fixture(tmp_path)
    text = open(pcb).read()
    cap = '''  (footprint "C_0603" (layer "F.Cu") (at 20 11.5)
    (property "Reference" "C1" (at 0 0))
    (pad "1" smd rect (at -0.8 0) (size 0.8 0.9) (layers "F.Cu") (net 1 "GND"))
    (pad "2" smd rect (at 0.8 0) (size 0.8 0.9) (layers "F.Cu") (net 3 "+3V3"))
  )
'''
    open(pcb, "w").write(text.rstrip()[:-1] + cap + ")\n")
    code, out, _ = run(pcb)
    assert code == 1
    assert len(out["violations"]) == 1
    assert "stitching capacitor" in out["violations"][0]["description"]
    assert "may make it acceptable" in out["violations"][0]["description"]


def test_far_capacitor_is_ignored(tmp_path):
    pcb = copy_fixture(tmp_path)
    text = open(pcb).read()
    cap = '''  (footprint "C_0603" (layer "F.Cu") (at 20 16)
    (property "Reference" "C1" (at 0 0))
    (pad "1" smd rect (at -0.8 0) (size 0.8 0.9) (layers "F.Cu") (net 1 "GND"))
    (pad "2" smd rect (at 0.8 0) (size 0.8 0.9) (layers "F.Cu") (net 3 "+3V3"))
  )
'''
    open(pcb, "w").write(text.rstrip()[:-1] + cap + ")\n")
    _, out, _ = run(pcb)
    assert "stitching" not in out["violations"][0]["description"]


def test_bad_board_exits_2(tmp_path):
    bad = tmp_path / "x.kicad_pcb"
    bad.write_text("(kicad_pcb (layers")
    code, out, _ = run(str(bad))
    assert code == 2 and "error" in out


def test_stdlib_only():
    tree = ast.parse(open(SCRIPT).read())
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            mods.add((n.module or "").split(".")[0])
    assert mods and mods <= set(sys.stdlib_module_names)


def test_docstring_documents_contract():
    doc = ast.get_docstring(ast.parse(open(SCRIPT).read()))
    for needle in ("Usage", "--json", "Exit codes", "kicad-happy", "MIT"):
        assert needle in doc
