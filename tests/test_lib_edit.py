"""Symbol and footprint editor: descriptions, checks, arrays, generator, API."""

import copy
import json
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, ROOT)

import part_gen  # noqa: E402
import view_libedit as vl  # noqa: E402
from netloomcore import footprint_edit as fpe  # noqa: E402
from netloomcore import library  # noqa: E402
from netloomcore import sexpr as ks  # noqa: E402
from netloomcore import symbol_edit as sye  # noqa: E402

REF = json.load(open(os.path.join(ROOT, "tests", "fixtures", "part_extract",
                                  "ne555_reference.json")))["pins"]
KICAD_CLI = shutil.which("kicad-cli")
STOCK = os.path.isdir(library.system_dir() or "")


@pytest.fixture
def proj(tmp_path):
    """A project whose library holds a generated NE555 (symbol + SOIC-8)."""
    part_gen.save_draft(str(tmp_path), {"part": "NE555", "package": "SOIC-8",
                                        "pins": copy.deepcopy(REF)})
    return str(tmp_path)


def pin(number, at, **more):
    return dict({"unit": 1, "number": str(number), "name": "P%s" % number, "type": "passive",
                 "shape": "line", "at": at, "angle": 0, "length": 2.54, "hidden": False}, **more)


def sym(**more):
    return dict({"name": "T", "power": False, "units": 1, "fields": {"Reference": "U"},
                 "pins": [pin(1, [-5.08, 0]), pin(2, [5.08, 0], angle=180)],
                 "graphics": [{"unit": 0, "kind": "rect", "a": [-2.54, -2.54], "b": [2.54, 2.54],
                               "fill": "background", "width": 0.254}]}, **more)


def codes(findings):
    return sorted(f["code"] for f in findings)


# ---- symbols ---------------------------------------------------------------- #

def test_a_generated_symbol_round_trips(proj):
    desc = vl.symbol(proj, "parts:NE555")
    s = desc["symbol"]
    assert desc["local"] and desc["checks"] == [] and s["units"] == 1
    assert sorted((int(p["number"]), p["name"], p["type"]) for p in s["pins"]) == [
        (p["number"], p["name"], p["type"]) for p in REF]
    assert [g["kind"] for g in s["graphics"]] == ["rect"]
    assert s["fields"]["Footprint"] == "parts:SOIC-8"
    again = sye.describe(sye.build(s, sye.load(vl.sym_path(proj), "NE555")))
    assert again["pins"] == s["pins"] and again["graphics"] == s["graphics"]
    assert again["fields"] == dict(s["fields"], Description="")   # KiCad's standard field is added


def test_editing_pins_units_and_shapes_is_saved(proj):
    s = vl.symbol(proj, "parts:NE555")["symbol"]
    s["pins"][0].update(name="~{TRIG}", type="open_collector", shape="inverted")
    s["units"] = 2
    s["pins"].append(pin(9, [-5.08, 2.54], unit=2, type="power_in", name="VDD"))
    s["graphics"].append({"unit": 2, "kind": "poly", "pts": [[0, 0], [2.54, 2.54], [2.54, 0]],
                          "fill": "none", "width": 0.2})
    out = vl.symbol_save(proj, {"symbol": s, "original": "NE555"})
    assert out["lib_id"] == "parts:NE555" and out["checks"] == []
    assert os.path.isfile(vl.sym_path(proj) + ".bak")
    back = vl.symbol(proj, "parts:NE555")["symbol"]
    assert back["units"] == 2 and len(back["pins"]) == 9
    first = next(p for p in back["pins"] if p["number"] == s["pins"][0]["number"])
    assert (first["name"], first["type"], first["shape"]) == ("~{TRIG}", "open_collector", "inverted")
    assert [g["kind"] for g in back["graphics"] if g["unit"] == 2] == ["poly"]
    names = [n["name"] for n in vl.symbols(proj)["symbols"]]
    assert names == ["NE555"]                       # replaced in place, not added
    node = library.find_symbol("parts:NE555", proj)  # placeable: the library resolves it
    assert node is not None and len(ks.children(node, "symbol")) >= 2


