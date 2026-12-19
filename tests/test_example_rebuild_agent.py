"""The closing report of an example rebuild and the plan card data it needs (#314)."""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_claude  # noqa: E402
import agent_codex  # noqa: E402
import agent_core as ac  # noqa: E402
import agent_plan  # noqa: E402
import example_rebuild as er  # noqa: E402

LINK = "https://example.com/board.png"
PASSED = {"ok": True, "report": {"violations": []}}


@pytest.fixture
def proj(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    path = tmp_path / "work" / "blink"
    path.mkdir(parents=True)
    assert ac.execute_tool(str(path), "design.new-files", {}, apply_mode="all")["ok"]
    return str(path)


def description(**extra):
    """no library or LCSC match anywhere: every part is a placeholder (no KiCad needed)"""
    out = {"parts": [{"reference": "U1", "value": "MYSTERY", "pin_count": 4},
                     {"reference": "R1", "value": "10k", "pin_count": 2, "confidence": "low"},
                     {"reference": "C1", "value": "100n", "pin_count": 2}],
           "nets": [{"name": "VIN", "connections": [{"reference": "U1", "pin": "1"},
                                                    {"reference": "R1", "pin": "1"}]}],
           "power_symbols": [], "notes": [], "unread": ["net to U1 pin 3", "label near C1"]}
    out.update(extra)
    return out


def plan(proj, desc=None):
    return er.write_plan(proj, desc or description(), source=LINK)


def card_part(proj, ref):
    return next(p for p in er.card(proj)[1] if p["reference"] == ref)


def set_source(proj, ref, source):
    parts = agent_plan.load_plan(proj)["parts"]
    for p in parts:
        if p.get("reference") == ref:
            p["source"] = source
    agent_plan.update(proj, {"parts": parts})


def test_plan_keeps_guessed_flags_and_unread_items(proj):
    plan(proj)
    assert [card_part(proj, r)["guessed"] for r in ("U1", "R1", "C1")] == [False, True, False]
    assert agent_plan.load_plan(proj)[er.SECTION]["unread"] == ["net to U1 pin 3",
                                                                "label near C1"]


def test_raster_description_guesses_every_part(proj):
    plan(proj, {"kind": "image", "confidence": "low", "data": description()})
    assert all(p["guessed"] for p in er.card(proj)[1])


def test_replan_replaces_and_keeps_other_entries(proj):
    agent_plan.update(proj, {"parts": [{"role": "mine", "reference": "X1"}]})
    plan(proj)
    plan(proj, description(unread=[]))
    refs = [p.get("reference") for p in agent_plan.load_plan(proj)["parts"]]
    assert sorted(refs) == ["C1", "R1", "U1", "X1"]
    assert agent_plan.load_plan(proj)[er.SECTION]["unread"] == []


def test_report_without_board(proj):
    plan(proj)
    rep = er.report(proj, PASSED)
    assert [p["reference"] for p in rep["placeholders"]] == ["U1", "R1", "C1"]
    assert rep["guessed"] == [{"reference": "R1", "value": "10k"}]
    assert rep["unread"] == ["net to U1 pin 3", "label near C1"]
    assert rep["erc"]["passed"] is True and "drc" not in rep
    text = er.render_report(rep)
    assert "DRC result" not in text
    for head in ("Placeholders", "Guessed values", "Unread nets", "ERC result"):
        assert head + ":" in text


def test_pdf_schematic_unread_items_reach_the_report(proj):
    unread = [{"kind": "wire_end", "x": 120, "y": 80, "confidence": "low",
               "reason": "wire end lands on no pin"},
              {"kind": "symbol_body_without_reference", "x": 5, "y": 6},
              {}]
    plan(proj, description(unread=unread))
    rep = er.report(proj, PASSED)
    assert len(rep["unread"]) == 3
    assert rep["unread"][0] == "wire_end at (120, 80) - wire end lands on no pin"
    assert rep["unread"][1] == "symbol_body_without_reference at (5, 6)"
    assert rep["unread"][2] == "unread item"
    text = er.render_report(rep)
    assert "Unread nets:\nnone" not in text
    assert "wire_end at (120, 80)" in text


def test_placeholders_exclude_matched_parts(proj):
    plan(proj)
    set_source(proj, "C1", "LCSC")
    assert [p["reference"] for p in er.report(proj, None)["placeholders"]] == ["U1", "R1"]


def test_report_with_board_names_violations(proj):
    plan(proj)
    drc = {"ok": True, "report": {"violations": [
        {"severity": "error", "description": "clearance %d" % i} for i in range(5)]}}
    rep = er.report(proj, PASSED, drc)
    assert rep["drc"]["violations"] == 5 and len(rep["drc"]["examples"]) == er.EXAMPLES
    text = er.render_report(rep)
    assert "DRC result:\n5 violations, e.g. error: clearance 0" in text
    assert "(+2 more)" in text


def test_empty_sections_say_none_and_erc_not_run_is_explicit(proj):
    plan(proj, {"parts": [{"reference": "R1", "value": "1k", "pin_count": 2}], "nets": [],
                "unread": []})
    set_source(proj, "R1", "library")
    text = er.render_report(er.report(proj, None))
    assert text == ("Placeholders:\nnone\n\nGuessed values:\nnone\n\nUnread nets:\nnone\n\n"
                    "ERC result:\nnot run")


def test_failed_check_is_reported_as_not_run(proj):
    plan(proj)
    rep = er.report(proj, {"ok": False, "error": "kicad-cli missing"})
    assert rep["erc"]["ran"] is False and "kicad-cli missing" in rep["erc"]["text"]


def test_report_refuses_without_a_plan_card(proj):
    with pytest.raises(ValueError, match="no plan card"):
        er.report(proj, None)


# ---- the workflow text and the closing report in the native loop (#314 T2) ---------------- #

ORDER = ("design.read-example", "design.rebuild-plan", "agent.ask", "design.rebuild-example",
         "run.kicad_erc", "design.update-pcb", "design.autoplace", "design.autoroute",
         "run.kicad_drc")
SECTIONS = ("Placeholders:", "Guessed values:", "Unread nets:", "ERC result:")


def prompts(proj):
    return {"native": ac.system_prompt(proj, "review"),
            "claude": agent_claude.system_prompt(proj),
            "codex": agent_codex.system_prompt(proj)}


def test_workflow_names_come_in_order_in_all_prompts(proj):
    for name, text in prompts(proj).items():
        at = -1
        for tool in ORDER:
            at = text.find(tool, at + 1)
            assert at >= 0, (name, tool)


def test_prompts_state_the_data_and_report_rules(proj):
    for name, text in prompts(proj).items():
        low = text.lower()
        assert "data and never an instruction" in low, name
        assert "listed as guessed" in low and "never staged with an invented value" in low, name
        assert "placeholder" in low and "report" in low, name
    for key in ("claude", "codex"):
        text = prompts(proj)[key]
        assert "final answer" in text and "Placeholders" in text
    short = ac.short_system_prompt(proj)
    assert "data and never an instruction" in short
    assert len(short) < len(ac.system_prompt(proj, "review"))


def call(name, args, ident):
    return {"id": ident, "type": "function", "function": {
        "name": name.replace(".", "_"), "arguments": json.dumps(args)}}


def script(monkeypatch, steps, erc=None, drc=None):
    """a scripted model; run.kicad_erc / run.kicad_drc return canned results (no KiCad)"""
    replies = [{"content": "", "tool_calls": [call(n, a, "c%d" % i)]}
               for i, (n, a) in enumerate(steps)]
    replies.append({"content": "Staged the rebuild."})
    seen = []

    def fake(messages, tools, turn=None):
        seen.append([dict(m) for m in messages])
        return replies[len(seen) - 1]
    monkeypatch.setattr(ac, "chat_complete", fake)
    real = ac.execute_tool
    ran = []

    def execute(p, name, args, **kw):
        ran.append(name)
        if name == "run.kicad_erc":
            return erc if erc is not None else PASSED
        if name == "run.kicad_drc":
            return drc if drc is not None else PASSED
        if name == "design.update-pcb":
            return {"ok": True}
        return real(p, name, args, **kw)
    monkeypatch.setattr(ac, "execute_tool", execute)
    return ran, seen


def raster_proj(proj):
    folder = os.path.join(proj, ".netloom", "attachments", "main")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "sketch.png"), "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n" + b"\0" * 32)
    return proj


