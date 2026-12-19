"""Regressions from editor use:

* moving / rotating a symbol carries its reference and value along (they are
  absolute in the file), undo is byte-exact, and texts left behind by older
  moves are flagged and can be put back where the library places them;
* the 3D export resolves model paths kicad-cli would drop (older
  ${KICADn_3DMODEL_DIR}, .wrl names for .step-only libraries, ${KIPRJMOD},
  relative paths), and reports the footprints that still have no body;
* imported parts name their 3D model through ${KIPRJMOD}.
"""

import os
import re
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import view_api_v1  # noqa: E402
import view_commands  # noqa: E402
import view_parts  # noqa: E402
from netloomcore import library  # noqa: E402
from netloomcore.schematic import document  # noqa: E402

HAVE_CLI = bool(shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI"))


_TMP_DIRS = []


def _mkdtemp(prefix):
    """mkdtemp whose result is removed after the test, even when it fails."""
    d = tempfile.mkdtemp(prefix=prefix)
    _TMP_DIRS.append(d)
    return d


@pytest.fixture(autouse=True)
def _remove_tmp_dirs():
    yield
    while _TMP_DIRS:
        shutil.rmtree(_TMP_DIRS.pop(), ignore_errors=True)


def scratch():
    d = _mkdtemp("editor-fixes-")
    for name in os.listdir(os.path.join(ROOT, "samples", "rc_led")):
        src = os.path.join(ROOT, "samples", "rc_led", name)
        if os.path.isfile(src):
            shutil.copy(src, d)
    return d, os.path.join(d, "rc_led.kicad_sch"), os.path.join(d, "rc_led.kicad_pcb")


def sym(path, ref):
    doc, _ = document.load_document(path)
    return next(s for s in doc["symbols"] if s["ref"] == ref)


def offsets(s):
    return {f["name"]: (round(f["at"][0] - s["at"][0], 4), round(f["at"][1] - s["at"][1], 4))
            for f in s["fields"] if f["name"] in ("Reference", "Value")}


# ---- fields follow their symbol -------------------------------------------- #

def test_move_and_rotate_carry_the_texts_and_undo_exactly():
    d, sch, _ = scratch()
    before = open(sch, encoding="utf-8").read()
    r1 = sym(sch, "R1")
    off = offsets(r1)
    view_commands.apply("sch", sch, d, [{"op": "move-symbol", "uuid": r1["uuid"], "at": [100, 80]}])
    moved = sym(sch, "R1")
    assert offsets(moved) == off                       # same offsets, new place
    assert not moved["detached"]
    view_commands.apply("sch", sch, d, [{"op": "rotate-symbol", "uuid": r1["uuid"], "angle": 90}])
    turned = offsets(sym(sch, "R1"))
    # a quarter turn CCW on screen (Y down): (x, y) -> (y, -x)
    for name, (x, y) in off.items():
        assert turned[name] == pytest.approx((y, -x), abs=1e-4)
    view_commands.apply("sch", sch, d, [{"op": "undo"}, {"op": "undo"}])
    assert open(sch, encoding="utf-8").read() == before


def test_left_behind_texts_are_flagged_and_reset_to_the_library_spot():
    d, sch, _ = scratch()
    r1 = sym(sch, "R1")
    # simulate the old bug: only the anchor moves
    text = open(sch, encoding="utf-8").read()
    i = text.index('(uuid "%s")' % r1["uuid"]) if '(uuid "%s")' % r1["uuid"] in text else text.index(r1["uuid"])
    start = text.rfind("(symbol", 0, i)
    at = re.compile(r"\(at 63\.5 55\.88 0\)")
    text = text[:start] + at.sub("(at 150 120 0)", text[start:], count=1)
    with open(sch, "w", encoding="utf-8") as fh:
        fh.write(text)
    broken = open(sch, encoding="utf-8").read()
    assert sym(sch, "R1")["detached"]
    view_commands.apply("sch", sch, d, [{"op": "reset-fields", "uuid": r1["uuid"]}])
    fixed = sym(sch, "R1")
    assert not fixed["detached"]
    x0, y0, x1, y1 = fixed["bbox"]
    for f in fixed["fields"]:
        if f["name"] in ("Reference", "Value"):
            assert x0 - 3 <= f["at"][0] <= x1 + 3 and y0 - 3 <= f["at"][1] <= y1 + 3
    view_commands.apply("sch", sch, d, [{"op": "undo"}])
    assert open(sch, encoding="utf-8").read() == broken
    with pytest.raises(view_commands.CommandError):
        view_commands.apply("sch", sch, d, [{"op": "reset-fields", "uuid": "nope"}])


def test_clean_samples_have_no_detached_texts():
    for rel in ("samples/rc_led/rc_led.kicad_sch", "samples/broken/erc_fail.kicad_sch"):
        doc, _ = document.load_document(os.path.join(ROOT, rel))
        assert not [s["ref"] for s in doc["symbols"] if s["detached"]], rel


# ---- 3D models -------------------------------------------------------------- #

@pytest.mark.skipif(not library.model_dir(), reason="KiCad 3D model library missing")
def test_model_paths_resolve_to_files_that_exist():
    stock = library.model_dir()
    text = ('(model "${KICAD8_3DMODEL_DIR}/Resistor_SMD.3dshapes/R_0805_2012Metric.wrl")\n'
            '(model "${KISYS3DMOD}/Resistor_SMD.3dshapes/R_0805_2012Metric.step")\n'
            '(model "${KIPRJMOD}/parts/x.wrl")\n(model "rel/y.step")\n'
            '(model "/abs/z.step")')
    out = re.findall(r'\(model "([^"]*)"', view_api_v1.resolve_models(text, "/proj"))
    assert out[0] == os.path.join(stock, "Resistor_SMD.3dshapes", "R_0805_2012Metric.step")   # .wrl -> .step
    assert out[1] == out[0]
    assert out[2:] == ["/proj/parts/x.wrl", "/proj/rel/y.step", "/abs/z.step"]


@pytest.mark.skipif(not (HAVE_CLI and library.model_dir()), reason="kicad-cli / 3D library missing")
def test_3d_export_keeps_old_library_models_and_reports_missing_ones():
    d, _, pcb = scratch()
    text = open(pcb, encoding="utf-8").read()
    # R1 as a KiCad 8 footprint would name it; D1's model does not exist
    text = text.replace("${KICAD10_3DMODEL_DIR}/Resistor_SMD.3dshapes/R_0805_2012Metric.step",
                        "${KICAD8_3DMODEL_DIR}/Resistor_SMD.3dshapes/R_0805_2012Metric.wrl")
    text = text.replace("LED_SMD.3dshapes/LED_0805_2012Metric.step", "LED_SMD.3dshapes/NoSuchModel.step")
    with open(pcb, "w", encoding="utf-8") as fh:
        fh.write(text)
    info = view_api_v1.board_3d_info(d, "rc_led.kicad_pcb")
    assert "R1" in info["with_model"] and "C1" in info["with_model"]
    missing = {m["ref"]: m for m in info["missing"]}
    assert set(missing) == {"D1"} and "NoSuchModel" in missing["D1"]["reason"]
    assert missing["D1"]["side"] == "F" and len(missing["D1"]["bbox"]) == 4
    assert info["thickness"] == pytest.approx(1.6)
    # the export is in board coordinates: C1's node sits at its board position (metres)
    data = view_api_v1.board_glb(d, "rc_led.kicad_pcb")
    import json
    import struct
    n = struct.unpack("<I", data[12:16])[0]
    node = next(x for x in json.loads(data[20:20 + n])["nodes"] if x.get("name") == "C1")
    assert node["translation"][0] == pytest.approx(0.113, abs=1e-6)
    assert node["translation"][2] == pytest.approx(0.1035, abs=1e-6)


def test_imported_footprints_name_their_model_through_kiprjmod():
    d = _mkdtemp("parts-")
    pretty = os.path.join(d, "local-parts", "parts.pretty")
    os.makedirs(pretty)
    model = os.path.join(d, "local-parts", "parts.3dshapes", "SOIC-8.wrl")
    with open(os.path.join(pretty, "SOIC-8.kicad_mod"), "w", encoding="utf-8") as fh:
        fh.write('(footprint "SOIC-8"\n  (model "%s"\n    (offset (xyz 0 0 0)))\n)\n' % model)
    assert view_parts.project_relative_models(d) == ["${KIPRJMOD}/local-parts/parts.3dshapes/SOIC-8.wrl"]
    assert view_parts._model_of(d, "parts:SOIC-8") == "${KIPRJMOD}/local-parts/parts.3dshapes/SOIC-8.wrl"
    assert view_parts._model_of(d, "parts:Other") == ""
    # idempotent
    assert view_parts.project_relative_models(d) == ["${KIPRJMOD}/local-parts/parts.3dshapes/SOIC-8.wrl"]


def test_glb_cache_key_covers_the_export_settings():
    d, _, _ = scratch()
    rel, path, out = view_api_v1._glb_paths(d, None)            # default board
    assert rel == "rc_led.kicad_pcb" and path.endswith(rel) and out.endswith(".glb")
    # a different board text is a different cache entry
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("\n")
    assert view_api_v1._glb_paths(d, rel)[2] != out
