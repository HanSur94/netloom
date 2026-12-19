"""Whole-board run: stages, tool sets, exit tests, gates, retry, resume."""

import json
import os
import shutil
import sys
import threading
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, ROOT)

import agent_core as ac  # noqa: E402
import agent_plan  # noqa: E402
import board_run as br  # noqa: E402
import netloom  # noqa: E402
import view_chat  # noqa: E402

PROMPT = "USB-C powered 555 blinker"


def wait_for(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError("timed out")


def rows(proj, channel="main"):
    return [str(r.get("text") or "") for r in netloom.read_chat_tail(proj, channel=channel)[0]]


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH",
                       str(tmp_path / "settings" / "s.json"))
    monkeypatch.setattr(ac, "llm_config", lambda: ("http://x", "k", "m"))
    monkeypatch.setattr(netloom, "dispatch_now", lambda *a, **k: None)
    br._LIVE.clear()


@pytest.fixture
def run(monkeypatch, tmp_path):
    """A project, scripted stage turns and exit tests that pass unless told otherwise."""
    proj = str(tmp_path)
    box = type("Box", (), {"dir": proj, "turns": [], "results": [], "exits": {},
                           "hold": None})

    def worker(project_dir, text, msg_id, channel, items, apply_mode, ask=False,
               mentions=None, stage=None):
        box.turns.append({"text": text, "channel": channel, "mode": apply_mode,
                          "stage": stage, "ask": ask})
        if box.hold is not None:
            box.hold.wait(5)
        return box.results.pop(0) if box.results else {"ok": True, "text": "done"}
    monkeypatch.setattr(netloom, "_agent_worker", worker)
    for sid in br.STAGE_IDS:
        monkeypatch.setitem(br.EXIT, sid,
                            lambda p, _sid=sid: box.exits.get(_sid, (True, "%s fine" % _sid)))
    return box


def idle(run):
    wait_for(lambda: (br.load(run.dir) or {}).get("status") != "running"
             and os.path.realpath(run.dir) not in br._LIVE)
    return br.state(run.dir)


def gate(proj):
    return view_chat.state(proj)["gate"]


def approve(run, choice="approve", comment=""):
    assert view_chat.answer(run.dir, {"id": gate(run.dir)["id"], "choice": choice,
                                      "comment": comment}) == {"ok": True}
    return idle(run)


# ---- definition ------------------------------------------------------------- #

def test_stages_are_in_order_with_known_narrow_tool_sets():
    assert br.STAGE_IDS == ("plan", "parts", "schematic", "erc", "board", "drc", "outputs")
    known = {t["function"]["name"] for t in ac.tool_schemas()}
    for spec in br.STAGES:
        assert set(spec["tools"]) <= known and len(set(spec["tools"])) < len(known)
        assert spec["id"] in br.EXIT and spec["goal"] and spec["exit"]
    by = {s["id"]: set(s["tools"]) for s in br.STAGES}
    assert not any(t.startswith(("model.sch.", "model.pcb.")) for t in by["plan"] | by["parts"])
    assert "design.autoroute" not in by["schematic"] and "run.export-fab" not in by["drc"]
    assert not any(t.startswith("model.") and t != "model.list-items" for t in by["outputs"])
    assert "agent.ask" in by["plan"] and "agent.ask" not in by["outputs"]


def test_view_schematic_is_offered_in_plan_schematic_erc_and_with_run_render():
    by = {s["id"]: set(s["tools"]) for s in br.STAGES}
    for stage in ("plan", "schematic", "erc"):
        assert "view.schematic" in by[stage]
    for stage, tools in by.items():
        if "run.render" in tools:
            assert "view.schematic" in tools, stage


def test_view_pcb_is_offered_in_the_board_and_drc_stages():
    by = {s["id"]: set(s["tools"]) for s in br.STAGES}
    for stage in ("board", "drc"):
        assert "view.pcb" in by[stage]


def test_view_3d_is_offered_in_the_board_and_drc_stages():
    by = {s["id"]: set(s["tools"]) for s in br.STAGES}
    for stage in ("board", "drc"):
        assert "view.3d" in by[stage]


