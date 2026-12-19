"""design.run-spice stores its result and returns the id plus trace summaries."""
import json
import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "scripts", "netloom"))
import agent_core  # noqa: E402
import sim_results  # noqa: E402
import view_sim  # noqa: E402

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def _stub(monkeypatch, out=None, exc=None, seen=None):
    def run(root, body):
        if seen is not None:                 # the record exists before ngspice starts
            names = os.listdir(os.path.join(root, ".netloom", "sim-results"))
            seen.extend(sim_results.read(root, n[:-5])["state"] for n in names)
        if exc:
            raise exc
        return dict(out)
    monkeypatch.setattr(view_sim, "run", run)
    monkeypatch.setattr(view_sim, "run_schematic", run)


def _long(n=5000, traces=30):
    xs = [i * 1e-6 for i in range(n)]
    return {"ok": True, "analysis": "tran", "summary": "s", "errors": [],
            "x": {"name": "time", "values": xs},
            "traces": [{"name": "V(n%d)" % t, "unit": "V",
                        "values": [(i % 100) / 10.0 for i in range(n)]}
                       for t in range(traces)]}


def test_done_record_and_summaries_without_samples(monkeypatch, tmp_path):
    seen = []
    _stub(monkeypatch, _long(200, 2), seen=seen)
    out = agent_core.execute_tool(str(tmp_path), "design.run-spice", {"text": "x\n.end\n"})
    assert seen == ["running"]
    rec = sim_results.read(str(tmp_path), out["result_id"])
    assert rec["state"] == "done" and len(rec["result"]["traces"]) == 2
    row = out["trace_summaries"][0]
    assert set(row) == {"name", "unit", "min", "max", "mean", "period"}
    assert row["name"] == "V(n0)" and row["max"] == 9.9
    assert "values" not in json.dumps(out)


def test_long_transient_stays_within_cap(monkeypatch, tmp_path):
    _stub(monkeypatch, _long())
    out = agent_core.execute_tool(str(tmp_path), "design.run-spice", {"text": "x\n.end\n"})
    text = agent_core.result_text(out)
    assert len(text) <= agent_core.TOOL_RESULT_CAP
    assert '"values"' not in text and '"x"' not in text
    assert out["result_id"] in text


def test_sim_error_is_stored_failed(monkeypatch, tmp_path):
    _stub(monkeypatch, exc=view_sim.SimError(404, "no such file"))
    out = agent_core.execute_tool(str(tmp_path), "design.run-spice", {"file": "a.kicad_sch"})
    assert out["ok"] is False and "no such file" in out["error"]
    rec = sim_results.read(str(tmp_path), out["result_id"])
    assert rec["state"] == "failed" and "no such file" in rec["error"]


def test_ngspice_failure_is_stored_failed(monkeypatch, tmp_path):
    _stub(monkeypatch, {"ok": False, "returncode": 1, "errors": ["singular matrix"]})
    out = agent_core.execute_tool(str(tmp_path), "design.run-spice", {"text": "x\n.end\n"})
    assert out["ok"] is False
    rec = sim_results.read(str(tmp_path), out["result_id"])
    assert rec["state"] == "failed" and "singular matrix" in rec["error"]


def test_needs_choice_is_not_stored_done(monkeypatch, tmp_path):
    _stub(monkeypatch, {"ok": True, "ran": False, "needs_choice": True, "parts": []})
    out = agent_core.execute_tool(str(tmp_path), "design.run-spice", {"file": "a.kicad_sch"})
    assert "trace_summaries" not in out
    assert sim_results.read(str(tmp_path), out["result_id"])["state"] != "done"


def test_op_values_are_returned(monkeypatch, tmp_path):
    _stub(monkeypatch, {"ok": True, "analysis": "op", "op": {"v(out)": 2.5}, "traces": []})
    out = agent_core.execute_tool(str(tmp_path), "design.run-spice", {"text": "x\n.end\n"})
    assert out["op"] == {"v(out)": 2.5} and out["result_id"]


def test_prompts_and_description_mention_the_plot_block():
    assert "```netloom-plot" in agent_core.system_prompt(".")
    assert "netloom-plot" in agent_core.short_system_prompt(".")
    tool = next(t for t in agent_core.tool_schemas()
                if t["function"]["name"] == "design.run-spice")
    assert "result_id" in tool["function"]["description"]


def test_chat_history_passes_plot_block_text(monkeypatch, tmp_path):
    body = 'Peak 5 V\n```netloom-plot\n{"result": "sr-0123456789ab"}\n```'
    rows = [{"role": "user", "text": "simulate"},
            {"role": "agent", "text": body, "segments": [{"kind": "plot"}]}]
    monkeypatch.setattr(agent_core.ev, "read_chat_tail", lambda *a, **k: (rows, 0))
    hist = agent_core.chat_history(str(tmp_path), "main")
    assert hist[-1] == {"role": "assistant", "content": body}


@pytest.mark.skipif(shutil.which("ngspice") is None,
                    reason="ngspice not found; engine-dependent check skipped")
@pytest.mark.parametrize("analysis", [{"analysis": "tran", "step": "1u", "stop": "1m"},
                                      {"analysis": "ac"}, {"analysis": "dc", "source": "V1",
                                                           "start": "0", "stop": "5", "step": "1"},
                                      {"analysis": "op"}])
def test_real_deck_runs_store_a_result(tmp_path, analysis):
    deck = open(os.path.join(ROOT, "samples", "spice", "rc_lowpass.cir")).read()
    out = agent_core.execute_tool(str(tmp_path), "design.run-spice", dict(analysis, text=deck))
    assert out["result_id"]
    assert sim_results.read(str(tmp_path), out["result_id"])["state"] in ("done", "failed")
    assert '"values"' not in agent_core.result_text(out)


@pytest.mark.skipif(shutil.which("ngspice") is None or shutil.which("kicad-cli") is None,
                    reason="ngspice / kicad-cli not found; engine-dependent check skipped")
def test_real_schematic_run(tmp_path):
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), str(tmp_path / "p"))
    out = agent_core.execute_tool(str(tmp_path / "p"), "design.run-spice",
                                  {"file": "rc_led.kicad_sch", "analysis": "op"})
    assert out["result_id"]
