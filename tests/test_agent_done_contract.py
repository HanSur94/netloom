"""tests/test_agent_done_contract.py - a board-touching agent turn ends with a
harness-run DRC status block, whether or not the model ran DRC itself.

Offline: the LLM (chat_complete) and the DRC run (_run_check) are stubbed.
"""
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "scripts", "netloom")))
import netloom as ev  # noqa: E402
import agent_core as ac  # noqa: E402

PCB = "rc_led.kicad_pcb"
SCH = "rc_led.kicad_sch"


def make_project(tmp_path):
    src = os.path.abspath(os.path.join(os.path.dirname(__file__), "..",
                                       "samples", "rc_led"))
    proj = str(tmp_path / "proj")
    shutil.copytree(src, proj)
    return proj


def call(name, arguments=None, call_id="c1"):
    return {"id": call_id, "type": "function",
            "function": {"name": name.replace(".", "_"),
                         "arguments": json.dumps(arguments or {})}}


def script_llm(monkeypatch, *messages):
    queue = list(messages)
    monkeypatch.setattr(ac, "chat_complete", lambda msgs, tools: queue.pop(0))


def tools_then(final, *calls):
    return [{"content": "", "tool_calls": [c]} for c in calls] + [{"content": final}]


def script(monkeypatch, final, *calls):
    script_llm(monkeypatch, *tools_then(final, *calls))


def violation(vtype, severity="error", group="violation", nets=()):
    return {"type": vtype, "severity": severity, "group": group,
            "description": vtype,
            "items": [{"description": "Pad 1 [%s] of R1 on F.Cu" % n, "pos": None}
                      for n in nets]}


def drc_result(violations=(), base="disk", exit_code=None, **extra):
    counts = {"error": 0, "warning": 0}
    for v in violations:
        counts[v["severity"]] += 1
    code = exit_code if exit_code is not None else (5 if violations else 0)
    out = {"ok": code in (0, 5), "tool": "drc", "exit": code, "base": base,
           "report": {"violations": list(violations), "counts": counts}}
    out.update(extra)
    return out


class Recorder:
    def __init__(self, result):
        self.result, self.calls = result, []

    def __call__(self, project_dir, name, arguments):
        self.calls.append((name, dict(arguments)))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class Sequence(Recorder):
    """one DRC result per check, in order"""
    def __call__(self, project_dir, name, arguments):
        self.calls.append((name, dict(arguments)))
        return self.result.pop(0)


def run(proj, monkeypatch, drc, final, *calls, results=None, steps=None,
        extra_rounds=(), **kw):
    """one turn; tool calls answered by `results` (name -> result) when given.
    `extra_rounds`: final texts of the extra rounds the done gate may ask for;
    `drc` may be a list: one result per check."""
    rec = Sequence(list(drc)) if isinstance(drc, list) else Recorder(drc)
    monkeypatch.setattr(ac, "_run_check", rec)
    if results is not None:
        monkeypatch.setattr(ac, "execute_tool", lambda p, n, a, auto_apply_small=False:
                            results[n])
    script_llm(monkeypatch, *tools_then(final, *calls),
               *[{"content": t} for t in extra_rounds])
    lines = []
    out = ac.run_agent(proj, "go", emit=lines.append, steps=steps, **kw)
    return out, lines, rec


STAGED = {"ok": True, "applied": False, "pending": "g1"}
APPLIED = {"ok": True, "applied": True, "kind": "pcb", "file": PCB}

DIRTY = drc_result([
    violation("unconnected_items", "error", "unconnected_items", ["GND", "GND"]),
    violation("unconnected_items", "error", "unconnected_items", ["VCC"]),
    violation("clearance", "error", nets=["GND"]),
    violation("clearance", "error"),
    violation("silk_overlap", "warning"),
], base="staged")


def test_staged_pcb_edit_gets_status_block_after_reply(monkeypatch, tmp_path):
    proj = make_project(tmp_path)
    out, lines, rec = run(proj, monkeypatch, DIRTY, "track staged",
                          call("model.pcb.add-track", {
                              "file": PCB, "points": [[100, 100], [105, 100]]}),
                          extra_rounds=["still open"])
    assert len(rec.calls) == 2                  # first end + after the extra round
    assert rec.calls[0][1]["severity"] == "all"
    assert rec.calls[0][1]["pending_ghosts"] is True
    assert out["text"].startswith("Not done.")
    block = out["text"].split("\n\n", 2)[2]
    assert "Unrouted nets: 2" in block                  # GND, VCC - not 3 lines
    assert "unconnected_items 2" in block and "clearance 2" in block
    assert "silk_overlap 1" in block
    assert "pending staged edits" in block
    assert lines[-1] == out["text"]
    assert len(ev.read_ghosts(proj)) == 1


def test_applied_pcb_edits_get_status_block(monkeypatch):
    cases = [("model.pcb.add-via", {"ok": True, "applied": True, "class": "small"}),
             ("design.update-pcb", APPLIED), ("design.board-outline", APPLIED),
             ("design.autoplace", APPLIED), ("design.autoroute", APPLIED),
             ("design.ground-plane", APPLIED)]
    for name, result in cases:
        out, lines, rec = run(".", monkeypatch, drc_result(), "done",
                              call(name, {}), results={name: result})
        assert len(rec.calls) == 1, name
        assert out["text"].startswith("done\n\n"), name
        assert lines[-1] == out["text"], name