def test_a_turn_only_gets_the_tools_of_its_stage(monkeypatch, tmp_path):
    only = ("plan.read", "plan.update")
    assert [t["function"]["name"] for t in ac.tool_schemas(only=frozenset(only))] == list(only)
    out = ac.execute_tool(str(tmp_path), "design.new-files", {}, allowed=frozenset(only))
    assert out["ok"] is False and "not available in this stage" in out["error"]
    assert os.listdir(tmp_path) == []
    seen = []

    def complete(messages, tools):
        seen.append([t["function"]["name"] for t in tools])
        if len(seen) == 1:
            return {"content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {
                "name": "design_new-files", "arguments": "{}"}}]}
        return {"content": "ok"}
    monkeypatch.setattr(ac, "chat_complete", complete)
    lines = []
    ac.run_agent(str(tmp_path), "plan it", emit=lines.append, tools=only)
    assert seen[0] == ["plan_read", "plan_update"]
    assert any("not available in this stage" in line for line in lines)
    assert not [n for n in os.listdir(tmp_path) if n.endswith(".kicad_sch")]


def test_the_mcp_server_serves_only_the_stage_tools(tmp_path):
    pytest.importorskip("fastmcp")
    import asyncio
    import mcp_server
    from fastmcp import Client

    async def listed():
        server = mcp_server.build(str(tmp_path), no_apply=True,
                                  tools=["plan.read", "run.kicad_erc"])
        async with Client(server) as client:
            return {t.name for t in await client.list_tools()}
    assert asyncio.run(listed()) == {"plan.read", "run.kicad_erc", ac.FINAL_TOOL}
    args = mcp_server._parser().parse_args(["--tools", "plan.read,plan.update"])
    assert args.tools == "plan.read,plan.update"
    import agent_claude
    cfg = json.loads(agent_claude.mcp_config(str(tmp_path), apply_mode="all",
                                             tools=["plan.update", "plan.read"]))
    assert cfg["mcpServers"]["netloom"]["args"][-2:] == ["--tools", "plan.read,plan.update"]


# ---- the run ---------------------------------------------------------------- #

def test_one_prompt_walks_all_stages_with_a_gate_after_each(run):
    out = view_chat.send(run.dir, {"text": PROMPT, "mode": "run"})
    assert out["ok"] and out["mode"] == "run"
    seen = []
    for i, spec in enumerate(br.STAGES):
        st = idle(run)
        assert st["status"] == "waiting" and st["stage"] == i
        assert st["stages"][i]["status"] == "passed"
        g = gate(run.dir)
        assert g["stage"] == "Board run: %s" % spec["title"] and not g["answered"]
        assert g["choices"] == ["approve", "revise", "abort"]
        assert "%s fine" % spec["id"] in g["question"]
        seen.append(g["id"])
        turn = run.turns[i]
        assert turn["stage"] == {"tools": list(spec["tools"]), "steps": br.STAGE_STEPS}
        assert turn["mode"] == "all" and turn["channel"] == "main" and not turn["ask"]
        assert PROMPT in turn["text"] and spec["goal"] in turn["text"]
        assert "stage %d of 7" % (i + 1) in turn["text"]
        st = approve(run)
    assert len(set(seen)) == 7 and len(run.turns) == 7
    assert st["status"] == "done" and [s["status"] for s in st["stages"]] == ["approved"] * 7
    assert "Plan: plan fine" in run.turns[3]["text"]            # earlier results are handed on
    text = "\n".join(rows(run.dir))
    assert "Board run started" in text and "Board run finished" in text
    assert rows(run.dir)[0] == PROMPT
    assert view_chat.state(run.dir)["run"]["status"] == "done"


def test_a_failing_exit_test_is_retried_once_then_the_user_decides(run):
    run.exits["plan"] = (False, "the plan has 0 block(s)")
    br.start(run.dir, PROMPT)
    st = idle(run)
    assert len(run.turns) == 2 and "did not pass: the plan has 0 block(s)" in run.turns[1]["text"]
    assert st["status"] == "waiting" and st["stages"][0] == {
        "id": "plan", "title": "Plan", "status": "failed", "attempts": 2,
        "detail": "the plan has 0 block(s)"}
    g = gate(run.dir)
    assert g["choices"] == ["retry", "abort"] and "did not pass" in g["question"]
    with pytest.raises(view_chat.ChatError) as err:               # approve is not on offer
        view_chat.answer(run.dir, {"id": g["id"], "choice": "approve"})
    assert err.value.code == 400
    run.exits.pop("plan")
    st = approve(run, "retry", "use a 555")
    assert "The user asks for this change: use a 555" in run.turns[2]["text"]
    assert st["stages"][0]["status"] == "passed" and st["stage"] == 0


