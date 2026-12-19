#!/usr/bin/env python3
"""assert checks for G3a saved SIM graphs (sim_graphs_* helpers + page wiring)."""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
              "..", "scripts", "netloom"))
import netloom as ev  # noqa: E402

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
PAGE = os.path.join(ROOT, "scripts", "netloom", "netloom_page.html")
SRC = os.path.join(ROOT, "scripts", "netloom", "netloom.py")


def check(d):
    assert ev.sim_graphs_load(d) == {"graphs": {}}          # empty store

    state = {"kind": "ac", "an": 1, "show": ["V(out)", "V(in)"], "xlog": True,
             "ylog": False, "xrange": [1.0, 1000000.0], "yrange": [-1.2, 1.2]}
    entry = ev.sim_graph_save(d, "bode", state)
    assert entry is not None
    got = ev.sim_graphs_load(d)["graphs"]["bode"]
    assert got == entry                              # save + load round-trips
    assert got["kind"] == "ac" and got["an"] == 1
    assert got["show"] == ["V(out)", "V(in)"]
    assert got["xlog"] is True and got["ylog"] is False
    assert got["xrange"] == [1.0, 1000000.0] and got["yrange"] == [-1.2, 1.2]
    assert got["saved"]
    assert os.path.isfile(os.path.join(d, "sim", "graphs.json"))

    # upsert + second graph + delete
    ev.sim_graph_save(d, "bode", {"kind": "tran", "show": ["V(out)"]})
    assert ev.sim_graphs_load(d)["graphs"]["bode"]["show"] == ["V(out)"]
    ev.sim_graph_save(d, "phase", {"kind": "ac", "show": [], "xrange": [2, 1]})
    assert sorted(ev.sim_graphs_load(d)["graphs"]) == ["bode", "phase"]
    assert ev.sim_graphs_load(d)["graphs"]["phase"]["xrange"] is None  # bad pair dropped
    assert ev.sim_graph_delete(d, "phase") is True
    assert ev.sim_graph_delete(d, "phase") is False         # already gone
    assert sorted(ev.sim_graphs_load(d)["graphs"]) == ["bode"]

    # trust boundary: junk names and junk payloads never reach the store
    assert ev.sim_graph_save(d, "bad/name", state) is None
    assert ev.sim_graph_save(d, "", state) is None
    assert ev.sim_graph_save(d, "x" * 65, state) is None
    assert ev.sim_graph_save(d, "x", "not a dict") is None
    assert sorted(ev.sim_graphs_load(d)["graphs"]) == ["bode"]

    # graphs.json must never shadow the measures json in <project>/sim
    sim = os.path.join(d, "sim")
    assert ev.sim_measures_json(sim) is None
    with open(os.path.join(sim, "measures.json"), "w", encoding="utf-8") as fh:
        json.dump({"measures": {"vout": 1.0}}, fh)
    hit = ev.sim_measures_json(sim)
    assert hit and hit.endswith("measures.json")

    # page wiring: saved-graph ids sit outside render()'s write set
    with open(PAGE, encoding="utf-8") as fh:
        html = fh.read()
    for _id in ("simgbar", "simgsel", "simgname", "simgsave", "simgdel", "simgx",
                "simgy", "simgx0", "simgx1", "simgy0", "simgy1"):
        assert 'id="%s"' % _id in html, _id
    assert '"/sim/graphs"' in html
    assert "function simApplyGraph" in html and "simgMaybeAuto" in html
    assert '"netloom.sim.graph"' in html
    assert "simState.xr" in html and "simState.yr" in html  # axis range overrides

    with open(SRC, encoding="utf-8") as fh:
        src = fh.read()
    assert src.count('if path == "/sim/graphs":') == 2
    assert "def handle_sim_graphs" in src and "def sim_graphs_load" in src
    print("PASS")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        check(tmp)


if __name__ == "__main__":
    main()