def test_ghost_apply_of_pcb_ghost_counts_schematic_does_not(monkeypatch, tmp_path):
    proj = make_project(tmp_path)
    pcb_req = ev.model_edit_request({"kind": "pcb", "file": PCB, "op": "add-via",
                                     "args": {"at": [100, 100]}})
    sch_req = ev.model_edit_request({"kind": "sch", "file": SCH, "op": "add-label",
                                     "args": {"text": "X", "at": [60, 60]}})
    pcb = ev.ghost_add(proj, pcb_req, {}, destructive=False, reason="")
    sch = ev.ghost_add(proj, sch_req, {}, destructive=False, reason="")
    out, _, rec = run(proj, monkeypatch, drc_result(), "ok",
                      call("agent.ghosts", {"action": "apply", "id": sch["id"]}))
    assert rec.calls == [] and out["text"] == "ok"
    out, _, rec = run(proj, monkeypatch, drc_result(), "ok",
                      call("agent.ghosts", {"action": "apply", "id": pcb["id"]}))
    assert len(rec.calls) == 1 and out["text"].startswith("ok\n\n")


def test_check_runs_once_after_the_last_tool_call(monkeypatch):
    order = []
    rec = Recorder(drc_result())
    monkeypatch.setattr(ac, "_run_check",
                        lambda *a: order.append("drc") or rec(*a))
    monkeypatch.setattr(ac, "execute_tool", lambda p, n, a, auto_apply_small=False:
                        order.append(n) or STAGED)
    script_llm(monkeypatch,
               {"content": "", "tool_calls": [call("model.pcb.add-via", {}, "a"),
                                              call("model.pcb.add-track", {}, "b")]},
               {"content": "", "tool_calls": [call("model.pcb.add-via", {}, "c")]},
               {"content": "x"})
    ac.run_agent(".", "go", emit=lambda line: None)
    assert order == ["model.pcb.add-via", "model.pcb.add-track",
                     "model.pcb.add-via", "drc"]


def test_clean_report_says_clean(monkeypatch):
    out, _, _ = run(".", monkeypatch, drc_result(), "ok",
                    call("model.pcb.add-via"), results={"model.pcb.add-via": STAGED})
    block = out["text"].split("\n\n", 1)[1]
    assert "clean" in block and "0 unrouted nets" in block
    assert "no errors" in block and "no warnings" in block
    assert "on disk" in block


def test_check_that_cannot_run_never_claims_clean(monkeypatch):
    failures = [
        drc_result(exit_code=4, report=None, error="kicad-cli not found"),
        drc_result(exit_code=3, report=None, error="timed out"),
        drc_result(exit_code=1, report=None, error="DRC report was not produced"),
        RuntimeError("no design file for drc"),
    ]
    for failure in failures:
        if isinstance(failure, dict):
            failure["ok"] = False
            failure["report"] = None
        out, lines, rec = run(".", monkeypatch, failure, "ok",
                              call("model.pcb.add-via"),
                              results={"model.pcb.add-via": STAGED})
        block = out["text"].split("\n\n", 1)[1]
        assert "did not run" in block
        assert "clean" not in block.lower()
        assert (failure.get("error") if isinstance(failure, dict)
                else str(failure)) in block
        assert lines[-1] == out["text"]


def test_check_timeout_exception_is_reported(monkeypatch):
    import subprocess
    exc = subprocess.TimeoutExpired("kicad-cli", 300)
    out, _, _ = run(".", monkeypatch, exc, "ok", call("model.pcb.add-via"),
                    results={"model.pcb.add-via": STAGED})
    assert "did not run" in out["text"] and "clean" not in out["text"].lower()


def test_turns_without_board_edit_run_no_check(monkeypatch):
    cases = {
        "no calls": [],
        "read only": [("model.list-items", {"ok": True})],
        "schematic edit": [("model.sch.add-label", STAGED)],
        "schematic applied": [("design.place-symbol", {"ok": True, "applied": True})],
        "update-pcb preview": [("design.update-pcb",
                                {"ok": True, "applied": False, "kind": "pcb"})],
        "autoroute preview": [("design.autoroute",
                               {"ok": True, "applied": False, "kind": "pcb"})],
        "failed edit": [("model.pcb.add-track", {"ok": False, "error": "bad"})],
        "drc only": [("run.kicad_drc", drc_result())],
    }
    for label, steps in cases.items():
        out, lines, rec = run(".", monkeypatch, drc_result(), "  plain answer ",
                              *[call(n, {}, "c%d" % i) for i, (n, _) in enumerate(steps)],
                              results=dict(steps))
        assert rec.calls == [], label
        assert out["text"] == "plain answer", label
        assert lines[-1] == "plain answer", label