def test_revise_runs_the_same_stage_again_and_abort_ends_the_run(run):
    br.start(run.dir, PROMPT)
    idle(run)
    st = approve(run, "revise", "add a power LED")
    assert st["stage"] == 0 and len(run.turns) == 2
    assert "add a power LED" in run.turns[1]["text"]
    st = approve(run, "abort")
    assert st["status"] == "aborted" and len(run.turns) == 2
    assert any("aborted at stage 1 of 7" in t for t in rows(run.dir))
    st = br.start(run.dir, "another board")                        # a new run may start now
    assert st["prompt"] == "another board"


def test_only_one_open_run_and_bad_requests(run, tmp_path):
    br.start(run.dir, PROMPT)
    idle(run)
    with pytest.raises(view_chat.ChatError) as err:
        view_chat.send(run.dir, {"text": "again", "mode": "run"})
    assert err.value.code == 409
    with pytest.raises(br.RunError):
        br.start(str(tmp_path), "  ")
    with pytest.raises(view_chat.ChatError) as err:
        view_chat.run_action(run.dir, {"action": "resume"})
    assert err.value.code == 409                                   # waiting, not stalled
    with pytest.raises(view_chat.ChatError):
        view_chat.run_action(run.dir, {"action": "nope"})
    assert view_chat.run_action(run.dir, {"action": "abort"})["run"]["status"] == "aborted"
    assert gate(run.dir) is None                                   # its gate went with it
    with pytest.raises(view_chat.ChatError) as err:
        view_chat.run_action(run.dir, {"action": "abort"})
    assert err.value.code == 409


def test_a_stale_answer_does_not_move_the_run(run):
    br.start(run.dir, PROMPT)
    idle(run)
    first = gate(run.dir)["id"]
    approve(run)
    with pytest.raises(view_chat.ChatError) as err:
        view_chat.answer(run.dir, {"id": first, "choice": "approve"})
    assert err.value.code == 409 and br.state(run.dir)["stage"] == 1 and len(run.turns) == 2


def test_a_question_in_a_stage_pauses_it_and_the_answer_continues_the_stage(run):
    def worker_asks(project_dir, text, msg_id, channel, items, apply_mode, ask=False,
                    mentions=None, stage=None):
        run.turns.append({"text": text, "stage": stage})
        if len(run.turns) == 1:
            out = ac.execute_tool(project_dir, "agent.ask", {
                "question": "2 or 4 layers?", "recommended": "two",
                "options": [{"id": "two", "label": "2 layers", "why": "cheap"},
                            {"id": "four", "label": "4 layers", "why": "quiet"}]})
            ac.announce_question(project_dir, out["gate_id"], channel, "all",
                                 lambda line: netloom.chat_append(project_dir, line, "q",
                                                                  channel=channel, role="agent"))
            return {"ok": True, "status": "waiting", "gate_id": out["gate_id"]}
        return {"ok": True, "text": "done"}
    netloom._agent_worker = worker_asks                 # the fixture's monkeypatch restores it
    br.start(run.dir, PROMPT)
    st = idle(run)
    assert st["status"] == "waiting" and st["stages"][0]["status"] == "running"
    g = gate(run.dir)
    assert g["kind"] == "agent_question" and g["choices"] == ["two", "four"]
    assert view_chat.answer(run.dir, {"id": g["id"], "choice": "four"}) == {"ok": True}
    st = idle(run)
    assert len(run.turns) == 2 and run.turns[1]["stage"]["tools"] == list(br.STAGES[0]["tools"])
    assert "Their answer: 4 layers" in run.turns[1]["text"]
    assert st["stages"][0]["status"] == "passed" and st["stages"][0]["attempts"] == 1


def test_a_stopped_stage_asks_whether_to_run_it_again(run):
    run.results.append({"ok": False, "stopped": True, "reason": "stopped"})
    br.start(run.dir, PROMPT)
    st = idle(run)
    assert st["stages"][0]["detail"] == "stopped by you" and len(run.turns) == 1
    assert gate(run.dir)["choices"] == ["retry", "abort"]
    st = approve(run, "retry")
    assert st["stages"][0]["status"] == "passed"


