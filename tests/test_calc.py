"""Checks for scripts/netloom/calc.py."""
import ast
import math
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
CALC = os.path.join(HERE, "..", "scripts", "netloom", "calc.py")
sys.path.insert(0, os.path.join(HERE, "..", "scripts", "netloom"))
import calc  # noqa: E402

KEYS = {"ok", "value", "unit", "method", "inputs", "note"}


def test_trace_width_reference():
    r = calc.trace_width(current_a=2, rise_k=10, copper_um=35)
    assert r["ok"] is True and KEYS <= set(r) and r["unit"] == "mm"
    assert r["value"] == pytest.approx(0.93, abs=0.01)
    assert r["ipc2221_external_mm"] == pytest.approx(0.78, abs=0.01)
    assert "2152" in r["method"]


def test_trace_width_internal():
    r = calc.trace_width(2, 10, 35, internal=True)
    assert r["ok"] and r["value"] == pytest.approx(2.03, abs=0.03)
    assert "2152" in r["note"] and "not used" in r["note"]


def test_trace_current_roundtrip():
    r = calc.trace_current(0.93, 10, 35)
    assert r["ok"] and KEYS <= set(r) and r["unit"] == "A"
    assert r["value"] == pytest.approx(2.0, abs=0.05)
    for i in (0.3, 2, 7):
        w = calc.trace_width(i, 20, 70)["value"]
        assert calc.trace_current(w, 20, 70)["value"] == pytest.approx(i, rel=0.01)
        wi = calc.trace_width(i, 20, 70, internal=True)["value"]
        back = calc.trace_current(wi, 20, 70, internal=True)["value"]
        assert back == pytest.approx(i, rel=0.01)


def test_microstrip_reference_values():
    r = calc.microstrip_z0(1.9, 1.0, 4.3, t_um=0)
    assert r["ok"] and KEYS <= set(r) and r["unit"] == "ohm"
    assert 49 < r["value"] < 52
    assert 2.5 < r["er_eff"] < 3.5
    assert calc.microstrip_z0(1.9, 1.0, 4.3, t_um=35)["value"] < r["value"]


@pytest.mark.parametrize("w,h,er,t", [(0.3, 0.2, 4.3, 35e-3),
                                      (1.1, 0.5, 3.66, 18e-3),
                                      (3.0, 0.8, 2.2, 35e-3)])
def test_microstrip_matches_skrf(w, h, er, t):
    rf = pytest.importorskip("skrf")
    from skrf.media import MLine
    freq = rf.Frequency(1, 1, 1, "mhz")
    m = MLine(freq, w=w * 1e-3, h=h * 1e-3, t=t * 1e-3, ep_r=er,
              model="hammerstadjensen", disp="kirschningjansen",
              diel="frequencyinvariant")
    ref = float(abs(m.z0[0]))
    got = calc.microstrip_z0(w, h, er, t_um=t * 1000)
    assert got["value"] == pytest.approx(ref, rel=0.005)
    assert got["er_eff"] == pytest.approx(float(m.ep_reff), rel=0.005)


def test_stripline():
    r = calc.stripline_z0(0.2, 0.5, 4.3, t_um=35)
    assert r["ok"] and KEYS <= set(r) and r["unit"] == "ohm"
    assert 30 < r["value"] < 70
    assert "Wheeler" in r["method"]
    assert calc.stripline_z0(0.4, 0.5, 4.3)["value"] < r["value"]


def _wheeler_ref(w, b, t, er):
    """Independent Wheeler (1978) reference using dW = t/pi * {...}."""
    x = t / b
    we = w
    if t > 0:
        m = 2.0 / (1 + 2 * x / (3 * (1 - x)))
        we += t / math.pi * (1 - 0.5 * math.log(
            (x / (2 - x)) ** 2 + (0.0796 * x / (w / b + 1.1 * x)) ** m))
    q = 8 * (b - t) / (math.pi * we)
    return 30 / math.sqrt(er) * math.log(
        1 + 4 * (b - t) / (math.pi * we) * (q + math.sqrt(q * q + 6.27)))


def test_stripline_zero_thickness_closed_form():
    w, b, er = 0.2, 0.5, 4.3
    q = 8 * b / (math.pi * w)
    ref = 30 / math.sqrt(er) * math.log(
        1 + 4 * b / (math.pi * w) * (q + math.sqrt(q * q + 6.27)))
    assert calc.stripline_z0(w, b, er, t_um=0)["value"] == pytest.approx(
        ref, rel=1e-9)


@pytest.mark.parametrize("w,b,t_um", [(0.2, 0.5, 35), (0.2, 0.2, 70)])
def test_stripline_thickness_matches_wheeler(w, b, t_um):
    got = calc.stripline_z0(w, b, 4.3, t_um=t_um)["value"]
    assert got == pytest.approx(_wheeler_ref(w, b, t_um / 1000, 4.3), rel=1e-9)


def test_stripline_reference_value():
    assert calc.stripline_z0(0.2, 0.5, 4.3, t_um=35)["value"] == pytest.approx(
        46.80, abs=0.05)


def test_via_current():
    r = calc.via_current(0.3, 25, 10)
    assert r["ok"] and KEYS <= set(r) and r["unit"] == "A"
    assert "approximation" in r["note"].lower()
    assert r["area_mm2"] == pytest.approx(
        math.pi * ((0.3 + 0.05) ** 2 - 0.3 ** 2) / 4)
    assert calc.via_current(0.3, 35, 10)["value"] > r["value"]


@pytest.mark.parametrize("call,name", [
    (lambda: calc.trace_width(0), "current_a"),
    (lambda: calc.trace_width(1, rise_k=-1), "rise_k"),
    (lambda: calc.trace_current(0), "width_mm"),
    (lambda: calc.microstrip_z0(0.3, 0.2, 0.5), "er"),
    (lambda: calc.microstrip_z0(0.3, 0, 4.3), "height_mm"),
    (lambda: calc.stripline_z0(0.2, 0.5, 0.5), "er"),
    (lambda: calc.stripline_z0(0.2, 0.01, 4.3), "t_um"),
    (lambda: calc.via_current(0), "drill_mm"),
    (lambda: calc.via_current(0.3, float("nan")), "plating_um"),
    (lambda: calc.trace_width("x"), "current_a"),
])
def test_invalid_inputs(call, name):
    r = call()
    assert r["ok"] is False and name in r["error"]


def test_stdlib_only_no_kicad():
    with open(CALC) as f:
        src = f.read()
    mods = set()
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Import):
            mods |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            mods.add((n.module or "").split(".")[0])
    assert mods and mods <= set(sys.stdlib_module_names)
    assert "pcbnew" not in src and "BSD 3-Clause" in src and "scikit-rf" in src
