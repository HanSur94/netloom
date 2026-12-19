"""tests/test_agent_core.py - M4 in-process agent: whitelist, ghost policy,
and a MOCKED (no-network) urllib LLM round trip.

Three contracts are pinned here:

  1. The agent tool schema is a STRICT whitelist: only the M3 model edit ops
     (MODEL_EDIT_OPS minus undo/redo) and the read-only queries. Nothing else
     is ever offered to the model.

  2. The destructive-vs-small classification: delete / rewire-move of routed
     copper / Edge.Cuts / fab ALWAYS gate; a single move/label/wire/add is
     small (auto-apply eligible); anything unclassified gates.

  3. run_agent drives one chat turn against a monkeypatched urllib opener (no
     network): a tool call is executed and its result fed back, edits land in
     the ghost queue (or auto-apply when small + the setting is on), and the
     final text reaches the chat transcript as role "agent".
"""
import json
import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "scripts", "netloom")))
import netloom as ev  # noqa: E402
import agent_core as ac  # noqa: E402
from netloomcore import library  # noqa: E402

needs_libs = pytest.mark.skipif(library.find_symbol("Device:R") is None,
                                reason="KiCad symbol libraries not installed")

SCH = "rc_led.kicad_sch"


def make_project(tmp_path):
    """temp copy of samples/rc_led as a project dir."""
    src = os.path.abspath(os.path.join(os.path.dirname(__file__), "..",
                                       "samples", "rc_led"))
    proj = str(tmp_path / "proj")
    shutil.copytree(src, proj)
    return proj


def edit_request(kind="sch", op="add-label", **args):
    payload = {"kind": kind, "file": SCH if kind == "sch" else "rc_led.kicad_pcb",
               "op": op, "args": args}
    return ev.model_edit_request(payload)


# ---- 1. tool schema is a strict whitelist --------------------------------- #

def test_tool_names_are_the_whitelist(monkeypatch):
    monkeypatch.setenv("NETLOOM_BOARDREPO_TOKEN", "tok")  # boardrepo.open needs a token
    names = {t["function"]["name"] for t in ac.tool_schemas()}
    expected_edit = {"model.%s.%s" % (k, o)
                     for k, ops in ev.MODEL_EDIT_OPS.items()
                     for o in ops if o not in ac.NO_HISTORY_OPS + ac.INTERNAL_OPS}
    expected = expected_edit | set(ac.READONLY_TOOLS) | set(ac.EXTRA_TOOLS)
    assert names == expected, (names ^ expected)


def test_no_history_ops_in_schema():
    names = {t["function"]["name"] for t in ac.tool_schemas()}
    assert not any(n.endswith(".undo") or n.endswith(".redo") for n in names)
    assert "model.pcb.undo" not in names and "model.sch.redo" not in names


def test_edit_tool_params_match_model_ops():
    by_name = {t["function"]["name"]: t["function"] for t in ac.tool_schemas()}
    for kind, ops in ev.MODEL_EDIT_OPS.items():
        for op, spec in ops.items():
            if op in ac.NO_HISTORY_OPS + ac.INTERNAL_OPS:
                continue
            fn = by_name[ac.tool_name(kind, op)]
            props = fn["parameters"]["properties"]
            req = set(fn["parameters"]["required"])
            # args carry over one-to-one, plus the file selector
            assert set(props) == set(spec["args"]) | {"file"}, (kind, op)
            assert req == {a for a, r in spec["args"].items()
                           if not r.get("optional")}, (kind, op)
            assert fn["parameters"]["additionalProperties"] is False


def test_readonly_tools_present_and_whitelisted():
    names = {t["function"]["name"] for t in ac.tool_schemas()}
    assert set(ac.READONLY_TOOLS) <= names
    assert set(ac.RUN_TOOL_MAP) <= names
    assert ac.RUN_TOOL_MAP == {"run.kicad_drc": "drc", "run.kicad_erc": "erc"}


def test_edit_tool_map_covers_all_editable_ops():
    m = ac.edit_tool_map()
    for kind, ops in ev.MODEL_EDIT_OPS.items():
        for op in ops:
            if op in ac.NO_HISTORY_OPS + ac.INTERNAL_OPS:
                continue
            assert m[ac.tool_name(kind, op)] == (kind, op)
    assert ac.parse_tool_name("model.pcb.add-track") == ("pcb", "add-track")
    assert ac.parse_tool_name("run.kicad_drc") is None
    assert ac.parse_tool_name("model.undo") is None


# ---- 2. destructive-vs-small classification ------------------------------ #

def test_delete_and_rewire_are_destructive():
    assert ev.classify_request(edit_request(op="delete-items", ids=["a"]))[0]
    assert ev.classify_request(
        {"kind": "pcb", "op": "move-track-endpoint",
         "args": {"segment": "s", "end": "start", "to": [0, 0]}})[0]


def test_add_ops_are_small():
    for req in (edit_request(op="add-label", text="N", at=[0, 0]),
                edit_request(op="add-wire", points=[[0, 0], [1, 1]]),
                edit_request(op="add-power", name="GND", at=[0, 0]),
                edit_request(kind="pcb", op="add-track", points=[[0, 0], [1, 1]]),
                edit_request(kind="pcb", op="add-via", at=[0, 0])):
        destructive, reason = ev.classify_request(req)
        assert not destructive, reason


def test_move_of_routed_copper_is_destructive():
    info = {"a": {"kind": "segment", "layer": "F.Cu"}}
    assert ev.classify_request(
        edit_request(kind="pcb", op="move-items", ids=["a"], dx=1, dy=1),
        info)[0]
    info = {"a": {"kind": "via", "layer": "F.Cu"}}
    assert ev.classify_request(
        edit_request(kind="pcb", op="move-items", ids=["a"], dx=1, dy=1),
        info)[0]


def test_edge_cuts_and_fab_moves_are_destructive():
    for layer in ("Edge.Cuts", "F.Fab", "B.Fab"):
        info = {"a": {"kind": "gr_line", "layer": layer}}
        assert ev.classify_request(
            edit_request(kind="pcb", op="move-items", ids=["a"], dx=1, dy=1),
            info)[0], layer


def test_single_move_is_small_and_bulk_move_is_destructive():
    info = {"a": {"kind": "footprint", "layer": "F.Cu"}}
    assert not ev.classify_request(
        edit_request(kind="pcb", op="move-items", ids=["a"], dx=1, dy=1), info)[0]
    # schematic symbols carry no board layer -> single move/rotate is small
    sym = {"a": {"kind": "symbol", "layer": None}}
    assert not ev.classify_request(
        edit_request(op="rotate-items", ids=["a"], angle=90), sym)[0]
    two = {"a": {"kind": "symbol", "layer": None},
           "b": {"kind": "symbol", "layer": None}}
    assert ev.classify_request(
        edit_request(op="move-items", ids=["a", "b"], dx=1, dy=1), two)[0]


def test_unclassified_and_unknown_target_gate():
    assert ev.classify_request(
        edit_request(kind="pcb", op="move-items", ids=["a"], dx=1, dy=1), {})[0]


def test_ghost_policy_is_total():
    for req in (edit_request(op="delete-items", ids=["a"]),
                edit_request(op="add-label", text="N", at=[0, 0])):
        out = ev.classify_request(req)
        assert isinstance(out, tuple) and len(out) == 2
        assert isinstance(out[0], bool) and isinstance(out[1], str)


# ---- 3. mocked urllib LLM round trip (no network) ------------------------ #

class _FakeResp:
    def __init__(self, payload):
        self._payload = payload

    def read(self):
        return json.dumps(self._payload).encode("utf-8")

    def close(self):
        pass