def test_a_run_survives_a_restart(run):
    br.start(run.dir, PROMPT)
    idle(run)
    assert json.load(open(os.path.join(run.dir, ".netloom", "workflow", "run.json")))["stage"] == 0
    br._LIVE.clear()                                    # "restart": nothing in memory
    st = approve(run)                                   # the open gate still works
    assert st["stage"] == 1 and st["stages"][0]["status"] == "approved"
    # cut off in the middle of a stage: the file says running, no turn is alive
    approve(run)
    data = br.load(run.dir)
    data["status"], data["stages"][2]["status"] = "running", "running"
    br._store(run.dir, data)
    os.remove(os.path.join(run.dir, ".netloom", "workflow", "gate.json"))
    assert br.state(run.dir)["stalled"] is True
    before = len(run.turns)
    out = view_chat.run_action(run.dir, {"action": "resume"})
    assert out["run"]["status"] in ("running", "waiting")
    st = idle(run)
    assert len(run.turns) == before + 1 and "interrupted before" in run.turns[-1]["text"]
    assert st["stalled"] is False and st["stages"][2]["status"] == "passed"


def test_a_running_stage_is_not_stalled_and_cannot_be_resumed(run):
    run.hold = threading.Event()
    br.start(run.dir, PROMPT)
    wait_for(lambda: run.turns)
    st = br.state(run.dir)
    assert st["status"] == "running" and st["stalled"] is False
    with pytest.raises(br.RunError, match="still running"):
        br.resume(run.dir)
    run.hold.set()
    idle(run)


# ---- exit tests ------------------------------------------------------------- #

@pytest.fixture
def sample(tmp_path):
    proj = tmp_path / "rc_led"
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), proj)
    return str(proj)


def plan_with(proj, parts):
    agent_plan.replace(proj, {"blocks": ["LED with series resistor"], "parts": parts,
                              "decisions": [], "next": []})


def test_plan_and_parts_exit_tests(sample, monkeypatch):
    assert br.check_stage(sample, "plan")[0] is False
    plan_with(sample, [{"role": "resistor", "chosen": {"mpn": "RC0805", "lcsc": "C17513"}},
                       {"role": "LED", "chosen": "KT-0805R (C84256)"},
                       {"role": "capacitor"}])
    assert br.check_stage(sample, "plan") == (True, "1 block(s), 3 part role(s)")
    stock = {"C17513": 1200, "C84256": 0}
    monkeypatch.setattr(br, "stock_of", lambda code: stock[code])
    ok, detail = br.check_stage(sample, "parts")
    assert ok is False and "LED: C84256 is out of stock" in detail
    assert "capacitor: no part chosen" in detail and "resistor" not in detail
    stock["C84256"] = 5
    plan_with(sample, [{"role": "resistor", "chosen": {"mpn": "RC0805", "lcsc": "C17513"}},
                       {"role": "LED", "chosen": "KT-0805R (C84256)"},
                       {"role": "capacitor", "chosen": {"mpn": "CL21"}}])
    assert "capacitor: the chosen part has no LCSC number" in br.check_stage(sample, "parts")[1]
    plan_with(sample, [{"role": "resistor", "chosen": {"mpn": "RC0805", "supplier_pn": "C17513"}}])
    assert br.check_stage(sample, "parts") == (True, "1 part(s) chosen, all in stock")

    def offline(code):
        raise OSError("no route")
    monkeypatch.setattr(br, "stock_of", offline)
    ok, detail = br.check_stage(sample, "parts")
    assert ok is False and "could not be read" in detail          # unknown is not "in stock"


def test_schematic_exit_test(sample, tmp_path):
    plan_with(sample, [{"role": r} for r in "abcd"])
    assert br.check_stage(sample, "schematic") == (True, "4 part(s), each with a footprint")
    plan_with(sample, [{"role": r} for r in "abcde"])
    assert "the plan lists 5" in br.check_stage(sample, "schematic")[1]
    empty = tmp_path / "empty"
    empty.mkdir()
    plan_with(str(empty), [{"role": "x"}])
    assert br.check_stage(str(empty), "schematic") == (False, "the project has no schematic")
    plan_with(sample, [{"role": "a"}])
    path = os.path.join(sample, "rc_led.kicad_sch")
    text = open(path).read().replace('"Footprint" "Resistor_SMD:R_0805_2012Metric"',
                                     '"Footprint" ""')
    open(path, "w").write(text)
    assert br.check_stage(sample, "schematic") == (False, "no footprint on: R1")


