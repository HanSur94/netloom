"""v6 simulation (view_sim.py) and parts (view_parts.py) backends."""

import os
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import view_parts  # noqa: E402
import view_sim  # noqa: E402

HAVE_NGSPICE = shutil.which("ngspice") is not None or bool(os.environ.get("NETLOOM_NGSPICE"))


_BASE = []


@pytest.fixture(autouse=True)
def _tmp_base(tmp_path):
    """sim_project() builds its folder under the test's tmp_path."""
    _BASE[:] = [str(tmp_path)]
    yield
    _BASE.clear()


def sim_project():
    d = tempfile.mkdtemp(prefix="v6-sim-", dir=_BASE[0])
    shutil.copy(os.path.join(ROOT, "samples", "spice", "rc_lowpass.cir"), d)
    return d


@pytest.mark.skipif(not HAVE_NGSPICE, reason="ngspice missing")
def test_run_deck_analysis_with_measures():
    out = view_sim.run(sim_project(), {"file": "rc_lowpass.cir", "analysis": {"type": "deck"}})
    assert out["ok"] and out["x"]["name"] == "time"
    names = [t["name"] for t in out["traces"]]
    assert "v(out)" in names
    assert out["measures"]["v_final"] == pytest.approx(1.0, rel=1e-3)
    assert out["measures"]["trise"] == pytest.approx(220e-6, rel=0.05)   # 2.2 RC


@pytest.mark.skipif(not HAVE_NGSPICE, reason="ngspice missing")
def test_run_ac_and_dc_from_editor_text():
    d = sim_project()
    text = "* rc\nV1 in 0 DC 0 AC 1\nR1 in out 1k\nC1 out 0 100n\n.end\n"
    ac = view_sim.run(d, {"text": text, "analysis": {"type": "ac", "fstart": "10", "fstop": "1Meg", "ppd": 10}})
    assert ac["ok"] and ac["x"]["log"] and ac["directive"] == ".ac dec 10 10 1Meg"
    out = next(t for t in ac["traces"] if t["name"] == "v(out)")
    assert out["db"] and out["values"][0] == pytest.approx(0, abs=0.1)        # passband
    assert out["values"][-1] < -50                                            # 1 MHz >> fc
    dc = view_sim.run(d, {"text": text, "analysis": {"type": "dc", "source": "V1", "start": "0", "stop": "5", "step": "1"}})
    assert dc["ok"] and len(dc["x"]["values"]) == 6


def test_directive_validation_and_paths():
    with pytest.raises(view_sim.SimError):
        view_sim.directive({"type": "tran", "step": "1u; .control", "stop": "1m"})
    with pytest.raises(view_sim.SimError):
        view_sim.directive({"type": "dc", "source": "R1", "start": 0, "stop": 1, "step": 1})
    assert view_sim.directive({"type": "tran", "step": "1u", "stop": "5m"}) == ("tran", ".tran 1u 5m")
    deck = view_sim.derived_deck("V1 a 0 1\n.tran 1u 1m\n.meas tran x find v(a) at=1m\n.end\n", "ac", ".ac dec 10 1 1k")
    assert ".tran" not in deck and ".meas" not in deck and deck.index(".ac") < deck.index(".end")
    d = sim_project()
    for bad in ("../x.cir", "/etc/x.cir", "deck.txt"):
        with pytest.raises(view_sim.SimError):
            view_sim.post("/api/v1/sim/save", {"file": bad, "text": "x"}, d)
    view_sim.post("/api/v1/sim/save", {"file": "sim/new.cir", "text": "* new\n.end\n"}, d)
    assert "sim/new.cir" in view_sim.list_decks(d)


def test_jlcpcb_rows_are_normalised(monkeypatch):
    item = {"componentCode": "C7593", "componentModelEn": "NE555DR", "componentBrandEn": "TI",
            "describe": "555 timer", "componentSpecificationEn": "SOIC-8", "componentLibraryType": "expand",
            "stockCount": 1000, "componentPrices": [{"startNumber": 1, "productPrice": 0.1}],
            "dataManualUrl": "https://example/ds.pdf", "firstSortName": "Timers"}
    monkeypatch.setattr(view_parts, "_http_json", lambda *a, **k: {"data": {"componentPageInfo": {"total": 1, "list": [item]}}})
    out = view_parts.get("/api/v1/parts/search", {"q": ["NE555"], "source": ["jlcpcb"]}, ROOT)
    row = out["results"][0]
    assert row["lcsc"] == "C7593" and row["mpn"] == "NE555DR" and row["price"] == 0.1 and row["importable"]


def test_digikey_needs_credentials(monkeypatch):
    monkeypatch.delenv("DIGIKEY_CLIENT_ID", raising=False)
    monkeypatch.delenv("DIGIKEY_CLIENT_SECRET", raising=False)
    with pytest.raises(view_parts.PartsError) as exc:
        view_parts.get("/api/v1/parts/search", {"q": ["x"], "source": ["digikey"]}, ROOT)
    assert exc.value.code == 501


def test_import_rejects_bad_codes():
    for bad in ("7593", "C7593; rm -rf", None, "C12"):
        with pytest.raises(view_parts.PartsError):
            view_parts.import_lcsc(bad, ROOT)