def _tool_call(name, arguments, call_id="call_1"):
    return {"id": call_id, "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments)}}


def _install_fake_llm(monkey_payloads, captured):
    """replace agent_core._urlopen with a canned, offline responder."""
    def fake_urlopen(req, timeout=None):
        captured.append(json.loads(req.data.decode("utf-8")))
        return _FakeResp(monkey_payloads.pop(0))
    return fake_urlopen


def test_llm_round_trip_feeds_tool_result_back(tmp_path):
    proj = make_project(tmp_path)
    captured = []
    payloads = [
        {"choices": [{"message": {
            "role": "assistant", "content": "",
            "tool_calls": [_tool_call(
                "model.sch.add-label",
                {"file": SCH, "text": "NETX", "at": [100, 100]})]}}]},
        {"choices": [{"message": {"role": "assistant",
                                  "content": "label placed"}}]},
    ]
    orig = ac._urlopen
    orig_env = os.environ.get("OPENAI_API_KEY")
    ac._urlopen = _install_fake_llm(payloads, captured)
    os.environ["OPENAI_API_KEY"] = "test-key"
    try:
        result = ac.run_agent(proj, "add a label", auto_apply_small=True)
    finally:
        ac._urlopen = orig
        if orig_env is None:
            os.environ.pop("OPENAI_API_KEY", None)
        else:
            os.environ["OPENAI_API_KEY"] = orig_env

    assert result["ok"] and result["text"] == "label placed"
    assert result["steps"] == 2
    # first request offered only whitelisted tools
    first_tools = {t["function"]["name"] for t in captured[0]["tools"]}
    # the wire vocabulary is flattened: some providers reject dotted names
    assert first_tools == {t["function"]["name"].replace(".", "_")
                           for t in ac.tool_schemas()}
    # second request carried the tool result back
    roles = [m["role"] for m in captured[1]["messages"]]
    assert "tool" in roles
    tool_msg = [m for m in captured[1]["messages"] if m["role"] == "tool"][0]
    assert json.loads(tool_msg["content"])["ok"] is True
    # the edit auto-applied (small + setting on) and reached the file
    with open(os.path.join(proj, SCH), encoding="utf-8") as fh:
        assert "NETX" in fh.read()
    # final text reached the transcript as role agent
    rows, _ = ev.read_chat_rows(ev.chat_path(proj, ev.CHAT_MAIN))
    assert any(r["role"] == "agent" and "label placed" in r["text"]
               for r in rows)


def _assert_mermaid_hint(prompt):
    assert "```mermaid" in prompt
    assert "architecture" in prompt and "power tree" in prompt
    assert "block" in prompt and "flow" in prompt


def test_system_prompt_asks_for_mermaid_diagrams(tmp_path):
    prompt = ac.system_prompt(str(tmp_path))
    _assert_mermaid_hint(prompt)
    assert "Every edit is staged" in prompt and "Never invent tool names" in prompt


def test_system_prompt_has_the_datasheet_to_part_rule(tmp_path):
    prompt = ac.system_prompt(str(tmp_path))
    for word in ("design.import-part", "parts.generate", "parts.generate-revise",
                 "pin table", "agent.ask", "design.place-symbol", "lib_id",
                 "invent nothing"):
        assert word in prompt, word
    # search order: cached datasheets, chat attachments, then web.search
    assert (prompt.index("cached") < prompt.index("chat attachments")
            < prompt.index("<MPN> datasheet pdf"))
    assert "manufacturer" in prompt
    # the web step is conditional on the tool being available
    assert "only if a web search tool is available" in prompt


def test_run_agent_sends_the_mermaid_hint_as_first_system_message(tmp_path):
    proj = make_project(tmp_path)
    captured = []
    payloads = [{"choices": [{"message": {"role": "assistant",
                                          "content": "ok"}}]}]
    orig = ac._urlopen
    orig_env = os.environ.get("OPENAI_API_KEY")
    ac._urlopen = _install_fake_llm(payloads, captured)
    os.environ["OPENAI_API_KEY"] = "test-key"
    try:
        ac.run_agent(proj, "show the power tree")
    finally:
        ac._urlopen = orig
        if orig_env is None:
            os.environ.pop("OPENAI_API_KEY", None)
        else:
            os.environ["OPENAI_API_KEY"] = orig_env
    first = captured[0]["messages"][0]
    assert first["role"] == "system"
    _assert_mermaid_hint(first["content"])


def test_llm_round_trip_parks_ghost_when_not_auto_applied(tmp_path):
    proj = make_project(tmp_path)
    captured = []
    payloads = [
        {"choices": [{"message": {
            "role": "assistant", "content": "",
            "tool_calls": [_tool_call(
                "model.sch.delete-items", {"file": SCH, "ids": ["nope"]})]}}]},
        {"choices": [{"message": {"role": "assistant", "content": "done"}}]},
    ]
    orig = ac._urlopen
    orig_env = os.environ.get("OPENAI_API_KEY")
    ac._urlopen = _install_fake_llm(payloads, captured)
    os.environ["OPENAI_API_KEY"] = "test-key"
    try:
        result = ac.run_agent(proj, "clean up", auto_apply_small=False)
    finally:
        ac._urlopen = orig
        if orig_env is None:
            os.environ.pop("OPENAI_API_KEY", None)
        else:
            os.environ["OPENAI_API_KEY"] = orig_env
    assert result["ok"] and result["text"] == "done"
    # destructive delete -> parked as a pending ghost, file untouched
    ghosts = ev.read_ghosts(proj)
    assert len(ghosts) == 1 and ghosts[0]["status"] == "pending"
    assert ghosts[0]["class"] == "destructive"


def test_execute_tool_rejects_unknown_and_history(tmp_path):
    proj = make_project(tmp_path)
    assert not ac.execute_tool(proj, "model.pcb.undo", {})["ok"]
    assert not ac.execute_tool(proj, "rm -rf /", {})["ok"]
    assert not ac.execute_tool(proj, "model.list-items", {"kind": "nope"})["ok"]


def test_ghost_preview_does_not_write(tmp_path):
    proj = make_project(tmp_path)
    before = open(os.path.join(proj, SCH), encoding="utf-8").read()
    req = edit_request(op="add-label", text="PREVIEW", at=[50, 50])
    ghost = ev.model_edit_preview(proj, req)
    after = open(os.path.join(proj, SCH), encoding="utf-8").read()
    assert before == after                    # nothing persisted
    assert ghost["added"] or ghost["changed"] or ghost["removed"]


def test_ghost_resolve_apply_then_drop(tmp_path):
    proj = make_project(tmp_path)
    req = edit_request(op="add-label", text="APPLIED", at=[60, 60])
    entry = ev.ghost_add(proj, req, ev.model_edit_preview(proj, req),
                        destructive=False, reason="add")
    assert ev.read_ghosts(proj)[0]["id"] == entry["id"]
    # dismiss on a second ghost drops it
    req2 = edit_request(op="add-label", text="DROPPED", at=[70, 70])
    entry2 = ev.ghost_add(proj, req2, {}, destructive=False, reason="add")
    rep, err = ev.ghost_resolve(proj, entry2["id"], "dismiss")
    assert err is None and rep["status"] == "dismissed"
    assert all(g["id"] != entry2["id"] for g in ev.read_ghosts(proj))
    # apply writes through + records on the undo ledger
    rep, err = ev.ghost_resolve(proj, entry["id"], "apply")
    assert err is None and rep["status"] == "applied"
    assert "APPLIED" in open(os.path.join(proj, SCH), encoding="utf-8").read()
    assert ev.read_ghosts(proj) == []



# ---- 4. ask mode: read-only tool set, dispatcher guard, native loop ------- #

ASK_SET = {"model.list-items", "design.comments", "run.kicad_drc", "run.kicad_erc",
           "design.search-parts", "design.search-footprints",
           "design.run-spice", "design.run-firmware", "run.render", "run.netlist", "run.bom",
           "view.schematic",            # renders the sheet, writes only scratch
           "view.pcb",                  # draws the board, writes only scratch
           "view.3d",                   # renders a scratch copy of the board in 3D
           "view.current",              # the user's own view, through the view tools
           "design.board-setup",       # reads the rules, classes and stackup
           # reading documents changes no design file (a fetched datasheet is a cache)
           "parts.datasheet", "parts.show-datasheet",
           "doc.view-image", "doc.search", "doc.read",
           "design.read-example",      # reads an example into a description, writes nothing
           "design.assembly",          # reads the assembly file and its checks
           "calc.trace-width", "calc.impedance", "calc.via-current",  # pure calculators
           "web.search", "web.fetch"}  # read the web (cache only); offered with Web access on


def _names(tools):
    return {t["function"]["name"] for t in tools}


def test_ask_schema_is_exactly_the_ask_set_with_full_entries():
    assert set(ac.ASK_TOOLS) == ASK_SET
    full = {t["function"]["name"]: t for t in ac.tool_schemas()}
    ask = ac.tool_schemas(ask=True)
    assert _names(ask) == ASK_SET
    for t in ask:
        assert t == full[t["function"]["name"]]


def test_default_schema_is_still_the_full_list():
    names = _names(ac.tool_schemas())
    assert "model.pcb.add-track" in names and "agent.ghosts" in names
    assert "run.export-fab" in names and len(names) > len(ASK_SET)


def test_read_only_execute_refuses_every_non_ask_tool(tmp_path):
    proj = make_project(tmp_path)
    def snapshot():
        return {f: open(os.path.join(proj, f), "rb").read()
                for f in os.listdir(proj)
                if os.path.isfile(os.path.join(proj, f))}
    before = snapshot()
    refused = [n for n in _names(ac.tool_schemas()) if n not in ASK_SET]
    refused += ["design.place-symbol", "agent.ghosts"]
    for name in refused:
        for auto in (False, True):
            args = {"action": "apply"} if name == "agent.ghosts" else {}
            res = ac.execute_tool(proj, name, args, auto_apply_small=auto,
                                  read_only=True)
            assert res["ok"] is False and res["error"], name
    assert ev.read_ghosts(proj) == []
    assert snapshot() == before


def test_read_only_execute_still_reads(tmp_path):
    proj = make_project(tmp_path)
    res = ac.execute_tool(proj, "model.list-items", {"kind": "pcb"},
                          read_only=True)
    assert res["ok"] is True and res["counts"]


def test_normal_execute_still_stages_a_ghost(tmp_path):
    proj = make_project(tmp_path)
    res = ac.execute_tool(proj, "model.pcb.add-track", _TRACK)
    assert res["ok"] is True
    assert len(ev.read_ghosts(proj)) == 1


_TRACK = {"file": "rc_led.kicad_pcb", "points": [[100, 100], [105, 100]]}


def test_ask_turn_offers_ask_set_every_call_and_survives_a_forced_write(monkeypatch, tmp_path):
    proj = make_project(tmp_path)
    pcb = os.path.join(proj, "rc_led.kicad_pcb")
    before = open(pcb, "rb").read()
    offered, fed_back = [], []
    script = [
        {"content": "", "tool_calls": [_tool_call("model_pcb_add-track", _TRACK)]},
        {"content": "", "tool_calls": [_tool_call("model_list-items",
                                                  {"kind": "pcb"}, "c2")]},
        {"content": "read only, nothing changed"},
    ]

    def complete(messages, tools):
        offered.append({t["function"]["name"].replace("_", ".", 1) for t in tools})
        fed_back.append([m for m in messages if m["role"] == "tool"])
        return script.pop(0)

    monkeypatch.setattr(ac, "chat_complete", complete)
    out = ac.run_agent(proj, "add a track", emit=lambda line: None, ask=True)
    assert out["ok"] and out["text"] == "read only, nothing changed"
    assert len(offered) == 3
    assert offered[0] == offered[-1]
    wire = {n.replace(".", "_") for n in ASK_SET}
    assert wire == {t for t in
                    {x["function"]["name"] for x in _flat(ac.tool_schemas(ask=True))}}
    first = json.loads(fed_back[1][0]["content"])
    assert first["ok"] is False and first["error"]
    assert ev.read_ghosts(proj) == []
    assert open(pcb, "rb").read() == before


def _flat(tools):
    import copy
    out = copy.deepcopy(tools)
    for t in out:
        t["function"]["name"] = t["function"]["name"].replace(".", "_")
    return out


def test_ask_prompt_says_read_only():
    assert "read-only" in ac.system_prompt(".", ask=True).lower()
    assert "read-only" not in ac.system_prompt(".").lower()

if __name__ == "__main__":
    fns = sorted((n, f) for n, f in list(globals().items())
                 if n.startswith("test_") and callable(f))
    for name, fn in fns:
        fn()
        print("ok", name)


def test_tool_names_are_flattened_for_providers_that_reject_dots(monkeypatch):
    """DeepSeek accepts only ^[a-zA-Z0-9_-]+$ tool names; the dotted vocabulary
    goes out flattened and the model's call maps back to the real name."""
    import json
    import re
    import agent_core

    seen = {}

    def fake_complete(messages, tools):
        seen["names"] = [t["function"]["name"] for t in tools]
        assert all(re.fullmatch(r"[a-zA-Z0-9_-]+", n) for n in seen["names"])
        # the model answers with the flattened name
        call = {"id": "c1", "type": "function",
                "function": {"name": "model_pcb_add-via",
                             "arguments": json.dumps({"at": [1, 2]})}}
        return {"content": "", "tool_calls": [call]}

    executed = []

    def fake_execute(project_dir, name, arguments, auto_apply_small=False):
        executed.append(name)
        return {"ok": True}

    monkeypatch.setattr(agent_core, "chat_complete", fake_complete)
    monkeypatch.setattr(agent_core, "execute_tool", fake_execute)
    # stop after the first tool call: the second completion returns no calls
    calls = {"n": 0}

    def complete(messages, tools):
        calls["n"] += 1
        if calls["n"] == 1:
            return fake_complete(messages, tools)
        return {"content": "done"}

    monkeypatch.setattr(agent_core, "chat_complete", complete)
    out = agent_core.run_agent(".", "add a via", emit=lambda line: None, on_activity=None)
    assert out["ok"] is True
    assert "model_pcb_add-via" in seen["names"]
    assert executed == ["model.pcb.add-via"]


def test_place_symbol_tool_adds_a_part(tmp_path):
    """The agent can place library symbols; the editor's place-symbol does the
    work (library lookup, reference, ledger), so the result is a real D2."""
    import os
    import shutil
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    from netloomcore import library

    if library.system_dir() is None:
        import pytest
        pytest.skip("KiCad symbol libraries not installed")
    import agent_core
    from netloomcore.schematic import document as sd

    proj = tmp_path / "proj"
    proj.mkdir()
    for name in ("rc_led.kicad_sch", "rc_led.kicad_pro", "sym-lib-table",
                 "fp-lib-table"):
        shutil.copy(os.path.join(ROOT, "samples", "rc_led", name), proj)
    out = agent_core.execute_tool(str(proj), "design.place-symbol",
                                 {"lib_id": "Device:LED", "at": [120, 90]},
                                 apply_mode="small")
    assert out["ok"] is True, out
    assert out["reference"] in ("D2", "D3")
    doc, _ = sd.load_document(str(proj / "rc_led.kicad_sch"))
    assert any(s["ref"] == out["reference"] for s in doc["symbols"])
    # bad arguments are refused, never guessed
    assert agent_core.execute_tool(str(proj), "design.place-symbol",
                                  {"lib_id": "LED", "at": [0, 0]})["ok"] is False
    assert agent_core.execute_tool(str(proj), "design.place-symbol",
                                  {"lib_id": "Nope:Nope", "at": [0, 0]})["ok"] is False


def test_the_agent_remembers_the_transcript(tmp_path, monkeypatch):
    """Continuity: prior user/agent turns ride along as chat messages, tool
    narration does not, and the message being answered appears once."""
    import agent_core
    import netloom as ev

    proj = str(tmp_path)
    ev.chat_append(proj, "add an led", "1", channel="main", role="user")
    ev.chat_append(proj, "→ model.list-items {\"kind\": \"sch\"}", "2", channel="main")
    ev.chat_append(proj, "Platziert: D2 (Device:LED).", "3", channel="main")
    ev.chat_append(proj, "und wo?", "4", channel="main", role="user")

    seen = {}

    def complete(messages, tools):
        seen["messages"] = messages
        return {"content": "D2 steht bei [118, 96].", "tool_calls": []}

    monkeypatch.setattr(agent_core, "chat_complete", complete)
    out = agent_core.run_agent(proj, "und wo?", channel="main",
                               emit=lambda line: None)
    assert out["ok"] is True
    msgs = seen["messages"]
    assert msgs[0]["role"] == "system"
    convo = [(m["role"], m["content"]) for m in msgs[1:]]
    assert ("user", "add an led") in convo
    assert ("assistant", "Platziert: D2 (Device:LED).") in convo
    assert not any("model.list-items" in c for _r, c in convo)
    assert convo.count(("user", "und wo?")) == 1


@needs_libs
def test_search_parts_hits_the_local_kicad_library(tmp_path):
    import agent_core
    out = agent_core.execute_tool(str(tmp_path), "design.search-parts",
                                 {"query": "LED", "limit": 3})
    assert out["ok"] and out["source"] == "kicad" and out["results"]
    row = out["results"][0]
    assert row.get("lib_id") and ":" in row["lib_id"]
    assert agent_core.activity_of("design.search-parts", {"query": "LED"})["label"] == "searching parts"


def test_search_parts_refuses_bad_arguments(tmp_path):
    import agent_core
    for bad in ({"query": ""}, {"query": "x" * 100}, {"query": "led", "source": "google"}):
        assert agent_core.execute_tool(str(tmp_path), "design.search-parts", bad)["ok"] is False


def test_run_spice_executes_a_sample_deck():
    import shutil
    import agent_core
    if shutil.which("ngspice") is None:
        import pytest
        pytest.skip("ngspice not installed")
    out = agent_core.execute_tool(".", "design.run-spice",
                                 {"file": "samples/spice/rc_lowpass.cir"})
    assert out["ok"] is True and out["returncode"] == 0
    assert out["measures"].get("v_final") is not None
    assert isinstance(out["traces"], int) and "log_tail" in out
    assert agent_core.activity_of("design.run-spice", {})["label"] == "running SPICE"


def test_run_spice_refuses_empty_and_oversized_input(tmp_path):
    import agent_core
    assert agent_core.execute_tool(str(tmp_path), "design.run-spice", {})["ok"] is False
    huge = agent_core.execute_tool(str(tmp_path), "design.run-spice",
                                  {"text": "x" * 70000})
    assert huge["ok"] is False


# ---- per-turn usage on the closing transcript row ------------------------- #

def _turn(tmp_path, monkeypatch, payloads, steps=None):
    """Run one turn against canned responses; returns the transcript rows."""
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(ac, "_urlopen", _install_fake_llm(list(payloads), []))
    monkeypatch.setattr(ac, "execute_tool", lambda *a, **k: {"ok": True})
    proj = str(tmp_path)
    ac.run_agent(proj, "go", channel="main", msg_id="m1", steps=steps)
    rows, _ = ev.read_chat_tail(proj, channel="main")
    return rows


def _reply(content="", calls=None, usage=None):
    data = {"choices": [{"message": {"role": "assistant", "content": content,
                                     "tool_calls": calls or []}}]}
    if usage is not None:
        data["usage"] = usage
    return data


def _call():
    return [_tool_call("model.sch.add-label", {"file": SCH, "text": "N", "at": [1, 1]})]


def test_usage_of_all_responses_is_summed_on_the_final_reply(tmp_path, monkeypatch):
    rows = _turn(tmp_path, monkeypatch, [
        _reply(calls=_call(), usage={"prompt_tokens": 100, "completion_tokens": 10}),
        _reply("done", usage={"prompt_tokens": 150, "completion_tokens": 20})])
    assert [r["text"] for r in rows if "usage" in r] == ["done"]
    assert rows[-1]["usage"] == {"input_tokens": 250, "output_tokens": 30}


def test_cost_is_kept_only_when_every_response_reported_one(tmp_path, monkeypatch):
    u = {"prompt_tokens": 1, "completion_tokens": 2}
    rows = _turn(tmp_path, monkeypatch, [
        _reply(calls=_call(), usage=dict(u, cost=0.25)), _reply("a", usage=dict(u, cost=0.5))])
    assert rows[-1]["usage"] == {"input_tokens": 2, "output_tokens": 4,
                                 "cost": 0.75, "currency": "USD"}
    rows = _turn(tmp_path, monkeypatch, [
        _reply(calls=_call(), usage=dict(u, cost=0.25)), _reply("b", usage=u)])
    assert rows[-1]["usage"] == {"input_tokens": 2, "output_tokens": 4}


def test_no_usage_field_means_no_usage_on_the_row(tmp_path, monkeypatch):
    rows = _turn(tmp_path, monkeypatch, [_reply("plain")])
    assert "usage" not in rows[-1]


def test_the_step_budget_line_closes_the_turn_with_usage(tmp_path, monkeypatch):
    rows = _turn(tmp_path, monkeypatch, [
        _reply(calls=_call(), usage={"prompt_tokens": 5, "completion_tokens": 6})], steps=1)
    assert rows[-1]["text"].startswith("agent step budget reached")
    assert rows[-1]["usage"] == {"input_tokens": 5, "output_tokens": 6}
    assert [r for r in rows[:-1] if "usage" in r] == []


# ---- 4. scope guard: edits outside the named parts/nets are flagged ------- #

def _sch_ids(proj):
    model = ev.model_edit_model("sch", os.path.join(proj, SCH))
    return {s["reference"]: s["uuid"] for s in model.items()["symbols"]}


def _move(proj, *refs):
    ids = _sch_ids(proj)
    return {"file": SCH, "ids": [ids[r] for r in refs], "dx": 1, "dy": 0}


def test_scope_flags_an_out_of_scope_edit_even_with_auto_apply(tmp_path):
    proj = make_project(tmp_path)
    scope = {"R1"}
    ok = ac.execute_tool(proj, "model.sch.set-value",
                         {"file": SCH, "id": "R1", "value": "10k"},
                         auto_apply_small=True, scope=scope)
    assert ok["applied"] is True and ok["class"] == "small"
    assert "out_of_scope" not in ok
    bad = ac.execute_tool(proj, "model.sch.move-items", _move(proj, "C1"),
                          auto_apply_small=True, scope=scope)
    assert bad["applied"] is False and bad["class"] == "small"
    assert bad["out_of_scope"] is True and "C1" in bad["scope_reason"]
    queue = ev.read_ghosts(proj)
    assert len(queue) == 1 and queue[0]["out_of_scope"] is True
    assert queue[0]["scope_reason"] == bad["scope_reason"]


def test_scope_with_auto_apply_off_flags_only_the_outsider(tmp_path):
    proj = make_project(tmp_path)
    ac.execute_tool(proj, "model.sch.set-value",
                    {"file": SCH, "id": "R1", "value": "10k"}, scope={"R1"})
    ac.execute_tool(proj, "model.sch.move-items", _move(proj, "C1"), scope={"R1"})
    inside, outside = ev.read_ghosts(proj)
    assert "out_of_scope" not in inside and "scope_reason" not in inside
    assert outside["out_of_scope"] is True
    # one edit touching both is flagged as a whole
    res = ac.execute_tool(proj, "model.sch.move-items", _move(proj, "R1", "C1"),
                          scope={"R1"})
    assert res["out_of_scope"] is True


def test_scope_holds_an_outsider_back_in_apply_all_mode(tmp_path):
    proj = make_project(tmp_path)
    ok = ac.execute_tool(proj, "model.sch.set-value",
                         {"file": SCH, "id": "R1", "value": "10k"},
                         apply_mode="all", scope={"R1"})
    assert ok["applied"] is True
    bad = ac.execute_tool(proj, "model.sch.move-items", _move(proj, "C1"),
                          apply_mode="all", scope={"R1"})
    assert bad["applied"] is False and bad["out_of_scope"] is True


def test_mentions_widen_the_scope(tmp_path):
    import agent_scope
    proj = make_project(tmp_path)
    assert agent_scope.build_scope(proj, "tidy this up") == set()
    scope = agent_scope.build_scope(proj, "tidy this up", None,
                                    [{"kind": "part", "name": "C1"}])
    assert scope == {"C1"}


def test_empty_scope_takes_the_old_path(tmp_path):
    proj = make_project(tmp_path)
    for scope in (None, set()):
        res = ac.execute_tool(proj, "model.sch.move-items", _move(proj, "C1"),
                              auto_apply_small=False, scope=scope)
        assert res["applied"] is False and "out_of_scope" not in res
    assert all("out_of_scope" not in g for g in ev.read_ghosts(proj))
    res = ac.execute_tool(proj, "model.sch.move-items", _move(proj, "C1"),
                          auto_apply_small=True, scope=set())
    assert res["applied"] is True


def test_the_agent_cannot_apply_an_out_of_scope_ghost_but_the_user_can(tmp_path):
    proj = make_project(tmp_path)
    ac.execute_tool(proj, "model.sch.set-value",
                    {"file": SCH, "id": "R1", "value": "10k"}, scope={"R1"})
    ac.execute_tool(proj, "model.sch.move-items", _move(proj, "C1"), scope={"R1"})
    inside, outside = ev.read_ghosts(proj)
    listed = ac.execute_tool(proj, "agent.ghosts", {"action": "list"})["pending"]
    assert [g.get("out_of_scope") for g in listed] == [None, True]
    refused = ac.execute_tool(proj, "agent.ghosts",
                              {"action": "apply", "id": outside["id"]})
    assert refused["ok"] is False and "out of scope" in refused["results"][0]["error"]
    assert [g["id"] for g in ev.read_ghosts(proj)] == [inside["id"], outside["id"]]
    star = ac.execute_tool(proj, "agent.ghosts", {"action": "apply", "id": "*"})
    assert star["applied"] == [inside["id"]]      # in scope applies, the other stays
    assert [g["id"] for g in ev.read_ghosts(proj)] == [outside["id"]]
    report, error = ev.ghost_resolve(proj, outside["id"], "apply")   # the user's Apply
    assert error is None and report["status"] == "applied"


def test_ghosts_written_before_the_scope_fields_still_apply(tmp_path):
    proj = make_project(tmp_path)
    req = edit_request(op="add-label", text="OLD", at=[60, 60])
    entry = ev.ghost_add(proj, req, ev.model_edit_preview(proj, req),
                         destructive=False, reason="add")
    assert "out_of_scope" not in entry
    out = ac.execute_tool(proj, "agent.ghosts", {"action": "apply", "id": entry["id"]})
    assert out["ok"] and out["applied"] == [entry["id"]]


def test_run_agent_builds_the_scope_from_the_prompt(monkeypatch, tmp_path):
    proj = make_project(tmp_path)
    calls = iter([
        {"role": "assistant", "content": "", "tool_calls": [_tool_call(
            "model.sch.move-items", _move(proj, "C1"))]},
        {"role": "assistant", "content": "done"}])
    monkeypatch.setattr(ac, "chat_complete", lambda messages, tools: next(calls))
    result = ac.run_agent(proj, "change R1 to 10k", auto_apply_small=True)
    assert result["ok"]
    (ghost,) = ev.read_ghosts(proj)
    assert ghost["out_of_scope"] is True and "C1" in ghost["scope_reason"]


def test_user_message_lists_mentioned_parts_and_nets():
    ms = [{"kind": "part", "name": "R3"}, {"kind": "net", "name": "VCC"},
          {"kind": "net", "name": "/CLK"}]
    out = ac.user_message("check this", ["u1"], ms)
    assert out.startswith("check this") and "Selected item ids: u1" in out
    assert "Mentioned parts: R3" in out and "Mentioned nets: VCC, /CLK" in out
    assert ac.user_message("hi", ["u1"]) == "hi\n\nSelected item ids: u1"
    assert ac.user_message("hi", None, []) == "hi"


def test_native_agent_user_message_carries_the_mentions(monkeypatch):
    seen = {}

    def complete(messages, tools):
        seen["last"] = messages[-1]["content"]
        return {"content": "ok"}

    monkeypatch.setattr(ac, "chat_complete", complete)
    ac.run_agent(".", "check", emit=lambda line: None,
                         mentions=[{"kind": "part", "name": "R3"}])
    assert "R3" in seen["last"]


# ---- 4. cancel signal: stop between tools, never mid-tool ---------------- #

def _three_tool_reply():
    calls = [{"id": "c%d" % i, "type": "function",
              "function": {"name": "model_pcb_add-via",
                           "arguments": json.dumps({"at": [i, i]})}}
             for i in (1, 2, 3)]
    return {"content": "", "tool_calls": calls}


def _cancel_rig(monkeypatch, cancel, set_during=None, set_on_reply=False):
    """fake LLM + fake tools; returns (lines, executed, llm_calls)."""
    lines, executed, llm_calls = [], [], []

    def complete(messages, tools):
        llm_calls.append(1)
        if set_on_reply:
            cancel.set()
        return _three_tool_reply() if len(llm_calls) == 1 else {"content": "x"}

    def execute(project_dir, name, arguments, auto_apply_small=False):
        executed.append(arguments["at"][0])
        if set_during == arguments["at"][0]:
            cancel.set()
        return {"ok": True}

    monkeypatch.setattr(ac, "chat_complete", complete)
    monkeypatch.setattr(ac, "execute_tool", execute)
    return lines, executed, llm_calls


def test_cancel_during_tool_lets_it_finish_and_skips_the_rest(monkeypatch):
    import threading
    cancel = threading.Event()
    lines, executed, llm_calls = _cancel_rig(monkeypatch, cancel, set_during=1)
    out = ac.run_agent(".", "go", emit=lines.append, cancel=cancel)
    assert executed == [1]
    assert len(llm_calls) == 1
    assert [l.startswith("→") for l in lines] == [True, False, False]
    assert lines[1].startswith("  ")           # result directly follows call
    assert "stopped" in lines[-1] and "budget" not in lines[-1]
    assert sum("stopped" in l for l in lines) == 1
    assert out["ok"] is False and out.get("stopped") is True
    assert out.get("reason") != "step budget reached"


def test_cancel_already_set_when_reply_arrives_runs_no_tool(monkeypatch):
    import threading
    cancel = threading.Event()
    lines, executed, llm_calls = _cancel_rig(monkeypatch, cancel,
                                             set_on_reply=True)
    out = ac.run_agent(".", "go", emit=lines.append, cancel=cancel)
    assert executed == []
    assert len(lines) == 1 and "stopped" in lines[0]
    assert out["stopped"] is True


def test_unset_cancel_behaves_like_no_cancel(monkeypatch):
    import threading
    lines, executed, _ = _cancel_rig(monkeypatch, threading.Event())
    out = ac.run_agent(".", "go", emit=lines.append, cancel=threading.Event())
    assert executed == [1, 2, 3]
    assert out["ok"] is True and "stopped" not in out


def test_cancel_keeps_staged_ghosts(monkeypatch, tmp_path):
    import threading
    proj = make_project(tmp_path)
    cancel = threading.Event()
    replies = [{"content": "", "tool_calls": [
        _tool_call("model_sch_delete-items",
                   {"file": SCH, "ids": ["nope"]}, "a"),
        _tool_call("model_sch_delete-items",
                   {"file": SCH, "ids": ["nope2"]}, "b")]}]
    orig_exec = ac.execute_tool

    def execute(*a, **kw):
        res = orig_exec(*a, **kw)
        cancel.set()
        return res

    monkeypatch.setattr(ac, "chat_complete", lambda m, t: replies.pop(0))
    monkeypatch.setattr(ac, "execute_tool", execute)
    out = ac.run_agent(proj, "go", emit=lambda l: None, cancel=cancel)
    assert out["stopped"] is True
    ghosts = ev.read_ghosts(proj)
    assert len(ghosts) == 1 and ghosts[0]["status"] == "pending"


# ---- local providers: probe, step cap, short prompt ---------------------- #

LOCAL_BASE = "http://localhost:11434/v1"
TEXT = {"role": "assistant", "content": "sure"}
CALL = {"role": "assistant", "content": "",
        "tool_calls": [_tool_call("model_list-items", {"kind": "sch"})]}


def _provider(monkeypatch, base, model="qwen2.5-coder", key="", context=None):
    import settings_store
    cfg = {"base_url": base, "model": model,
           "web": {"enabled": True, "search_provider": "brave", "search_key": "k"}}
    if context is not None:
        cfg["context_length"] = context
    monkeypatch.setattr(settings_store, "agent", lambda: dict(cfg))
    monkeypatch.setattr(settings_store, "resolved",
                        lambda: (base, key, model, "settings"))
    ac._TOOL_SUPPORT.clear()


def _script(monkeypatch, replies):
    """Stub chat_complete with scripted replies (the last one repeats)."""
    seen = []

    def complete(messages, tools):
        seen.append({"messages": messages, "tools": tools})
        reply = replies.pop(0) if len(replies) > 1 else replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply
    monkeypatch.setattr(ac, "chat_complete", complete)
    return seen


def test_local_first_turn_probes_once_with_a_single_tool(tmp_path, monkeypatch):
    _provider(monkeypatch, LOCAL_BASE)
    seen = _script(monkeypatch, [CALL, TEXT])
    ac.run_agent(str(tmp_path), "hi", emit=lambda line: None)
    assert len(seen) == 2 and len(seen[0]["tools"]) == 1
    assert len(seen[1]["tools"]) > 1
    seen.clear()
    ac.run_agent(str(tmp_path), "again", emit=lambda line: None)
    assert seen and all(len(s["tools"]) > 1 for s in seen)


def test_probe_repeats_for_a_new_model_or_base_url(tmp_path, monkeypatch):
    _provider(monkeypatch, LOCAL_BASE)
    seen = _script(monkeypatch, [CALL, TEXT])
    ac.run_agent(str(tmp_path), "hi", emit=lambda line: None)
    for base, model in ((LOCAL_BASE, "other"),
                        ("http://localhost:1234/v1", "other")):
        _provider(monkeypatch, base, model)
        ac._TOOL_SUPPORT[(LOCAL_BASE, "qwen2.5-coder")] = True
        seen.clear()
        ac.run_agent(str(tmp_path), "hi", emit=lambda line: None)
        assert len(seen[0]["tools"]) == 1


def test_plain_text_probe_warns_before_the_turn_output(tmp_path, monkeypatch):
    _provider(monkeypatch, LOCAL_BASE)
    _script(monkeypatch, [TEXT])
    lines = []
    out = ac.run_agent(str(tmp_path), "hi", emit=lines.append)
    assert out["ok"] and out["text"] == "sure"
    assert "tool calling" in lines[0] and "not support" in lines[0]
    assert lines[1] == "sure"


def test_probe_with_tool_call_is_silent_and_the_turn_runs_the_tool(
        tmp_path, monkeypatch):
    _provider(monkeypatch, LOCAL_BASE)
    seen = _script(monkeypatch, [CALL, CALL, TEXT])
    lines = []
    out = ac.run_agent(str(tmp_path), "list", emit=lines.append)
    assert out["ok"]
    assert not any("tool calling" in line for line in lines)
    assert lines[0].startswith("→ model.list-items")
    assert any(m["role"] == "tool" for m in seen[-1]["messages"])


def test_transport_failure_in_probe_is_not_cached_nor_warned(
        tmp_path, monkeypatch):
    _provider(monkeypatch, LOCAL_BASE)
    _script(monkeypatch, [ac.AgentError("LLM call failed: refused")])
    lines = []
    with pytest.raises(ac.AgentError):
        ac.run_agent(str(tmp_path), "hi", emit=lines.append)
    assert not lines and not ac._TOOL_SUPPORT


def test_hosted_provider_sends_no_probe_and_keeps_the_step_cap(
        tmp_path, monkeypatch):
    _provider(monkeypatch, "https://api.deepseek.com/v1", key="k")
    seen = _script(monkeypatch, [CALL])
    out = ac.run_agent(str(tmp_path), "hi", emit=lambda line: None)
    assert len(seen) == ac.AGENT_MAX_STEPS == out["steps"]
    assert all(len(s["tools"]) > 1 for s in seen)
    assert seen[0]["messages"][0]["content"] == ac.system_prompt(str(tmp_path), "review")


def test_local_turn_stops_at_the_local_cap_and_explicit_steps_win(
        tmp_path, monkeypatch):
    assert ac.LOCAL_MAX_STEPS == 5 < ac.AGENT_MAX_STEPS
    _provider(monkeypatch, LOCAL_BASE)
    seen = _script(monkeypatch, [CALL])
    out = ac.run_agent(str(tmp_path), "hi", emit=lambda line: None)
    assert out["steps"] == 5 and len(seen) == 1 + 5
    seen.clear()
    out = ac.run_agent(str(tmp_path), "hi", emit=lambda line: None, steps=2)
    assert out["steps"] == 2 and len(seen) == 2


def test_small_local_context_gets_the_short_prompt(tmp_path, monkeypatch):
    proj = str(tmp_path)
    open(os.path.join(proj, "demo.kicad_sch"), "w").close()
    full = ac.system_prompt(proj, "review")       # a turn without auto-apply reviews
    short = ac.short_system_prompt(proj)
    assert len(short) < len(full)
    assert os.path.basename(proj) in short and "demo.kicad_sch" in short
    assert "only the listed tools exist" in short
    for context, want in ((8192, short), (4096, short), (8193, full),
                          (None, full)):
        _provider(monkeypatch, LOCAL_BASE, context=context)
        seen = _script(monkeypatch, [CALL, TEXT])
        ac.run_agent(proj, "hi", emit=lambda line: None)
        assert seen[1]["messages"][0]["content"] == want, context


def test_a_read_only_turn_refuses_edits_even_in_apply_all_mode(tmp_path):
    """Ask mode and apply-all met in one merge: read-only has to win."""
    import shutil
    src = os.path.join(os.path.dirname(__file__), "..", "samples", "rc_led")
    proj = str(tmp_path / "p")
    shutil.copytree(src, proj)
    board = os.path.join(proj, "rc_led.kicad_pcb")
    before = open(board, encoding="utf-8").read()
    out = ac.execute_tool(proj, "model.pcb.add-via", {"at": [110, 110]},
                          apply_mode="all", read_only=True)
    assert out["ok"] is False and "read-only" in out["error"]
    assert open(board, encoding="utf-8").read() == before
    assert ac.read_ghosts(proj) == [] if hasattr(ac, "read_ghosts") else True
    # the same call without read-only applies at once in all mode
    out = ac.execute_tool(proj, "model.pcb.add-via", {"at": [110, 110]}, apply_mode="all")
    assert out["ok"] and out["applied"] is True
    assert open(board, encoding="utf-8").read() != before
# ---- run-spice: schematic runs and the rail summary ----------------------- #

def _stub_sim(monkeypatch, out):
    import view_sim
    calls = []

    def fake(kind):
        def run(root, body):
            calls.append((kind, body))
            return dict(out)
        return run
    monkeypatch.setattr(view_sim, "run", fake("deck"))
    monkeypatch.setattr(view_sim, "run_schematic", fake("sch"))
    return calls


def test_run_spice_returns_the_backend_summary_verbatim(monkeypatch):
    import agent_core
    text = "rail +5V: mean 5 V\nsource vsupply_1 delivers 0.01 A (mean) [automatic]"
    _stub_sim(monkeypatch, {"ok": True, "summary": text, "errors": [],
                            "unreadable_power_nets": ["VBAT"]})
    for args in ({"text": "x\n.end\n"}, {"file": "a.kicad_sch"}):
        out = agent_core.execute_tool(".", "design.run-spice", args)
        assert out["summary"] == text
        assert out["unreadable_power_nets"] == ["VBAT"]


def test_run_spice_sends_a_kicad_sch_to_the_schematic_runner(monkeypatch):
    import agent_core
    calls = _stub_sim(monkeypatch, {"ok": True, "summary": "s"})
    agent_core.execute_tool(".", "design.run-spice", {"file": "a.kicad_sch", "analysis": "op"})
    agent_core.execute_tool(".", "design.run-spice", {"file": "a.cir"})
    assert [c[0] for c in calls] == ["sch", "deck"]
    assert calls[0][1] == {"file": "a.kicad_sch", "analysis": {"type": "op"}}


def test_run_spice_summary_is_not_cut_by_the_result_cap():
    import agent_core
    summary = "\n".join("rail N%d: mean 5 V, min 5 V, max 5 V" % i for i in range(40))
    assert len(summary) > 1000
    res = {"ok": True, "summary": summary, "log_tail": "x" * 5000}
    back = json.loads(agent_core.result_text(res, cap=4000))
    assert back["summary"] == summary


def test_run_spice_description_mentions_schematics_and_supplies():
    import agent_core
    tool = next(t for t in agent_core.tool_schemas()
                if t["function"]["name"] == "design.run-spice")
    desc = tool["function"]["description"]
    assert ".kicad_sch" in desc and "automatic" in desc and "summary" in desc


def test_run_spice_blinker555_reports_the_5v_rail_current():
    import agent_core
    import pytest
    if not (shutil.which("ngspice") and shutil.which("kicad-cli")):
        pytest.skip("ngspice / kicad-cli missing")
    root = os.path.join(os.path.dirname(__file__), "..", "samples", "spice", "blinker555")
    out = agent_core.execute_tool(root, "design.run-spice",
                                  {"file": "blinker555.kicad_sch", "analysis": "tran",
                                   "step": "100u", "stop": "50m"})
    assert out["ok"], out
    lines = out["summary"].splitlines()
    assert any(l.startswith("rail +5V:") for l in lines)
    assert any("vsupply_1 delivers" in l and " A" in l and " 0 A" not in l for l in lines)


# ---- per-thread model and effort of the native loop -------------------------

@pytest.fixture
def native(monkeypatch, tmp_path):
    import settings_store
    for key in ("OPENROUTER_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(ev, "dispatch_now", lambda *a, **k: None)
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", str(tmp_path / "native-settings" / "settings.json"))
    proj = make_project(tmp_path)
    seen = []

    class Resp:
        def read(self):
            return json.dumps({"choices": [{"message": {"content": "done"}}]}).encode()

        def close(self):
            pass
    monkeypatch.setattr(ac, "_urlopen",
                        lambda req, timeout=None: seen.append(json.loads(req.data)) or Resp())

    def configure(base="https://api.openai.com/v1", **more):
        settings_store.write(dict({"harness": "native", "key": "k", "base_url": base,
                                   "model": "gpt-global"}, **more))
    configure()
    yield type("N", (), {"dir": proj, "seen": seen, "configure": staticmethod(configure)})


def _native_turn(native, channel="main"):
    import threading
    t = threading.Thread(target=ev._agent_worker,
                         args=(native.dir, "hi", "m-" + channel, channel, [], False))
    t.start()
    return t


def test_the_native_request_uses_the_thread_model_and_effort(native):
    import chat_threads
    chat_threads.write(native.dir, "main", model="gpt-thread", effort="high")
    _native_turn(native).join(timeout=20)
    assert native.seen[0]["model"] == "gpt-thread"
    assert native.seen[0]["reasoning_effort"] == "high"


def test_the_native_request_falls_back_to_the_global_model_and_effort(native):
    native.configure(effort="low")
    _native_turn(native).join(timeout=20)
    assert native.seen[0]["model"] == "gpt-global"
    assert native.seen[0]["reasoning_effort"] == "low"


def test_no_effort_means_no_reasoning_effort_key(native):
    _native_turn(native).join(timeout=20)
    assert "reasoning_effort" not in native.seen[0]


def test_reasoning_effort_is_only_sent_to_known_providers(native):
    import chat_threads
    native.configure(base="https://api.deepseek.com/v1")
    chat_threads.write(native.dir, "main", effort="high")
    _native_turn(native).join(timeout=20)
    assert "reasoning_effort" not in native.seen[0]


def test_a_local_turn_probes_and_runs_with_the_thread_model(native):
    import chat_threads
    native.configure(base=LOCAL_BASE)
    chat_threads.write(native.dir, "main", model="llama-thread")
    ac._TOOL_SUPPORT.clear()
    _native_turn(native).join(timeout=20)
    assert len(native.seen) >= 2 and len(native.seen[0]["tools"]) == 1   # the probe comes first
    assert [b["model"] for b in native.seen] == ["llama-thread"] * len(native.seen)
    assert list(ac._TOOL_SUPPORT) == [(LOCAL_BASE, "llama-thread")]


def test_native_agent_rows_record_the_model_sent(native):
    import chat_threads
    chat_threads.write(native.dir, "main", model="gpt-thread")
    ev.chat_append(native.dir, "hi", "u1", role="user")
    _native_turn(native).join(timeout=20)
    rows = ev.read_chat_tail(native.dir)[0]
    assert any(r["role"] == "agent" for r in rows)
    assert all(r["model"] == "gpt-thread" for r in rows if r["role"] == "agent")
    assert all("model" not in r for r in rows if r["role"] == "user")


def test_rows_without_a_model_still_make_history(native):
    ev.chat_append(native.dir, "old question", "u1", role="user")
    ev.chat_append(native.dir, "old answer", "a1", role="agent")
    assert [m["content"] for m in ac.chat_history(native.dir, "main", "x")] == [
        "old question", "old answer"]


def test_two_native_threads_send_their_own_models(native, monkeypatch):
    import chat_threads
    import threading
    import settings_store
    other = "abcd1234"
    chat_threads.write(native.dir, "main", model="gpt-a")
    chat_threads.write(native.dir, other, model="gpt-b")
    barrier = threading.Barrier(2, timeout=10)
    orig = ac._urlopen

    def gated(req, timeout=None):
        barrier.wait()                         # both turns are in flight
        settings_store.write({"model": "gpt-changed"})
        chat_threads.write(native.dir, other, model="gpt-changed-too")
        return orig(req, timeout)
    monkeypatch.setattr(ac, "_urlopen", gated)
    first, second = _native_turn(native, "main"), _native_turn(native, other)
    first.join(timeout=20)
    second.join(timeout=20)
    assert sorted(b["model"] for b in native.seen) == ["gpt-a", "gpt-b"]


def test_a_turns_cost_is_summed_without_float_noise():
    used = {"input_tokens": 0, "output_tokens": 0, "cost": 0, "seen": 0, "costed": 0}
    for cost in (0.1, 0.2):
        ac._add_usage(used, {"prompt_tokens": 1, "completion_tokens": 1, "cost": cost})
    assert ac._turn_usage(used) == {"input_tokens": 2, "output_tokens": 2,
                                            "cost": 0.3, "currency": "USD"}


# ---- structured `tool` objects on the call / result rows ------------------ #

def _tool_rows(tmp_path, monkeypatch, calls, results):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(ac, "_urlopen", _install_fake_llm(
        [_reply(calls=calls), _reply("done")], []))
    answers = list(results)

    def fake(*a, **k):
        out = answers.pop(0)
        if isinstance(out, Exception):
            raise out
        return out
    monkeypatch.setattr(ac, "execute_tool", fake)
    ac.run_agent(str(tmp_path), "go", channel="main", msg_id="m1")
    rows, _ = ev.read_chat_tail(str(tmp_path), channel="main")
    return [r for r in rows if r["role"] == "agent"]


def test_chat_append_writes_the_tool_field_only_when_given(tmp_path):
    plain = ev.chat_append(str(tmp_path), "hi", "a")
    assert "tool" not in plain
    row = ev.chat_append(str(tmp_path), "hi", "b", tool={"phase": "call"})
    assert row["tool"] == {"phase": "call"}
    rows, _ = ev.read_chat_tail(str(tmp_path), channel="main")
    assert "tool" not in rows[0] and rows[1]["tool"] == {"phase": "call"}


def test_native_call_and_result_rows_carry_a_tool_object(tmp_path, monkeypatch):
    args = {"file": SCH, "text": "N" * 200, "at": [1, 1]}
    rows = _tool_rows(tmp_path, monkeypatch,
                      [_tool_call("model.sch.add-label", args, "call_9")],
                      [{"ok": True, "n": 1, "_path": "x"}])
    call, res = rows[0], rows[1]
    assert call["text"].startswith("→ model.sch.add-label {")
    assert len(call["text"]) == len("→ model.sch.add-label ") + 120
    t = call["tool"]
    assert (t["phase"], t["id"], t["name"], t["status"]) == \
        ("call", "call_9", "model.sch.add-label", "running")
    assert t["arguments"] == args and isinstance(t["started"], float)
    assert res["text"] == '  {"ok": true, "n": 1}'
    r = res["tool"]
    assert (r["phase"], r["id"], r["name"], r["status"]) == \
        ("result", "call_9", "model.sch.add-label", "ok")
    assert r["result"] == {"ok": True, "n": 1}
    assert isinstance(r["duration_ms"], int)


@pytest.mark.parametrize("result,status", [
    ({"ok": False}, "error"), ({"ok": True, "error": "boom"}, "error"),
    ({"ok": True, "error": ""}, "ok"), ({"ok": True}, "ok"),
    (RuntimeError("kaput"), "error")])
def test_native_result_status(tmp_path, monkeypatch, result, status):
    rows = _tool_rows(tmp_path, monkeypatch,
                      [_tool_call("model.list-items", {}, "c")], [result])
    r = rows[1]["tool"]
    assert r["status"] == status
    if isinstance(result, Exception):
        assert r["result"] == "kaput"


def test_native_generated_ids_are_unique_per_call(tmp_path, monkeypatch):
    calls = [_tool_call("model.list-items", {}, ""), _tool_call("model.list-items", {}, "")]
    rows = _tool_rows(tmp_path, monkeypatch, calls, [{"ok": True}, {"ok": True}])
    ids = [r["tool"]["id"] for r in rows if "tool" in r and r["tool"]["phase"] == "call"]
    assert len(ids) == 2 and ids[0] and ids[0] != ids[1]
    res = [r["tool"]["id"] for r in rows if "tool" in r and r["tool"]["phase"] == "result"]
    assert res == ids


def test_chat_history_skips_structured_tool_rows(tmp_path):
    proj = str(tmp_path)
    ev.chat_append(proj, "hello", "u1", role="user")
    before = ac.chat_history(proj, "main")
    ev.chat_append(proj, "calling", "a1", tool={"phase": "call", "id": "x"})
    ev.chat_append(proj, "plain words", "a1", tool={"phase": "result", "id": "x"})
    assert ac.chat_history(proj, "main") == before


def test_partgen_activity_after_the_run_carries_the_draft_ref():
    args = {"part": "NE555", "source": "x.pdf", "pages": [3]}
    done = ac.activity_of("parts.generate", args,
                          {"ok": True, "draft_ref": "0123456789ab", "errors": []})
    assert done["partgen"]["draft_ref"] == "0123456789ab"
    assert done["label"] == "building a part from its datasheet"
    assert "draft_ref" not in ac.activity_of("parts.generate", args)["partgen"]
    assert "draft_ref" not in ac.activity_of("parts.generate", args, "boom")["partgen"]


# ---- plan turns may fill blocks and parts of the plan ---------------------- #

def _plan_json(proj):
    import agent_plan
    return agent_plan.load_plan(proj)


def test_plan_turn_plan_update_stores_blocks_and_parts(tmp_path):
    proj = make_project(tmp_path)
    patch = {"blocks": [{"name": "power", "role": "3V3 from USB"}],
             "parts": [{"ref": "U1", "role": "ldo"}]}
    res = ac.execute_tool(proj, "plan.update", {"patch": patch}, read_only="plan")
    assert res["ok"] is True, res
    plan = _plan_json(proj)
    assert plan["blocks"] == patch["blocks"] and plan["parts"][0]["role"] == "ldo"


@pytest.mark.parametrize("args", [
    {"patch": {"next": ["x"]}},
    {"patch": {"steps": [{"text": "a", "status": "waiting"}]}},
    {"patch": {"blocks": [{"name": "a"}], "decisions": []}},
    {"notes": "hello"},
    {"add": {"next": ["x"]}},
    {"remove": {"decisions": [0]}},
    {"patch": {"blocks": []}, "add": {"next": ["x"]}},
    {},
])
def test_plan_turn_plan_update_refuses_other_fields(tmp_path, args):
    proj = make_project(tmp_path)
    before = _plan_json(proj)
    res = ac.execute_tool(proj, "plan.update", args, read_only="plan")
    assert res["ok"] is False and res["error"]
    assert _plan_json(proj) == before
    assert not os.path.exists(os.path.join(proj, ".netloom", "notes.md"))


def test_plan_turn_plan_update_allows_add_to_blocks_and_parts(tmp_path):
    proj = make_project(tmp_path)
    res = ac.execute_tool(proj, "plan.update",
                          {"add": {"blocks": [{"name": "mcu"}]}}, read_only="plan")
    assert res["ok"] is True, res
    assert _plan_json(proj)["blocks"][-1]["name"] == "mcu"


def test_plan_turn_still_refuses_design_tools(tmp_path):
    proj = make_project(tmp_path)
    for name in ("design.batch", "design.place-symbol", "agent.ghosts", "parts.edit-part"):
        res = ac.execute_tool(proj, name, {}, read_only="plan")
        assert res["ok"] is False, name


def test_ask_turn_still_refuses_plan_update(tmp_path):
    proj = make_project(tmp_path)
    res = ac.execute_tool(proj, "plan.update", {"patch": {"blocks": [{"name": "a"}]}},
                          read_only=True)
    assert res["ok"] is False
    assert not _plan_json(proj).get("blocks")


def test_plan_turn_tool_list_is_ask_tools_plus_plan_update():
    assert "plan.update" not in _names(ac.tool_schemas(ask=True))
    assert set(_names(ac.tool_schemas(ask="plan"))) == set(_names(ac.tool_schemas(ask=True))) | {"plan.update"}