@pytest.mark.skipif(not shutil.which("kicad-cli"), reason="kicad-cli not installed")
def test_checks_on_the_routed_sample_pass(sample, monkeypatch):
    assert br.check_stage(sample, "erc")[0] is True
    ok, detail = br.check_stage(sample, "board")
    assert ok is True and "ratsnest empty" in detail
    assert br.check_stage(sample, "drc")[0] is True
    plan_with(sample, [{"role": "resistor", "chosen": {"lcsc": "C17513"}}])
    monkeypatch.setattr(br, "stock_of", lambda code: 10)
    assert br.check_stage(sample, "outputs") == (False, "no fab package was written (run.export-fab)")
    assert ac.execute_tool(sample, "run.export-fab", {})["ok"]
    assert "no BOM" in br.check_stage(sample, "outputs")[1]
    assert ac.execute_tool(sample, "run.bom", {})["ok"]
    ok, detail = br.check_stage(sample, "outputs")
    assert ok is True and "rc_led-fab.zip" in detail and "1 part(s) in stock" in detail


def test_board_and_drc_exit_tests_read_the_status(sample, monkeypatch):
    status = {"ran": True, "unrouted_nets": 2, "errors": {"clearance": 1}, "warnings": {}}
    monkeypatch.setattr(br, "_status", lambda p: status)
    assert br.check_stage(sample, "board") == (False, "2 net(s) are not routed")
    assert br.check_stage(sample, "drc") == (False, "1 DRC error(s) (clearance), 2 unrouted net(s)")
    status.update(unrouted_nets=0, errors={}, warnings={"silk_overlap": 3})
    assert br.check_stage(sample, "drc") == (True, "0 errors, 0 unrouted nets, 3 warning(s)")
    status.update(ran=False, reason="kicad-cli missing")
    assert br.check_stage(sample, "drc") == (False, "the DRC did not run (kicad-cli missing)")
    monkeypatch.setattr(br, "_board_facts", lambda p: {"file": "b", "footprints": 4, "outline": 0})
    assert br.check_stage(sample, "board") == (False, "the board has no outline")
    monkeypatch.setattr(br, "_board_facts", lambda p: {"file": "b", "footprints": 3, "outline": 1})
    assert "3 footprint(s), the schematic 4" in br.check_stage(sample, "board")[1]


def test_an_exit_test_that_breaks_has_not_passed(monkeypatch, tmp_path):
    def boom(project_dir):
        raise RuntimeError("disk on fire")
    monkeypatch.setitem(br.EXIT, "plan", boom)
    assert br.check_stage(str(tmp_path), "plan") == (
        False, "the exit test could not run: disk on fire")


# ---- parts stage fanned out over the blocks ----------------------------------- #

BLOCKS = ["power", "timer", "output"]


def fan_plan(run, blocks=BLOCKS, extra=()):
    parts = [{"role": "%s IC" % b, "block": b} for b in blocks] + list(extra)
    agent_plan.replace(run.dir, {"blocks": list(blocks), "parts": parts,
                                 "decisions": [], "next": []})


def fan_worker(run, proposals=None, results=None, hold=None):
    """A fake worker: remembers each turn, writes the proposals of its block."""
    lock = threading.Lock()
    fan = {"turns": [], "now": 0, "peak": 0}

    def worker(project_dir, text, msg_id, channel, items, apply_mode, ask=False,
               mentions=None, stage=None):
        with lock:
            fan["turns"].append({"text": text, "channel": channel, "stage": stage})
            fan["now"] += 1
            fan["peak"] = max(fan["peak"], fan["now"])
        try:
            if channel == "main":
                return {"ok": True, "text": "done"}
            if hold is not None:
                hold.wait(5)
            block = text.split("block: ")[1].split("\n")[0].strip() if "block: " in text else ""
            if proposals and block in proposals:
                agent_plan.propose_parts(project_dir, block, proposals[block])
            return (results or {}).get(channel, {"ok": True, "text": "done"})
        finally:
            with lock:
                fan["now"] -= 1
    netloom._agent_worker = worker          # the fixture's monkeypatch restores it
    return fan


def to_parts(run):
    br.start(run.dir, PROMPT)
    idle(run)
    # plan approved: the Parts stage starts (not waited for: workers may be held)
    assert view_chat.answer(run.dir, {"id": gate(run.dir)["id"], "choice": "approve"}) == {"ok": True}


def worker_channels(fan):
    return sorted(t["channel"] for t in fan["turns"] if t["channel"] != "main")


def worker_cancels(*channels):
    return [c for k, v in netloom._AGENT_TURNS.items() for c in v if k[1] in channels]


def test_the_plan_goal_asks_for_blocks_and_common_parts():
    goal = br.STAGES[0]["goal"]
    assert "block" in goal and "common" in goal