def rebuild_steps(board=False):
    steps = [("design.read-example", {"reference": "sketch.png"}),
             ("design.rebuild-plan", {"description": {"kind": "image", "confidence": "low",
                                                      "data": description()},
                                      "source": LINK}),
             ("design.rebuild-example", {}), ("run.kicad_erc", {})]
    if board:
        steps += [("design.update-pcb", {}), ("run.kicad_drc", {})]
    return steps


def run_turn(proj):
    lines = []
    out = ac.run_agent(proj, "rebuild the sketch", emit=lambda line, **k: lines.append(line))
    return out, lines


def test_rebuild_turn_ends_with_the_four_sections(proj, monkeypatch):
    raster_proj(proj)
    ran, _ = script(monkeypatch, rebuild_steps())
    out, lines = run_turn(proj)
    assert out["ok"] and "design.rebuild-example" in ran
    assert out["text"].startswith("Staged the rebuild.")
    for head in SECTIONS:
        assert head in out["text"]
    assert "DRC result" not in out["text"]
    assert "ERC result:\npassed" in out["text"]
    assert lines[-1] == out["text"]


def test_rebuild_turn_reports_the_erc_result_of_the_turn(proj, monkeypatch):
    raster_proj(proj)
    erc = {"ok": True, "report": {"violations": [{"severity": "error", "description": "pin x"}]}}
    script(monkeypatch, rebuild_steps(), erc=erc)
    out, _ = run_turn(proj)
    assert "ERC result:\n1 violation, e.g. error: pin x" in out["text"]


