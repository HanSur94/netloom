"""'generate' for an unmodelled diode: the datasheet is cached, the LLM is
faked (tests/test_part_extract.py pattern, no network), the model is fitted
by spice_fit and written to sim/models/<value>.lib, the symbol points at it."""

import json
import os
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core  # noqa: E402
import datasheet  # noqa: E402
import sim_models  # noqa: E402
import view_commands  # noqa: E402
import view_sim  # noqa: E402
from netloomcore.schematic import document  # noqa: E402

HAVE_TOOLS = bool(shutil.which("ngspice") or os.environ.get("NETLOOM_NGSPICE")) and bool(
    shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI"))
needs_tools = pytest.mark.skipif(not HAVE_TOOLS, reason="ngspice / kicad-cli missing")
ANSWER = json.load(open(os.path.join(ROOT, "tests", "fixtures", "spice_fit", "1n4007_answer.json")))
PDF = os.path.join(ROOT, "tests", "fixtures", "part_extract", "ne555.pdf")
OP = {"type": "op"}
_TEMPS = []


@pytest.fixture(autouse=True)
def _remove_temps():
    yield
    while _TEMPS:
        shutil.rmtree(_TEMPS.pop(), ignore_errors=True)


class _Resp:
    def __init__(self, text):
        self.text = text

    def read(self):
        return json.dumps({"choices": [{"message": {"role": "assistant",
                                                    "content": self.text}}]}).encode()

    def close(self):
        pass


@pytest.fixture
def llm(monkeypatch, tmp_path):
    """A configured provider whose answer is `llm.answer` (a dict)."""
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", str(tmp_path / "settings.json"))
    for key in ("OPENROUTER_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    import settings_store
    settings_store.write({"base_url": "https://llm.example/v1", "key": "sk-test-12345678",
                          "model": "test-model"})
    box = type("Box", (), {"answer": ANSWER, "calls": 0})

    def fake(req, timeout=None):
        box.calls += 1
        return _Resp(json.dumps(box.answer))
    monkeypatch.setattr(agent_core, "_urlopen", fake)
    return box


def with_points(points):
    return dict(ANSWER, spice={"vf_points": points})


def circuit(cache=True, connector=False):
    """5 V - 1k - 1N4007 - ground, the diode's datasheet cached in the project."""
    d = tempfile.mkdtemp(prefix="sim-generate-")
    _TEMPS.append(d)
    rel = view_sim.new_schematic(d, {"name": "c", "template": "empty"})["file"]
    path = os.path.join(d, rel)
    parts = [("Simulation_SPICE:VDC", "5"), ("power:GND", None), ("Device:R", "1k"),
             ("Device:LED", "1N4007")] + ([("Connector_Generic:Conn_01x02", None)] if connector else [])
    view_commands.apply("sch", path, d, [
        {"op": "place-symbol", "lib_id": lib, "at": [50.8 + 38.1 * i, 50.8],
         **({"value": v} if v else {})} for i, (lib, v) in enumerate(parts)])
    import agent_core as ac
    for a, b in [("V1.1", "R1.1"), ("R1.2", "D1.2"), ("D1.1", "V1.2"), ("V1.2", "#PWR01.1")] + (
            [("J1.1", "V1.1"), ("J1.2", "V1.2")] if connector else []):
        assert ac.execute_tool(d, "model.sch.connect-pins", {"file": rel, "a": a, "b": b},
                               auto_apply_small=True).get("applied")
    if cache:
        datasheet.store(d, "1N4007", PDF)
    return d, rel, path


def raw(path):
    with open(path, "rb") as fh:
        return fh.read()


def fields(path, ref):
    doc, _ = document.load_document(path)
    sym = next(s for s in doc["symbols"] if s["ref"] == ref)
    return {f["name"]: f["text"] for f in sym["fields"]}


def run(d, rel, choices):
    return view_sim.run_schematic(d, {"file": rel, "analysis": OP, "choices": choices})


@pytest.fixture
def no_ngspice(monkeypatch):
    def boom(*_a, **_kw):
        raise AssertionError("ngspice must not run")
    monkeypatch.setattr(view_sim, "_ngspice", boom)


# ---- options ------------------------------------------------------------------------ #

@pytest.mark.parametrize("kind", ["npn", "opamp", "regulator", None])
def test_generate_is_only_offered_for_diodes(tmp_path, kind):
    datasheet.store(str(tmp_path), "X1", PDF)
    part = {"ref": "U1", "value": "X1", "kind": kind}
    for project in (None, str(tmp_path)):
        gen = {o["id"]: o for o in sim_models.options(part, project)}["generate"]
        assert gen["available"] is False and gen["reason"]


def test_a_diode_is_offered_generate_when_its_datasheet_is_cached(tmp_path):
    datasheet.store(str(tmp_path), "1N4007", PDF)
    diode = {"ref": "D1", "value": "1N4007", "kind": "diode"}
    opts = {o["id"]: o for o in sim_models.options(diode, str(tmp_path))}
    assert opts["generate"]["available"] is True
    assert list(opts) == ["standin", "exclude", "generate"]
    other = dict(diode, value="1N4148")
    gen = {o["id"]: o for o in sim_models.options(other, str(tmp_path))}["generate"]
    assert (gen["available"], gen["reason"]) == (False, "fetch the datasheet first")
    gen = {o["id"]: o for o in sim_models.options(diode)}["generate"]      # no project given
    assert (gen["available"], gen["reason"]) == (False, "fetch the datasheet first")


# ---- the run ------------------------------------------------------------------------ #

@needs_tools
def test_generate_writes_the_library_and_points_the_symbol_at_it(llm):
    d, rel, path = circuit()
    before = raw(path)
    out = run(d, rel, {"D1": "generate"})
    assert out["ok"], out["errors"]
    lib = os.path.join(d, "sim", "models", "1N4007.lib")
    text = open(lib).read()
    gen = out["generate"]["D1"]
    assert gen["ok"] and gen["model"] == "D1N4007" and gen["library"] == "sim/models/1N4007.lib"
    assert ".model D1N4007 D(" in text
    assert "1N4007.pdf" in text and "Pages of the points used: 2, 3" in text
    assert "Max error" in text and "points read from a curve" in text
    assert fields(path, "D1")["Sim.Library"] == "sim/models/1N4007.lib"
    assert fields(path, "D1")["Sim.Name"] == "D1N4007"
    assert out["models"]["D1"]["how"] == "generated" and out["models"]["D1"]["model"] == "D1N4007"
    assert any(0.5 < v < 1.1 for v in out["op_nets"].values())        # the diode conducts
    # one undo removes both fields and restores the file
    view_commands.apply("sch", path, d, [{"op": "undo"}])
    assert raw(path) == before
    assert "Sim.Library" not in fields(path, "D1") and "Sim.Name" not in fields(path, "D1")


@needs_tools
def test_a_later_run_sees_the_diode_as_native(llm, no_ngspice):
    d, rel, path = circuit()
    with pytest.raises(AssertionError):                    # generated, then ngspice (blocked)
        run(d, rel, {"D1": "generate"})
    import sim_models as sm
    netlist, p = view_sim.export_netlist(d, rel)
    doc, _ = document.load_document(p)
    status = {x["ref"]: x["status"] for x in sm.plan(doc, netlist, os.path.dirname(p))}
    assert status["D1"] == "native"
    assert llm.calls == 1


@needs_tools
def test_points_from_a_table_leave_the_curve_note_out(llm):
    d, rel, _path = circuit()
    llm.answer = with_points([
        {"if_a": 0.01, "vf_v": 0.62, "page": 2, "from_curve": False},
        {"if_a": 0.1, "vf_v": 0.74, "page": 2, "from_curve": False},
        {"if_a": 0.5, "vf_v": 0.86, "page": 2, "from_curve": False},
        {"if_a": 1.0, "vf_v": 1.0, "page": 2, "from_curve": False}])
    assert run(d, rel, {"D1": "generate"})["ok"]
    text = open(os.path.join(d, "sim", "models", "1N4007.lib")).read()
    assert "points read from a curve" not in text and "Pages of the points used: 2\n" in text


@needs_tools
def test_a_refused_fit_changes_nothing_and_is_reported(llm, no_ngspice):
    d, rel, path = circuit()
    llm.answer = with_points([
        {"if_a": 0.01, "vf_v": 1.0, "page": 3, "from_curve": False},
        {"if_a": 0.1, "vf_v": 0.4, "page": 3, "from_curve": False},
        {"if_a": 1.0, "vf_v": 0.9, "page": 3, "from_curve": False}])
    before = raw(path)
    out = run(d, rel, {"D1": "generate"})
    assert out["ok"] and out["ran"] is False
    refusal = out["generate"]["D1"]
    assert refusal["ok"] is False and "refused" in refusal["error"]
    assert refusal["max_error_v"] > 0.03 and refusal["worst_point"]["current_a"] > 0
    assert not os.path.exists(os.path.join(d, "sim", "models"))
    assert raw(path) == before


@needs_tools
def test_an_extraction_without_points_is_a_refusal(llm, no_ngspice):
    d, rel, path = circuit()
    llm.answer = {k: v for k, v in ANSWER.items() if k != "spice"}
    before = raw(path)
    out = run(d, rel, {"D1": "generate"})
    assert out["ran"] is False and "no forward-voltage points" in out["generate"]["D1"]["error"]
    assert raw(path) == before and not os.path.exists(os.path.join(d, "sim", "models"))


@needs_tools
def test_generate_without_a_cached_datasheet_is_400(llm, no_ngspice):
    d, rel, path = circuit(cache=False)
    before = raw(path)
    with pytest.raises(view_sim.SimError) as exc:
        run(d, rel, {"D1": "generate"})
    assert exc.value.code == 400 and "fetch the datasheet first" in str(exc.value)
    assert raw(path) == before and not os.path.exists(os.path.join(d, "sim", "models"))
    assert llm.calls == 0


@needs_tools
def test_generate_for_a_non_diode_is_400(llm, no_ngspice):
    d, rel, path = circuit(connector=True)
    datasheet.store(d, "Conn_01x02", PDF)
    before = raw(path)
    with pytest.raises(view_sim.SimError) as exc:
        run(d, rel, {"D1": "generate", "J1": "generate"})
    assert exc.value.code == 400 and "J1" in str(exc.value)
    assert raw(path) == before and not os.path.exists(os.path.join(d, "sim", "models"))
    assert llm.calls == 0


@needs_tools
def test_the_unmodelled_diode_with_a_datasheet_lists_generate_as_available(llm, no_ngspice):
    d, rel, _path = circuit()
    out = run(d, rel, {})
    assert out["needs_choice"]
    gen = {o["id"]: o for o in out["parts"][0]["options"]}["generate"]
    assert gen["available"] is True