def test_three_blocks_run_three_workers_at_once_with_their_own_tools_and_roles(run):
    fan_plan(run)
    hold = threading.Event()
    fan = fan_worker(run, hold=hold)
    to_parts(run)
    wait_for(lambda: fan["peak"] == 3)
    assert worker_channels(fan) == ["main-1", "main-2", "main-3"]
    assert br.state(run.dir)["stalled"] is False
    hold.set()
    idle(run)
    by = {t["channel"]: t for t in fan["turns"]}
    for n, block in enumerate(BLOCKS, 1):
        turn = by["main-%d" % n]
        tools = set(turn["stage"]["tools"])
        assert {"plan.propose-parts", "design.search-parts"} <= tools
        assert not tools & {"plan.update", "agent.ask"}
        assert "block: %s" % block in turn["text"] and "%s IC" % block in turn["text"]
        assert not any("%s IC" % o in turn["text"] for o in BLOCKS if o != block)
        assert "without a chosen part" in turn["text"]


def test_a_plan_with_one_block_keeps_the_single_turn(run):
    fan_plan(run, ["power"])
    fan = fan_worker(run)
    to_parts(run)
    idle(run)
    assert worker_channels(fan) == []
    tools = fan["turns"][1]["stage"]["tools"]
    assert "agent.ask" in tools and "plan.update" in tools and "plan.propose-parts" not in tools


@pytest.mark.parametrize("extra", [{"role": "USB-C connector"},
                                   {"role": "USB-C connector", "block": "common"}])
def test_a_one_block_plan_with_an_untagged_or_common_role_keeps_the_single_turn(run, extra):
    fan_plan(run, ["power"], extra=[extra])
    fan = fan_worker(run)
    to_parts(run)
    idle(run)
    assert worker_channels(fan) == []
    assert "agent.ask" in fan["turns"][1]["stage"]["tools"]


def test_worker_files_are_merged_into_the_plan_and_the_gate_appears(run):
    fan_plan(run)
    fan_worker(run, {b: [{"role": "%s IC" % b, "chosen": "MPN-%s" % b,
                          "alternatives": ["ALT-%s" % b]}] for b in BLOCKS})
    to_parts(run)
    st = idle(run)
    assert st["status"] == "waiting" and st["stage"] == 1 and st["stages"][1]["status"] == "passed"
    assert gate(run.dir)["choices"] == ["approve", "revise", "abort"]
    plan = agent_plan.load_plan(run.dir)
    assert [(p["role"], p["block"], p["chosen"], p["alternatives"]) for p in plan["parts"]] == [
        ("%s IC" % b, b, "MPN-%s" % b, ["ALT-%s" % b]) for b in BLOCKS]
    assert not [n for n in os.listdir(os.path.join(run.dir, ".netloom", "workflow"))
                if n.startswith("parts-")]


def test_an_open_question_stays_unchosen_with_its_note_for_the_exit_test(run):
    fan_plan(run)
    fan_worker(run, {"power": [{"role": "power IC", "note": "3.3 V or 5 V?"}]})
    to_parts(run)
    idle(run)
    part = agent_plan.load_plan(run.dir)["parts"][0]
    assert "chosen" not in part and part["note"] == "3.3 V or 5 V?"


def test_a_worker_that_ends_waiting_or_fails_does_not_stop_the_others(run):
    fan_plan(run)
    fan_worker(run, {"timer": [{"role": "timer IC", "chosen": "NE555"}]},
               results={"main-1": {"ok": True, "status": "waiting", "gate_id": "g1"},
                        "main-3": {"ok": False, "reason": "boom"}})
    to_parts(run)
    st = idle(run)
    assert st["status"] == "waiting" and br.load(run.dir)["question"] is None
    assert gate(run.dir)["kind"] == "board_run"
    parts = {p["role"]: p for p in agent_plan.load_plan(run.dir)["parts"]}
    assert parts["timer IC"]["chosen"] == "NE555"
    assert "chosen" not in parts["power IC"] and "chosen" not in parts["output IC"]


def test_common_roles_get_a_worker_of_their_own_and_the_last_in_order(run):
    fan_plan(run, ["power", "timer"], extra=[{"role": "decoupling cap", "block": "common"},
                                             {"role": "loose part"}])
    fan = fan_worker(run)
    to_parts(run)
    idle(run)
    assert worker_channels(fan) == ["main-1", "main-2", "main-3"]
    last = [t for t in fan["turns"] if t["channel"] == "main-3"][0]["text"]
    assert "block: common" in last and "decoupling cap" in last and "loose part" in last
    assert "power IC" not in last


