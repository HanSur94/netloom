"""Per-footprint 3D model transform in the board document."""

import hashlib
import json
import os
import shutil
import struct
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import pcb_model  # noqa: E402
import view_api_v1  # noqa: E402
import view_commands as vc  # noqa: E402
from netloomcore import library  # noqa: E402
from netloomcore.board import document  # noqa: E402

SAMPLE = os.path.join(ROOT, "samples", "rc_led", "rc_led.kicad_pcb")
HAVE_CLI = bool(shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI"))


def _fps(path):
    doc, _ = document.load_document(path)
    return {f["ref"]: f for f in doc["footprints"]}


def _sample_copy(tmp_path, transform):
    with open(SAMPLE, encoding="utf-8") as fh:
        text = fh.read()
    dst = tmp_path / "b.kicad_pcb"
    dst.write_text(transform(text), encoding="utf-8")
    return str(dst)


def _first_model_block(text):
    start = text.index("(model ")
    depth = 0
    for i in range(start, len(text)):
        depth += {"(": 1, ")": -1}.get(text[i], 0)
        if depth == 0:
            return start, i + 1


def test_sample_footprint_reports_model():
    m = _fps(SAMPLE)["C1"]["model"]
    assert m["path"].startswith("${KICAD10_3DMODEL_DIR}")
    assert m["path"].endswith("C_0805_2012Metric.step")
    for k in ("offset", "rotate", "scale"):
        assert len(m[k]) == 3 and all(isinstance(v, (int, float)) for v in m[k])
    assert m["scale"] == [1, 1, 1]


def test_footprint_without_model_has_none(tmp_path):
    def strip(t):
        s, e = _first_model_block(t)
        return t[:s] + t[e:]
    fps = _fps(_sample_copy(tmp_path, strip))
    assert sum(1 for f in fps.values() if f["model"] is None) == 1


def test_first_of_several_models_wins(tmp_path):
    def dup(t):
        s, e = _first_model_block(t)
        return t[:e] + '(model "second.step" (offset (xyz 9 9 9)))' + t[e:]
    fps = _fps(_sample_copy(tmp_path, dup))
    assert all("second" not in (f["model"] or {}).get("path", "") for f in fps.values())


def test_missing_subentries_default_and_keep_present(tmp_path):
    def cut(t):
        s, e = _first_model_block(t)
        return t[:s] + '(model "x.step" (offset (xyz 1 2 3)))' + t[e:]
    fps = _fps(_sample_copy(tmp_path, cut))
    models = [f["model"] for f in fps.values() if f["model"] and f["model"]["path"] == "x.step"]
    assert models == [{"path": "x.step", "offset": [1, 2, 3], "rotate": [0, 0, 0],
                       "scale": [1, 1, 1]}]


def test_bare_model_defaults(tmp_path):
    def cut(t):
        s, e = _first_model_block(t)
        return t[:s] + '(model "y.step")' + t[e:]
    fps = _fps(_sample_copy(tmp_path, cut))
    m = [f["model"] for f in fps.values() if f["model"] and f["model"]["path"] == "y.step"][0]
    assert (m["offset"], m["rotate"], m["scale"]) == ([0, 0, 0], [0, 0, 0], [1, 1, 1])


def test_loading_does_not_write(tmp_path):
    def cut(t):
        s, e = _first_model_block(t)
        return t[:s] + '(model "z.step")' + t[e:]
    path = _sample_copy(tmp_path, cut)
    before = hashlib.sha1(open(path, "rb").read()).hexdigest()
    document.load_document(path)
    pcb_model.load_model(path, project=str(tmp_path))
    assert hashlib.sha1(open(path, "rb").read()).hexdigest() == before


# ---- set-footprint-model command ------------------------------------------ #

def _scratch(tmp_path, transform=lambda t: t):
    for name in os.listdir(os.path.dirname(SAMPLE)):
        src = os.path.join(os.path.dirname(SAMPLE), name)
        if os.path.isfile(src):
            shutil.copy(src, tmp_path)
    path = str(tmp_path / "rc_led.kicad_pcb")
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(transform(text))
    return str(tmp_path), path


def _uuid_of(path, ref):
    return _fps(path)[ref]["uuid"]


def _run(d, *cmds):
    return vc.apply("pcb", os.path.join(d, "rc_led.kicad_pcb"), d, list(cmds))


def _text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _fp_block(text, ref):
    i = text.index('"Reference" "%s"' % ref)
    s = text.rindex("(footprint ", 0, i)
    depth = 0
    for j in range(s, len(text)):
        depth += {"(": 1, ")": -1}.get(text[j], 0)
        if depth == 0:
            return text[s:j + 1]


def test_set_model_writes_values_and_undo_redo(tmp_path):
    d, path = _scratch(tmp_path)
    before = _text(path)
    _run(d, {"op": "set-footprint-model", "uuid": _uuid_of(path, "C1"), "offset": [0.1, 1.25, -2],
             "rotate": [0, 0, 90], "scale": [1, 2, 3]})
    m = _fps(path)["C1"]["model"]
    assert (m["offset"], m["rotate"], m["scale"]) == ([0.1, 1.25, -2], [0, 0, 90], [1, 2, 3])
    after = _text(path)
    for ref in ("R1", "D1"):
        assert _fp_block(before, ref) == _fp_block(after, ref)
    _run(d, {"op": "undo"})
    assert _text(path) == before
    _run(d, {"op": "redo"})
    assert _text(path) == after


def test_only_given_values_and_path_change(tmp_path):
    d, path = _scratch(tmp_path)
    old = _fps(path)["C1"]["model"]
    _run(d, {"op": "set-footprint-model", "uuid": _uuid_of(path, "C1"), "rotate": [1, 2, 3]})
    new = _fps(path)["C1"]["model"]
    assert new["rotate"] == [1, 2, 3]
    assert (new["path"], new["offset"], new["scale"]) == (old["path"], old["offset"], old["scale"])


def test_missing_subentries_created_in_order_and_second_model_untouched(tmp_path):
    def cut(t):
        s, e = _first_model_block(t)
        return t[:s] + '(model "x.step")(model "second.step" (offset (xyz 9 9 9)))' + t[e:]
    d, path = _scratch(tmp_path, cut)
    u = next(f["uuid"] for f in _fps(path).values()
             if f["model"] and f["model"]["path"] == "x.step")
    _run(d, {"op": "set-footprint-model", "uuid": u, "scale": [2, 2, 2], "offset": [1, 2, 3]})
    text = _text(path)
    seg = text[text.index('"x.step"'):text.index('"second.step"')]
    assert seg.index("(offset") < seg.index("(scale") and "(rotate" not in seg
    assert "(xyz 9 9 9)" in text
    m = next(f["model"] for f in _fps(path).values() if f["model"] and f["model"]["path"] == "x.step")
    assert (m["offset"], m["scale"], m["rotate"]) == ([1, 2, 3], [2, 2, 2], [0, 0, 0])


BAD = [
    {"uuid": "no-such-uuid", "offset": [0, 0, 0]},
    {"offset": [0, 0]},
    {"offset": [0, 0, 0, 0]},
    {"offset": ["1", 0, 0]},
    {"offset": [True, 0, 0]},
    {"offset": [float("nan"), 0, 0]},
    {"rotate": [float("inf"), 0, 0]},
    {"offset": "abc"},
    {"scale": [1, 0, 1]},
    {"scale": [1, 1]},
    {"offset": [0, 0, 0], "extra": 1},
    {},
]


@pytest.mark.parametrize("bad", BAD)
def test_bad_input_refused_and_file_untouched(tmp_path, bad):
    d, path = _scratch(tmp_path)
    cmd = {"op": "set-footprint-model", "uuid": _uuid_of(path, "C1")}
    cmd.update(bad)
    before = _text(path)
    with pytest.raises(vc.CommandError):
        _run(d, cmd)
    assert _text(path) == before


def test_footprint_without_model_refused(tmp_path):
    def strip(t):
        s, e = _first_model_block(t)
        return t[:s] + t[e:]
    d, path = _scratch(tmp_path, strip)
    u = next(f["uuid"] for f in _fps(path).values() if f["model"] is None)
    before = _text(path)
    with pytest.raises(vc.CommandError):
        _run(d, {"op": "set-footprint-model", "uuid": u, "offset": [0, 0, 1]})
    assert _text(path) == before


def test_non_footprint_uuid_refused(tmp_path):
    d, path = _scratch(tmp_path)
    doc, _ = document.load_document(path)
    other = next(t["uuid"] for t in doc["tracks"])
    before = _text(path)
    with pytest.raises(vc.CommandError):
        _run(d, {"op": "set-footprint-model", "uuid": other, "offset": [0, 0, 1]})
    assert _text(path) == before


def test_refused_command_refuses_whole_batch(tmp_path):
    d, path = _scratch(tmp_path)
    before = _text(path)
    with pytest.raises(vc.CommandError):
        _run(d, {"op": "set-footprint-model", "uuid": _uuid_of(path, "C1"), "offset": [0, 0, 5]},
             {"op": "set-footprint-model", "uuid": _uuid_of(path, "R1"), "scale": [0, 1, 1]})
    assert _text(path) == before


def _node_top(data, name):
    """Highest point (glb up axis y) of a named node's meshes."""
    n = struct.unpack("<I", data[12:16])[0]
    gltf = json.loads(data[20:20 + n])
    nodes = gltf["nodes"]
    root = next(x for x in nodes if x.get("name") == name)
    best = None

    def walk(nd, dy):
        nonlocal best
        dy += nd.get("translation", [0, 0, 0])[1]
        if "mesh" in nd:
            for prim in gltf["meshes"][nd["mesh"]]["primitives"]:
                top = gltf["accessors"][prim["attributes"]["POSITION"]]["max"][1] + dy
                best = top if best is None else max(best, top)
        for c in nd.get("children", []):
            walk(nodes[c], dy)
    walk(root, 0)
    return best


@pytest.mark.skipif(not (HAVE_CLI and library.model_dir()), reason="kicad-cli / 3D library missing")
def test_offset_z_raises_node_in_glb(tmp_path):
    d, path = _scratch(tmp_path)
    base = _node_top(view_api_v1.board_glb(d, "rc_led.kicad_pcb"), "C1")
    old = _fps(path)["C1"]["model"]["offset"]
    _run(d, {"op": "set-footprint-model", "uuid": _uuid_of(path, "C1"),
             "offset": [old[0], old[1], old[2] + 1]})
    moved = _node_top(view_api_v1.board_glb(d, "rc_led.kicad_pcb"), "C1")
    assert moved - base == pytest.approx(0.001, abs=1e-6)