def test_save_as_adds_and_refuses_a_taken_name(proj):
    s = vl.symbol(proj, "parts:NE555")["symbol"]
    s["name"] = "NE555_B"
    assert vl.symbol_save(proj, {"symbol": s})["lib_id"] == "parts:NE555_B"
    assert [n["name"] for n in vl.symbols(proj)["symbols"]] == ["NE555", "NE555_B"]
    with pytest.raises(vl.LibEditError) as err:
        vl.symbol_save(proj, {"symbol": s})
    assert err.value.code == 409
    with pytest.raises(vl.LibEditError) as err:      # renaming onto another symbol
        vl.symbol_save(proj, {"symbol": s, "original": "NE555"})
    assert err.value.code == 409
    with pytest.raises(vl.LibEditError):
        vl.symbol_save(proj, {"symbol": s, "original": "NOPE"})


def test_symbol_checks():
    assert sye.check(sye.clean(sym())) == []
    dup = sym()
    dup["pins"][1]["number"] = "1"
    off = sym()
    off["pins"][0]["at"] = [-5.0, 0.3]
    over = sym()
    over["pins"][1]["at"] = [-5.08, 0]
    power = sym(power=True)
    empty = sym(pins=[])
    assert codes(sye.check(sye.clean(dup))) == ["duplicate-number"]
    assert sye.check(sye.clean(dup))[0]["pins"] == [0, 1]
    assert codes(sye.check(sye.clean(off))) == ["off-grid"]
    assert codes(sye.check(sye.clean(over))) == ["overlap"]
    assert codes(sye.check(sye.clean(power))) == ["power-pin"]
    power["pins"][0]["type"] = "power_in"
    assert sye.check(sye.clean(power)) == []
    assert codes(sye.check(sye.clean(empty))) == ["no-pins"]
    two = sym(units=2)                               # the same spot in two units is fine
    two["pins"][1].update(unit=2, at=[-5.08, 0])
    assert sye.check(sye.clean(two)) == []


@pytest.mark.parametrize("mutate, said", [
    (lambda s: s.update(name="bad name"), "name"),
    (lambda s: s.update(units=0), "units"),
    (lambda s: s["pins"][0].update(type="analog"), "type"),
    (lambda s: s["pins"][0].update(angle=45), "angle"),
    (lambda s: s["pins"][0].update(at=[1]), "at"),
    (lambda s: s["pins"][0].update(unit=3), "unit"),
    (lambda s: s["graphics"][0].update(kind="blob"), "kind"),
    (lambda s: s["graphics"].append({"unit": 0, "kind": "circle", "locked": True,
                                     "raw": "(pin input line)"}), "locked"),
])
def test_bad_symbol_descriptions_are_refused(mutate, said):
    s = sym()
    mutate(s)
    with pytest.raises(sye.SymbolError, match=said):
        sye.clean(s)
    with pytest.raises(vl.LibEditError) as err:
        vl.symbol_check("", {"symbol": s})
    assert err.value.code == 400


def test_checks_do_not_block_saving_and_the_preview_follows(proj):
    s = vl.symbol(proj, "parts:NE555")["symbol"]
    s["pins"][1]["number"] = s["pins"][0]["number"]
    out = vl.symbol_check(proj, {"symbol": s})
    assert codes(out["checks"]) == ["duplicate-number"]
    assert len(out["preview"]["pins"]) == 8 and out["preview"]["graphics"]
    assert codes(vl.symbol_save(proj, {"symbol": s, "original": "NE555"})["checks"]) == [
        "duplicate-number"]