def test_five_blocks_run_at_most_three_at_once_and_all_finish(run):
    blocks = ["b%d" % i for i in range(5)]
    fan_plan(run, blocks)
    hold = threading.Event()
    fan = fan_worker(run, {b: [{"role": "%s IC" % b, "chosen": "M-%s" % b}] for b in blocks},
                     hold=hold)
    to_parts(run)
    wait_for(lambda: fan["peak"] == 3)
    time.sleep(0.1)
    assert fan["peak"] == 3 and len(worker_channels(fan)) == 3
    hold.set()
    st = idle(run)
    assert fan["peak"] == 3 and len(worker_channels(fan)) == 5
    assert st["stages"][1]["status"] == "passed"
    assert all(p["chosen"] for p in agent_plan.load_plan(run.dir)["parts"])


def conflict_proposals():
    return {"power": [{"role": "power IC", "chosen": "AMS1117"}],
            "timer": [{"role": "timer IC", "chosen": "NE555"},
                      {"role": "power IC", "chosen": "LM1117"}],
            "output": [{"role": "output IC", "chosen": "ULN2003"}]}


def test_different_mpns_for_one_role_become_one_gate_question(run):
    fan_plan(run)
    fan_worker(run, conflict_proposals())
    to_parts(run)
    st = idle(run)
    g = gate(run.dir)
    assert st["status"] == "waiting" and st["stages"][1]["status"] == "running"
    assert "power IC" in g["question"] and "AMS1117" in g["question"] and "LM1117" in g["question"]
    assert g["choices"] == ["AMS1117", "LM1117", "abort"]
    st = approve(run, "LM1117")
    part = agent_plan.load_plan(run.dir)["parts"][0]
    assert part["chosen"] == "LM1117" and part["alternatives"] == ["AMS1117"]
    assert st["stages"][1]["status"] == "passed"
    assert gate(run.dir)["choices"] == ["approve", "revise", "abort"]


def test_the_same_mpn_from_two_workers_needs_no_question(run):
    fan_plan(run)
    fan_worker(run, {"power": [{"role": "power IC", "chosen": "AMS1117"}],
                     "timer": [{"role": "power IC", "chosen": " ams1117 "}]})
    to_parts(run)
    idle(run)
    assert gate(run.dir)["choices"] == ["approve", "revise", "abort"]


def test_a_conflict_can_be_aborted(run):
    fan_plan(run)
    fan_worker(run, conflict_proposals())
    to_parts(run)
    idle(run)
    assert approve(run, "abort")["status"] == "aborted"


def test_a_worker_without_a_file_leaves_its_roles_unchosen_for_the_exit_test(run):
    fan_plan(run)
    fan_worker(run, {"timer": [{"role": "timer IC", "chosen": "NE555"}]})
    run.exits["parts"] = (False, "power IC: no part chosen")
    to_parts(run)
    st = idle(run)
    roles = [p["role"] for p in agent_plan.load_plan(run.dir)["parts"]]
    assert roles == ["%s IC" % b for b in BLOCKS]
    assert st["stages"][1]["attempts"] == 2          # the whole fan-out ran again, then the user decides
    assert gate(run.dir)["choices"] == ["retry", "abort"]


def test_abort_stops_every_worker(run):
    fan_plan(run)
    hold = threading.Event()
    fan = fan_worker(run, hold=hold)
    to_parts(run)
    wait_for(lambda: fan["peak"] == 3)
    assert br.abort(run.dir)["status"] == "aborted"
    cancels = worker_cancels("main-1", "main-2", "main-3")
    assert len(cancels) == 3 and all(c.is_set() for c in cancels)
    hold.set()
    wait_for(lambda: os.path.realpath(run.dir) not in br._LIVE)
    assert br.load(run.dir)["status"] == "aborted"


def test_stop_on_the_run_channel_stops_the_workers_and_asks_to_retry(run):
    fan_plan(run)
    hold = threading.Event()
    fan = fan_worker(run, hold=hold,
                     results={"main-%d" % n: {"ok": False, "stopped": True} for n in (1, 2, 3)})
    to_parts(run)
    wait_for(lambda: fan["peak"] == 3)
    view_chat.stop(run.dir, {"channel": "main"})
    cancels = worker_cancels("main-1", "main-2", "main-3")
    assert len(cancels) == 3 and all(c.is_set() for c in cancels)
    hold.set()
    st = idle(run)
    assert st["stages"][1]["detail"] == "stopped by you"
    assert gate(run.dir)["choices"] == ["retry", "abort"]

# ---- a run from the stored plan ---------------------------------------------- #

