"""Adapter checks for the deepagents harness.

Runs in the isolated venv (the system interpreter has no langchain-core 1.x):

    .venv-deepagents/bin/python tests/check_agent_deep.py
"""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "scripts", "netloom"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent_core  # noqa: E402
import agent_deep  # noqa: E402

assert agent_deep.available(), "venv must have deepagents"

calls, acts = [], []
agent_core.execute_tool = lambda project_dir, name, args, auto_apply_small=False, apply_mode=None: (
    calls.append((name, args)) or {"ok": True})

counters = {"calls": 0}
tools = agent_deep._tools("/tmp/none", lambda line: None, acts.append, False, counters)
names = [t.name for t in tools]
assert names, "no tools built"
assert all("." not in n for n in names), names          # provider-safe names
assert "model_pcb_add-track" in names and "design_place-symbol" in names

track = next(t for t in tools if t.name == "model_pcb_add-track")
out = track.invoke({"points": [[1, 2], [3, 4]]})
assert calls[-1][0] == "model.pcb.add-track", calls[-1]  # mapped back
assert '"ok": true' in out
assert acts and acts[-1]["label"] == "adding a track", acts[-1]

via = next(t for t in tools if t.name == "model_pcb_add-via")
via.invoke({"at": [5, 6]})
assert calls[-1][0] == "model.pcb.add-via" and acts[-1]["at"] == [5, 6]

# a tool error becomes a JSON result, never an exception into the graph
agent_core.execute_tool = lambda *a, **k: {"ok": False, "error": "nope"}
assert '"ok": false' in track.invoke({"points": [[0, 0], [1, 0]]})

assert counters["calls"] >= 2, counters          # side effects are counted

# a tool exception becomes a JSON error result, never a graph crash
agent_core.execute_tool = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
bad = track.invoke({"points": [[0, 0], [1, 0]]})
assert '"ok": false' in bad and "boom" in bad, bad

# results are capped so one huge listing cannot blow the context
agent_core.execute_tool = lambda *a, **k: {"ok": True, "blob": "x" * 9000}
capped = track.invoke({"points": [[0, 0], [1, 0]]})
assert len(capped) <= agent_deep.RESULT_CAP, len(capped)
shown = json.loads(capped)                        # shortened, still valid JSON
assert shown["blob"].endswith("(truncated)") and shown["truncated"]

# ask mode: the LangChain tools are exactly the ask set, and run in read-only
agent_core.execute_tool = lambda project_dir, name, args, **k: (
    calls.append((name, k)) or {"ok": True})
ask_tools = agent_deep._tools("/tmp/none", lambda line: None, None, False,
                              {"calls": 0}, ask=True)
assert {t.name for t in ask_tools} == {n.replace(".", "_") for n in agent_core.ASK_TOOLS}
ask_tools[0].invoke({})
assert calls[-1][1].get("read_only") is True, calls[-1]

print("OK: %d tools, flattened, mapped, activity, errors contained, results capped"
      % len(tools))