@pytest.mark.skipif(not STOCK, reason="KiCad symbol libraries not installed")
def test_a_stock_symbol_becomes_a_local_copy_with_its_arcs(proj):
    got = vl.symbol(proj, "Device:C_Polarized_US")
    s = got["symbol"]
    assert got["local"] is False
    locked = [g for g in s["graphics"] if g.get("locked")]
    assert locked and locked[0]["kind"] == "arc" and locked[0]["raw"].startswith("(arc")
    vl.symbol_save(proj, {"symbol": s})
    back = vl.symbol(proj, "parts:C_Polarized_US")
    assert back["local"] and [g["kind"] for g in back["symbol"]["graphics"]] == [
        g["kind"] for g in s["graphics"]]
    derived = vl.symbol(proj, "Timer:NE555D")["symbol"]   # flattened: whole and editable
    assert derived["extends"] is None and len(derived["pins"]) == 8


@pytest.mark.skipif(not KICAD_CLI, reason="kicad-cli not installed")
def test_kicad_reads_the_edited_library(proj, tmp_path):
    s = vl.symbol(proj, "parts:NE555")["symbol"]
    s["units"] = 2
    s["pins"].append(pin(9, [0, 7.62], unit=2, angle=270))
    vl.symbol_save(proj, {"symbol": s, "original": "NE555"})
    out = tmp_path / "svg"
    done = subprocess.run([KICAD_CLI, "sym", "export", "svg", "-o", str(out), vl.sym_path(proj)],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert sorted(os.listdir(out)) == ["NE555_unit1.svg", "NE555_unit2.svg"]


# ---- footprints ------------------------------------------------------------- #

def test_a_generated_footprint_round_trips(proj):
    got = vl.footprint(proj, "parts:SOIC-8")
    f = got["footprint"]
    assert got["local"] and got["checks"] == [] and len(f["pads"]) == 8 and f["kept"] == 0
    assert f["pads"][0]["shape"] == "roundrect" and f["pads"][0]["layers"] == fpe.SMD_LAYERS
    assert "F.CrtYd" in {g["layer"] for g in f["graphics"]}
    again = fpe.describe(fpe.build(f))
    assert again["pads"] == f["pads"] and again["graphics"] == f["graphics"]


def test_pad_edits_are_saved(proj):
    f = vl.footprint(proj, "parts:SOIC-8")["footprint"]
    f["pads"][0].update(shape="rect", zone_connect=2, property="pad_prop_testpoint",
                        size=[2.2, 0.7])
    f["pads"].append({"number": "9", "type": "thru_hole", "shape": "circle", "at": [0, 0],
                      "size": [1.6, 1.6], "drill": 0.8})
    vl.footprint_save(proj, {"footprint": f, "original": "parts:SOIC-8"})
    assert os.path.isfile(os.path.join(vl.fp_dir(proj), "SOIC-8.kicad_mod.bak"))
    back = vl.footprint(proj, "parts:SOIC-8")["footprint"]
    first = back["pads"][0]
    assert (first["shape"], first["zone_connect"], first["property"], first["size"]) == (
        "rect", 2, "pad_prop_testpoint", [2.2, 0.7])
    hole = back["pads"][-1]
    assert (hole["type"], hole["drill"], hole["layers"]) == ("thru_hole", 0.8, fpe.THT_LAYERS)
    text = open(os.path.join(vl.fp_dir(proj), "SOIC-8.kicad_mod")).read()
    assert "(zone_connect 2)" in text and "(property pad_prop_testpoint)" in text
    assert '(property "Reference"' in text or "fp_text reference" in text   # texts kept


def test_save_as_needs_a_free_name(proj):
    f = vl.footprint(proj, "parts:SOIC-8")["footprint"]
    with pytest.raises(vl.LibEditError) as err:
        vl.footprint_save(proj, {"footprint": f})
    assert err.value.code == 409
    f["name"] = "SOIC-8_B"
    assert vl.footprint_save(proj, {"footprint": f})["lib_id"] == "parts:SOIC-8_B"
    assert [r["name"] for r in vl.footprint_list(proj)["footprints"]] == ["SOIC-8", "SOIC-8_B"]


def test_footprint_checks():
    soic = fpe.clean(fpe.gen_soic(8))
    assert fpe.check(soic) == []
    bare = dict(soic, graphics=[g for g in soic["graphics"] if g["layer"] != "F.CrtYd"])
    assert codes(fpe.check(bare)) == ["no-courtyard"]
    over = copy.deepcopy(soic)
    over["pads"][1]["at"] = list(over["pads"][0]["at"])
    hits = fpe.check(over)
    assert codes(hits) == ["pad-overlap"] and hits[0]["pads"] == [0, 1]
    over["pads"][1]["number"] = "1"                    # the same number may touch
    assert fpe.check(over) == []
    silk = copy.deepcopy(soic)
    silk["graphics"].append({"kind": "line", "a": [-4, -1.905], "b": [4, -1.905],
                             "layer": "F.SilkS", "width": 0.12})
    hits = fpe.check(silk)
    assert codes(hits) == ["silk-on-pad"] and hits[0]["pads"] == [0, 7]
    silk["graphics"][-1]["layer"] = "B.SilkS"          # the other side: no pad there
    assert fpe.check(silk) == []
    assert codes(fpe.check(fpe.clean({"name": "E"}))) == ["no-courtyard", "no-pads"]


def test_grid_array_with_jedec_rows():
    spots = fpe.grid_array(22, 3, 1.0, 1.0, "jedec")
    rows = [n[:-1] for n, _x, _y in spots[::3]]
    assert rows[:20] == list("ABCDEFGHJKLMNPRTUVWY") and rows[20:] == ["AA", "AB"]
    assert not set("IOQSXZ") & set("".join(rows))
    assert spots[0] == ("A1", -1.0, -10.5) and spots[-1] == ("AB3", 1.0, 10.5)
    numeric = fpe.grid_array(2, 3, 2.0, 1.0, "numeric", start=5, center=(10, 0))
    assert [n for n, _x, _y in numeric] == ["5", "6", "7", "8", "9", "10"]
    assert numeric[0][1:] == (8.0, -0.5)
    for bad in ((0, 1, 1, 1), (1, 51, 1, 1), (1, 1, 0, 1)):
        with pytest.raises(fpe.FootprintError):
            fpe.grid_array(*bad)


def test_circular_array():
    spots = fpe.circular_array(4, 2.0)
    assert [(n, x, y) for n, x, y, _a in spots] == [
        ("1", 2.0, 0.0), ("2", 0.0, 2.0), ("3", -2.0, 0.0), ("4", -0.0, -2.0)]
    ccw = fpe.circular_array(4, 2.0, clockwise=False, start=10)
    assert [(n, y) for n, _x, y, _a in ccw][1] == ("11", -2.0)
    with pytest.raises(fpe.FootprintError):
        fpe.circular_array(0, 1)


@pytest.mark.parametrize("kind, params, name, pads", [
    ("chip", {"size": "0603"}, "CHIP_0603", 2),
    ("soic", {"pins": 8}, "SOIC-8", 8),
    ("soic", {"pins": 16, "wide": True}, "SOIC-16W", 16),
    ("bga", {"rows": 4, "cols": 5, "pitch": 0.8}, "BGA-20_5x4_P0.8mm", 20),
])
def test_generated_packages_pass_the_checks(kind, params, name, pads):
    out = vl.footprint_generate(dict(params, kind=kind))
    f = out["footprint"]
    assert f["name"] == name and len(f["pads"]) == pads and out["checks"] == []
    assert {"F.CrtYd", "F.Fab", "F.SilkS"} <= {g["layer"] for g in f["graphics"]}
    if kind == "bga":
        assert f["pads"][0]["number"] == "A1" and f["pads"][-1]["number"] == "D5"
        assert {p["property"] for p in f["pads"]} == {"pad_prop_bga"}
    if kind == "soic":
        k = pads // 2
        assert f["pads"][0]["at"][0] < 0 < f["pads"][k]["at"][0]
        assert f["pads"][0]["at"][1] == f["pads"][-1]["at"][1]     # 1 faces the last pin


def _pkg(name):
    return fpe.generate("package", {"name": name})


def test_qfn_has_signal_pads_and_an_exposed_centre_pad():
    f = _pkg("QFN-32-EP")
    assert f["name"] == "QFN-32-EP" and len(f["pads"]) == 33
    assert [p["number"] for p in f["pads"]] == [str(i) for i in range(1, 34)]
    assert f["pads"][-1]["at"] == [0, 0] and f["pads"][0]["at"] != [0, 0]
    assert fpe.check(f) == []


@pytest.mark.parametrize("name", ["LQFP-48", "TQFP-32", "SOT-23-3", "SOT-23-5", "SOT-223",
                                  "TSSOP-20", "DIP-8"])
def test_package_footprints_pass_the_checks(name):
    f = _pkg(name)
    assert f["pads"] and fpe.check(f) == []
    if name == "DIP-8":
        assert {p["type"] for p in f["pads"]} == {"thru_hole"}


def test_every_supported_package_round_trips(tmp_path):
    assert len(fpe.PACKAGES) == len(set(fpe.PACKAGES)) and "QFN-32-EP" in fpe.PACKAGES
    for name in fpe.PACKAGES:
        f = _pkg(name)
        assert f["name"] == name and fpe.check(f) == []
        assert fpe.clean(f)["pads"]
        path = fpe.save(str(tmp_path / "p.pretty"), f)
        back = fpe.describe(fpe.load(path))
        assert [(p["number"], p["at"], p["size"], p["type"]) for p in back["pads"]] == \
            [(p["number"], p["at"], p["size"], p["type"]) for p in f["pads"]]


def test_sot23_3_has_two_pads_left_and_one_right():
    xs = [p["at"][0] for p in _pkg("SOT-23-3")["pads"]]
    assert sorted(x < 0 for x in xs) == [False, True, True]


def test_aliases_resolve_to_the_canonical_name():
    assert _pkg("qfn32")["name"] == "QFN-32-EP"


@pytest.mark.parametrize("params", [{"name": "FOO-7"}, {"name": "QFN-12-EP"},
                                    {"name": "LQFP-50"}, {"name": "TSSOP-7"},
                                    {"name": "SOT-23-6"}, {"name": ""}, {}, None])
def test_unsupported_packages_are_refused_with_the_list(params):
    with pytest.raises(fpe.FootprintError) as err:
        fpe.generate("package", params)
    assert all(n in str(err.value) for n in fpe.PACKAGES)


def test_bad_kind_names_every_kind():
    with pytest.raises(fpe.FootprintError) as err:
        fpe.generate("dip", {})
    assert all(k in str(err.value) for k in ("chip", "soic", "bga", "package"))


def test_chip_soic_bga_descriptions_are_pinned():
    import hashlib
    got = {"chip": fpe.generate("chip", {"size": "0603"}),
           "soic": fpe.generate("soic", {"pins": 8}),
           "bga": fpe.generate("bga", {"rows": 3, "cols": 3, "pitch": 1.0})}
    assert {k: hashlib.sha256(json.dumps(v, sort_keys=True).encode()).hexdigest()[:16]
            for k, v in got.items()} == {"chip": "a46e51598c4a0804", "soic": "5032f754a8328c72",
                                         "bga": "18af9ec88b75f77e"}


def test_generator_and_array_requests_are_checked():
    for body in ({"kind": "dip"}, {"kind": "chip", "size": "9999"}, {"kind": "soic", "pins": 7},
                 {"kind": "bga", "rows": 2, "cols": 2, "pitch": 0}):
        with pytest.raises(vl.LibEditError) as err:
            vl.footprint_generate(body)
        assert err.value.code == 400
    pad = {"type": "smd", "shape": "circle", "size": [0.4, 0.4]}
    out = vl.footprint_array({"kind": "grid", "rows": 2, "cols": 2, "pitch_x": 0.8,
                              "numbering": "jedec", "pad": pad})
    assert [p["number"] for p in out["pads"]] == ["A1", "A2", "B1", "B2"]
    assert out["pads"][0]["at"] == [-0.4, -0.4] and out["pads"][0]["shape"] == "circle"
    ring = vl.footprint_array({"kind": "circular", "count": 6, "radius": 3, "pad": pad,
                               "rotate": True})
    assert len(ring["pads"]) == 6 and ring["pads"][1]["angle"] == 300.0
    with pytest.raises(vl.LibEditError):
        vl.footprint_array({"kind": "spiral", "pad": pad})
    with pytest.raises(vl.LibEditError):
        vl.footprint_array({"kind": "grid", "rows": 2, "cols": 2, "pitch_x": 1,
                            "pad": {"type": "smd", "shape": "blob", "size": [1, 1]}})


@pytest.mark.parametrize("mutate, said", [
    (lambda f: f.update(name="a/b"), "name"),
    (lambda f: f["pads"][0].update(type="bga"), "type"),
    (lambda f: f["pads"][0].update(size=[0, 1]), "size"),
    (lambda f: f["pads"][0].update(type="thru_hole", drill=5), "drill"),
    (lambda f: f["pads"][0].update(zone_connect=9), "zone_connect"),
    (lambda f: f["pads"][0].update(property="pad_prop_x"), "property"),
    (lambda f: f["graphics"][0].update(layer="F Cu!"), "layer"),
])
def test_bad_footprint_descriptions_are_refused(mutate, said):
    f = copy.deepcopy(fpe.gen_soic(8))
    mutate(f)
    with pytest.raises(fpe.FootprintError, match=said):
        fpe.clean(f)


@pytest.mark.skipif(not STOCK, reason="KiCad footprint libraries not installed")
def test_a_stock_footprint_keeps_what_the_editor_does_not_edit(proj):
    got = vl.footprint(proj, "Connector_USB:USB_C_Receptacle_GCT_USB4085")
    f = got["footprint"]
    assert got["local"] is False and f["kept"] > 0
    f["name"] = "USBC_COPY"
    vl.footprint_save(proj, {"footprint": f,
                             "original": "Connector_USB:USB_C_Receptacle_GCT_USB4085"})
    back = vl.footprint(proj, "parts:USBC_COPY")["footprint"]
    assert back["kept"] == f["kept"] and len(back["pads"]) == len(f["pads"])
    text = open(os.path.join(vl.fp_dir(proj), "USBC_COPY.kicad_mod")).read()
    assert "(model " in text


@pytest.mark.skipif(not KICAD_CLI, reason="kicad-cli not installed")
def test_kicad_reads_the_generated_footprints(tmp_path):
    for kind, params in (("soic", {"pins": 8}), ("chip", {"size": "0805"}),
                         ("bga", {"rows": 3, "cols": 3, "pitch": 1.0}),
                         ("package", {"name": "QFN-32-EP"})):
        fpe.save(str(tmp_path / "parts.pretty"), fpe.generate(kind, params))
    out = tmp_path / "svg"
    out.mkdir()
    done = subprocess.run([KICAD_CLI, "fp", "export", "svg", "-o", str(out),
                           str(tmp_path / "parts.pretty")],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert len(os.listdir(out)) == 4


def test_unknown_parts_and_endpoints(proj):
    for call in (lambda: vl.symbol(proj, "parts:NOPE"), lambda: vl.footprint(proj, "parts:NOPE")):
        with pytest.raises(vl.LibEditError) as err:
            call()
        assert err.value.code == 404
    for call in (lambda: vl.symbol(proj, "nocolon"), lambda: vl.footprint(proj, "a:../b"),
                 lambda: vl.post("/api/v1/libedit/nope", {}, proj)):
        with pytest.raises(vl.LibEditError) as err:
            call()
        assert err.value.code in (400, 404)
    assert vl.symbols(str(os.path.join(proj, "empty")))["symbols"] == []
    assert vl.footprint_list(str(os.path.join(proj, "empty")))["footprints"] == []


# ---- package names: list, generate, stock lookup ----------------------------- #

def _stock_available():
    from netloomcore import footprints
    return bool(footprints.system_dir())


needs_stock = pytest.mark.skipif(not _stock_available(), reason="no KiCad footprint library")


def test_packages_endpoint_lists_the_supported_names(proj):
    got = vl.get("/api/v1/libedit/footprint/packages", {}, proj)
    assert got["packages"] == list(fpe.PACKAGES) and "QFN-32-EP" in got["packages"]
    assert vl._fp_meta()["packages"] == got["packages"]
    for name in got["packages"]:
        assert name in vl.footprint_generate.__doc__


def test_generate_package_over_the_api(proj):
    got = vl.post("/api/v1/libedit/footprint/generate", {"kind": "package", "name": "QFN-32-EP"}, proj)
    assert got["ok"] and len(got["footprint"]["pads"]) == 33 and "checks" in got
    for bad in ("FOO-7", "QFN-12-EP", "", None):
        with pytest.raises(vl.LibEditError) as err:
            vl.post("/api/v1/libedit/footprint/generate", {"kind": "package", "name": bad}, proj)
        assert err.value.code == 400
        assert all(n in str(err.value) for n in fpe.PACKAGES)


def test_stock_lookup_errors_and_routes(proj):
    with pytest.raises(vl.LibEditError) as err:
        vl.get("/api/v1/libedit/footprint/packages/FOO-7/stock", {}, proj)
    assert err.value.code == 400 and all(n in str(err.value) for n in fpe.PACKAGES)
    with pytest.raises(vl.LibEditError) as err:
        vl.get("/api/v1/libedit/footprint/packages/QFN-32-EP/other", {}, proj)
    assert err.value.code == 404


def test_stock_lookup_without_a_kicad_library_is_null(proj, monkeypatch):
    from netloomcore import footprints
    monkeypatch.setattr(footprints, "system_dir", lambda: None)
    got = vl.get("/api/v1/libedit/footprint/packages/QFN-32-EP/stock", {}, proj)
    assert got["lib_id"] is None and got["ok"]


@needs_stock
def test_stock_footprints_match_the_generated_pads(proj):
    found = 0
    for name in fpe.PACKAGES:
        got = vl.get("/api/v1/libedit/footprint/packages/%s/stock" % name, {}, proj)
        lib_id = got["lib_id"]
        if not lib_id:      # e.g. DIP-40 is a wide-body stock part: no family/size match
            continue
        found += 1
        loaded = vl.get("/api/v1/libedit/footprint", {"id": [lib_id]}, proj)["footprint"]
        stock = {}      # stock exposed pads may be split (paste / via pads share the number)
        for p in loaded["pads"]:
            stock.setdefault(p["number"], []).append(p["at"])
        mine = fpe.generate("package", {"name": name})["pads"]
        dx = dy = 0.0
        if name.startswith("DIP"):      # stock through-hole parts put the origin on pin 1
            first = next(p for p in mine if p["number"] == "1")["at"]
            dx, dy = stock["1"][0][0] - first[0], stock["1"][0][1] - first[1]
        for pad in mine:
            assert any(abs(pad["at"][0] + dx - sx) <= 0.05 and abs(pad["at"][1] + dy - sy) <= 0.05
                       for sx, sy in stock.get(pad["number"], [])), (name, lib_id, pad["number"])
    assert found