STEPS = [{"text": "Pick an LED", "status": "waiting"}, {"text": "Route it", "status": "waiting"}]


def store_plan(proj, blocks, parts, steps=STEPS):
    agent_plan.replace(proj, {"blocks": blocks, "parts": parts, "steps": steps,
                              "decisions": [], "next": []})


def plan_request(run, text="Design an LED board"):
    view_chat._ev().chat_append(run.dir, text, "p1", channel="main", role="user",
                                extra={"plan_mode": True})


def test_a_complete_plan_skips_the_plan_stage_and_starts_at_parts(run):
    store_plan(run.dir, ["LED"], [{"role": "LED"}, {"role": "resistor"}])
    st = br.start(run.dir, PROMPT, from_plan=True)
    assert st["stage"] == 1
    assert st["stages"][0]["status"] == "approved"
    assert st["stages"][0]["detail"] == "Plan: 1 block(s), 2 part role(s)"
    st = idle(run)
    assert len(run.turns) == 1 and run.turns[0]["stage"]["tools"] == list(br.STAGES[1]["tools"])
    assert "Plan: 1 block(s), 2 part role(s)" in run.turns[0]["text"]
    assert st["status"] == "waiting" and st["stage"] == 1 and st["stages"][1]["status"] == "passed"
    assert gate(run.dir)["stage"] == "Board run: %s" % br.STAGES[1]["title"]


def test_an_empty_plan_starts_at_the_plan_stage_and_says_so(run):
    store_plan(run.dir, [], [])
    st = br.start(run.dir, PROMPT, from_plan=True)
    assert st["stage"] == 0 and st["stages"][0]["status"] != "approved"
    idle(run)
    text = run.turns[0]["text"]
    assert run.turns[0]["stage"]["tools"] == list(br.STAGES[0]["tools"])
    assert "plan was incomplete" in text and "- Pick an LED" in text and "- Route it" in text
    assert any("incomplete" in r for r in rows(run.dir))


def test_without_from_plan_a_stored_plan_changes_nothing(run):
    store_plan(run.dir, ["LED"], [{"role": "LED"}])
    assert br.start(run.dir, PROMPT)["stage"] == 0
    idle(run)
    assert "incomplete" not in run.turns[0]["text"]


def test_send_from_plan_composes_request_then_steps(run):
    store_plan(run.dir, ["LED"], [{"role": "LED"}])
    plan_request(run)
    assert view_chat.send(run.dir, {"mode": "run", "from_plan": True})["ok"]
    idle(run)
    assert br.load(run.dir)["prompt"] == "Design an LED board\n\nPlan steps:\n- Pick an LED\n- Route it"
    assert br.load(run.dir)["stage"] == 1


def test_send_from_plan_keeps_the_prompt_within_the_limit(run):
    store_plan(run.dir, ["LED"], [{"role": "LED"}])
    plan_request(run, "x" * 3900)
    view_chat.send(run.dir, {"mode": "run", "from_plan": True})
    idle(run)
    prompt = br.load(run.dir)["prompt"]
    assert len(prompt) <= br.PROMPT_MAX and prompt.startswith("x" * 3900)


def test_send_from_plan_is_refused_without_request_or_steps(run):
    store_plan(run.dir, ["LED"], [{"role": "LED"}])
    with pytest.raises(view_chat.ChatError) as err:
        view_chat.send(run.dir, {"mode": "run", "from_plan": True})
    assert err.value.code == 400                                 # no Plan-mode request
    store_plan(run.dir, ["LED"], [{"role": "LED"}], steps=[])
    plan_request(run)
    with pytest.raises(view_chat.ChatError) as err:
        view_chat.send(run.dir, {"mode": "run", "from_plan": True})
    assert err.value.code == 400                                 # no steps
    assert br.load(run.dir) is None


def test_send_from_plan_keeps_the_open_run_409(run):
    store_plan(run.dir, ["LED"], [{"role": "LED"}])
    plan_request(run)
    br.start(run.dir, PROMPT)
    idle(run)
    with pytest.raises(view_chat.ChatError) as err:
        view_chat.send(run.dir, {"mode": "run", "from_plan": True})
    assert err.value.code == 409


def test_chat_state_has_the_plan_mtime_only_with_a_plan_file(run):
    assert "plan_mtime" not in view_chat.state(run.dir)
    store_plan(run.dir, [], [])
    assert view_chat.state(run.dir)["plan_mtime"] == pytest.approx(
        os.path.getmtime(os.path.join(run.dir, ".netloom", "plan.json")))
