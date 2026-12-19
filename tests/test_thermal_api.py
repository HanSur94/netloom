"""POST /api/v1/sim/thermal: Tj screening findings in the kicad_drc.flatten()
shape. Runs without ngspice or kicad-cli (the tool lookup is monkeypatched)."""
import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import kicad_drc  # noqa: E402
import view_sim  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures", "thermal", "ldo")
URL = "/api/v1/sim/thermal"
KEYS = {"type", "severity", "description", "group", "position", "items"}


@pytest.fixture
def proj(tmp_path, monkeypatch):
    shutil.copytree(FIX, str(tmp_path / "p"))
    monkeypatch.setattr(view_sim, "_tool", lambda name: None)
    return str(tmp_path / "p")


def _call(proj, **body):
    body.setdefault("file", "ldo.kicad_pcb")
    return view_sim.post(URL, body, proj)


def _f(res, ref):
    return next(f for f in res["findings"] if f["ref"] == ref)


def _err(proj, **body):
    with pytest.raises(view_sim.SimError) as exc:
        _call(proj, **body)
    assert exc.value.code == 400
    assert str(exc.value)
    return str(exc.value)


def test_entered_power_package_default(proj):
    u1 = _f(_call(proj, parts={"U1": {"power_w": 0.51}}), "U1")
    assert u1["tj_c"] == pytest.approx(55.6, abs=0.1)
    assert (u1["ta_source"], u1["power_source"]) == ("default", "entered")
    assert (u1["theta_ja"], u1["theta_ja_source"]) == (60, "package default")
    assert u1["tj_max_label"] == "typical limit, check the datasheet"
    assert u1["tj_max_c"] == 125.0 and u1["ta_c"] == 25.0 and u1["power_w"] == 0.51


def test_entered_theta_and_ambient(proj):
    u1 = _f(_call(proj, parts={"U1": {"power_w": 0.51, "theta_ja": 90}}), "U1")
    assert u1["tj_c"] == pytest.approx(70.9, abs=0.1)
    assert u1["theta_ja_source"] == "entered"
    u1 = _f(_call(proj, ambient_c=45, parts={"U1": {"power_w": 0.51}}), "U1")
    assert u1["ta_source"] == "entered"
    assert u1["tj_c"] == pytest.approx(75.6, abs=0.1)


def test_finding_shape_and_position(proj):
    res = _call(proj, parts={"U1": {"power_w": 0.51}})
    assert sorted(f["ref"] for f in res["findings"]) == ["J1", "R1", "U1"]
    for f in res["findings"]:
        assert KEYS <= set(f)
        assert f["type"] == f["group"] == "thermal"
        assert f["ref"] in f["description"]
        assert all(set(i) == {"description", "pos"} for i in f["items"])
        assert f["position"] == f["items"][0]["pos"]
    flat = kicad_drc.flatten([{"type": "thermal", "severity": "info", "description": "x",
                               "items": [{"description": "d", "pos": {"x": 1, "y": 2}}]}],
                             "thermal")
    assert set(flat[0]) == KEYS
    pos = _f(res, "U1")["position"]
    assert (pos["x"], pos["y"]) == (130, 100)


def test_counts_ignore_info(proj):
    # U1: 25 + 1.0 x 60 = 85 -> info; J1: 25 + 0.5 x 250 = 150 -> error
    res = _call(proj, parts={"U1": {"power_w": 1.0}, "J1": {"power_w": 0.5, "theta_ja": 250}})
    assert (res["errors"], res["warnings"]) == (1, 0)
    res = _call(proj, parts={"U1": {"power_w": 1.5}})        # 115 -> warning
    assert (res["errors"], res["warnings"]) == (0, 1)
    res = _call(proj, parts={"U1": {"power_w": 1.5}, "J1": {"power_w": 1, "theta_ja": 200}})
    assert (res["errors"], res["warnings"]) == (1, 1)
    sev = [f["severity"] for f in res["findings"]]
    assert sev.count("error") == res["errors"] and sev.count("warning") == res["warnings"]


def test_no_operating_point(proj):
    res = _call(proj, parts={"U1": {"power_w": 0.51}})
    assert res["operating_point"]["available"] is False
    msg = res["operating_point"]["message"]
    assert "no operating point" in msg.lower()
    assert "ngspice" in msg and "kicad-cli" in msg and "P per part" in msg
    j1 = _f(res, "J1")
    assert j1["reason"] == "no power value" and "no power value" in j1["description"]
    assert j1["tj_c"] is None and j1["severity"] == "info"


def test_operating_point_failure_falls_back(proj, monkeypatch):
    monkeypatch.setattr(view_sim, "_tool", lambda name: "/nonexistent/tool")
    res = _call(proj, parts={"U1": {"power_w": 0.51}})
    assert res["operating_point"]["available"] is False
    assert "P per part" in res["operating_point"]["message"]
    assert _f(res, "U1")["power_source"] == "entered"


def test_bad_requests(proj):
    _err(proj, file="nope.kicad_pcb")
    _err(proj, file="ldo.kicad_sch")
    _err(proj, file="../x.kicad_pcb")
    _err(proj, file=None)
    _err(proj, parts=[1])
    _err(proj, parts={"U1": 3})
    for key in ("power_w", "theta_ja"):
        for bad in ("abc", float("nan"), float("inf"), True):
            _err(proj, parts={"U1": {key: bad}})
    for bad in ("hot", float("inf"), True):
        _err(proj, ambient_c=bad)