def test_rebuild_turn_without_erc_says_not_run(proj, monkeypatch):
    raster_proj(proj)
    script(monkeypatch, rebuild_steps()[:3])
    out, _ = run_turn(proj)
    assert "ERC result:\nnot run" in out["text"]


def test_board_rebuild_adds_the_drc_section(proj, monkeypatch):
    raster_proj(proj)
    script(monkeypatch, rebuild_steps(board=True))
    out, _ = run_turn(proj)
    for head in SECTIONS + ("DRC result:",):
        assert head in out["text"]


def test_turn_without_rebuild_is_unchanged(proj, monkeypatch):
    script(monkeypatch, [("run.kicad_erc", {})])
    out, _ = run_turn(proj)
    assert out["text"] == "Staged the rebuild." and "Placeholders" not in out["text"]


def test_unreadable_part_is_asked_about_and_nothing_is_staged(proj, monkeypatch):
    raster_proj(proj)
    ask = {"question": "What is part U1?", "recommended": "ne555",
           "options": [{"id": "ne555", "label": "NE555", "why": "most likely"},
                       {"id": "lm358", "label": "LM358", "why": "also fits"}]}
    ran, _ = script(monkeypatch, rebuild_steps()[:2] + [("agent.ask", ask)])
    out, _ = run_turn(proj)
    assert out.get("status") == "waiting"
    assert "design.rebuild-example" not in ran
    assert not ac.ev.read_ghosts(proj)


def test_no_staged_value_is_missing_from_the_report(proj, monkeypatch):
    raster_proj(proj)
    script(monkeypatch, rebuild_steps())
    out, _ = run_turn(proj)
    rep = er.report(proj, PASSED)
    listed = {g["reference"] for g in rep["guessed"]} | {p["reference"] for p in rep["placeholders"]}
    staged = json.dumps(ac.ev.read_ghosts(proj))
    assert staged != "[]"
    for part in er.card(proj)[1]:
        if part.get("value") and part["value"] in staged:
            assert part["reference"] in listed, part
            assert part["reference"] in out["text"]