def test_step_budget_end_still_reports_the_board(monkeypatch):
    rec = Recorder(DIRTY)
    monkeypatch.setattr(ac, "_run_check", rec)
    monkeypatch.setattr(ac, "execute_tool", lambda p, n, a, auto_apply_small=False: STAGED)
    script_llm(monkeypatch, *[{"content": "", "tool_calls": [call("model.pcb.add-via")]}] * 2)
    lines = []
    out = ac.run_agent(".", "go", emit=lines.append, steps=2)
    assert out["ok"] is False and "Unrouted nets: 2" in out["text"]
    assert len(rec.calls) == 1
    assert lines[-1] == out["text"]
    assert any("step budget" in line for line in lines)


def test_budget_end_without_board_edit_is_unchanged(monkeypatch):
    monkeypatch.setattr(ac, "execute_tool", lambda p, n, a, auto_apply_small=False: {"ok": True})
    script_llm(monkeypatch, *[{"content": "", "tool_calls": [call("model.list-items")]}] * 2)
    out = ac.run_agent(".", "go", emit=lambda line: None, steps=2)
    assert out == {"ok": False, "reason": "step budget reached", "steps": 2}


def test_system_prompt_asks_for_an_empty_ratsnest_and_full_drc(tmp_path):
    proj = make_project(tmp_path)
    text = ac.system_prompt(proj)
    assert "ratsnest" in text and "run.kicad_drc" in text
    assert "what is left" in text


def test_board_status_uses_the_edited_board_and_staged_edits(monkeypatch):
    rec = Recorder(drc_result())
    monkeypatch.setattr(ac, "_run_check", rec)
    ac.board_status(".", PCB)
    assert rec.calls == [("run.kicad_drc", {"severity": "all", "board": PCB,
                                            "pending_ghosts": True})]


ONE_OPEN = drc_result([violation("unconnected_items", "error", "unconnected_items", ["SIG"])])
ERRORS = drc_result([violation("clearance"), violation("clearance"),
                     violation("hole_clearance")])
WARN = drc_result([violation("silk_overlap", "warning")])
VIA = call("model.pcb.add-via")
VIA_RESULTS = {"model.pcb.add-via": STAGED}


def test_board_status_names_the_open_nets(monkeypatch):
    monkeypatch.setattr(ac, "_run_check", Recorder(DIRTY))
    status = ac.board_status(".")
    assert status["open_nets"] == ["GND", "VCC"]
    assert status["unrouted_nets"] == 2
    assert "Unrouted nets: 2" in status["text"] and "GND, VCC" in status["text"]


def test_open_net_gets_one_extra_round_then_not_done(monkeypatch):
    sent = []
    replies = [{"content": "", "tool_calls": [VIA]}, {"content": "first"},
               {"content": "gave up"}]

    def chat(msgs, tools):
        sent.append([dict(m) for m in msgs])
        return replies[len(sent) - 1]
    monkeypatch.setattr(ac, "chat_complete", chat)
    rec = Recorder(ONE_OPEN)
    monkeypatch.setattr(ac, "_run_check", rec)
    monkeypatch.setattr(ac, "execute_tool", lambda p, n, a, auto_apply_small=False: STAGED)
    out = ac.run_agent(".", "go", emit=lambda line: None)
    assert len(rec.calls) == 2 and len(sent) == 3
    last_user = sent[2][-1]
    assert last_user["role"] == "user" and "Unrouted nets: 1 (SIG)" in last_user["content"]
    assert out["text"].startswith("Not done.") and "SIG" in out["text"].split("\n")[0]
    assert "gave up" in out["text"]


def test_extra_round_that_fixes_the_board_ends_normally(monkeypatch):
    out, _, rec = run(".", monkeypatch, [ONE_OPEN, WARN], "first", VIA,
                      results=VIA_RESULTS, extra_rounds=["fixed"])
    assert len(rec.calls) == 2
    assert out["ok"] is True and "Not done" not in out["text"]
    assert out["text"].startswith("fixed\n\n") and "silk_overlap 1" in out["text"]


def test_drc_errors_list_their_kinds_when_still_failing(monkeypatch):
    out, _, rec = run(".", monkeypatch, ERRORS, "first", VIA,
                      results=VIA_RESULTS, extra_rounds=["no"])
    assert len(rec.calls) == 2
    assert out["text"].startswith("Not done.")
    assert "clearance 2" in out["text"] and "hole_clearance 1" in out["text"]


def test_warnings_only_get_no_extra_round(monkeypatch):
    out, _, rec = run(".", monkeypatch, WARN, "ok", VIA, results=VIA_RESULTS)
    assert len(rec.calls) == 1 and "Not done" not in out["text"]


def test_check_that_did_not_run_gets_no_extra_round(monkeypatch):
    out, _, rec = run(".", monkeypatch, RuntimeError("no kicad"), "ok", VIA,
                      results=VIA_RESULTS)
    assert len(rec.calls) == 1
    assert "Not done" not in out["text"] and "did not run" in out["text"]


def test_no_extra_round_beyond_the_step_budget(monkeypatch):
    out, _, rec = run(".", monkeypatch, ONE_OPEN, "first", VIA,
                      results=VIA_RESULTS, steps=2)
    assert len(rec.calls) == 1 and out["text"].startswith("Not done.")
