"""Autoroute jobs: start, pushed progress, stop with keep / discard, the result as a ghost.

The router is the stand-in of test_kicad_autoroute.py; KiCad's python does the
DSN export and SES import (skipped without it)."""

import os
import shutil
import sys
import tempfile
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, HERE)

import agent_core as ac  # noqa: E402
import netloom as ev  # noqa: E402
import pcb_model  # noqa: E402
import view_api_v1 as api  # noqa: E402
import view_autoroute as va  # noqa: E402
import view_chat  # noqa: E402
from test_kicad_autoroute import STANDIN, needs_kicad, unrouted_board  # noqa: E402

PCB = "rc_led.kicad_pcb"
pytestmark = needs_kicad


@pytest.fixture
def proj(monkeypatch, tmp_path):
    root = os.path.realpath(str(tmp_path))
    unrouted_board(root)
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    monkeypatch.setenv("NETLOOM_ROOTS", root)
    monkeypatch.setenv("NETLOOM_FREEROUTING", STANDIN)
    monkeypatch.setenv("STANDIN_LOG", os.path.join(root, "standin.json"))
    for name in ("STANDIN_SLEEP", "STANDIN_EARLY", "STANDIN_RC", "STANDIN_SES", "STANDIN_LINES"):
        monkeypatch.delenv(name, raising=False)
    va.JOBS.clear()
    yield root
    for job in list(va.JOBS.values()):
        if job.get("proc") and job["proc"].poll() is None:
            job["proc"].kill()
    va.JOBS.clear()
    shutil.rmtree(root, ignore_errors=True)


def raw(proj):
    with open(os.path.join(proj, PCB), "rb") as fh:
        return fh.read()


def post(proj, action, **body):
    return va.post(va.PREFIX + "/" + action, dict(body, file=PCB), proj)["job"]


def refused(proj, action, **body):
    with pytest.raises(api.ApiError) as exc:
        va.post(va.PREFIX + "/" + action, dict({"file": PCB}, **body), proj)
    return exc.value


def running(proj, monkeypatch, **env):
    """Start a run whose router waits; -> the job once its first line is in."""
    monkeypatch.setenv("STANDIN_SLEEP", "30")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    job = post(proj, "start", preset="balanced-2-layer")
    end = time.time() + 60
    while not va.status(proj, PCB)["job"]["lines"]:
        assert time.time() < end, "the router never printed a line"
        time.sleep(0.05)
    return job


def copper(proj):
    items = pcb_model.PcbModel.load(os.path.join(proj, PCB)).items()
    return len(items["segments"]), len(items["vias"])


# ---- presets ------------------------------------------------------------------- #

def test_presets_come_from_the_script_with_the_boards_layers(proj):
    out = va.get(va.PREFIX + "/presets", {"file": [PCB]}, proj)
    assert out["copper"] == ["F.Cu", "B.Cu"]
    assert [p["name"] for p in out["presets"]] == ["1-layer", "fast-2-layer", "balanced-2-layer",
                                                   "multilayer-planes", "aggressive-reroute"]
    one = out["presets"][0]
    assert one["label"] == "1-layer" and one["layers"] == ["F.Cu"] and one["max_layers"] == 1
    assert one["options"] == {"passes": 30, "via_costs": 50, "plane_via_costs": 5,
                              "start_ripup_costs": 100}


# ---- a run that finishes --------------------------------------------------------- #

def test_a_run_routes_a_copy_and_ends_as_one_pending_ghost(proj):
    before = raw(proj)
    seq = va.cursor()
    job = post(proj, "start", preset="balanced-2-layer")
    assert job["state"] == "running" and job["preset"] == "balanced-2-layer"
    done = va.wait(proj, PCB)
    assert done["state"] == "finished" and done["error"] == ""
    assert (done["routed"], done["unrouted"]) == (5, 0)
    assert done["layers"] == ["F.Cu", "B.Cu"] and done["tracks"] == 13 and done["vias"] == 0
    assert raw(proj) == before                       # the run never wrote the board
    assert any("standin: pass" in line for line in done["lines"])
    seen = __import__("json").load(open(os.path.join(proj, "standin.json")))
    assert "-mp" in seen["argv"] and "(layer_rule F.Cu\n      (active on)" in seen["rules"]
    queue = ev.read_ghosts(proj)
    assert [g["id"] for g in queue] == [done["ghost"]]
    assert queue[0]["op"] == "add-copper" and len(queue[0]["args"]["tracks"]) == 13
    assert queue[0]["class"] == "destructive" and queue[0]["status"] == "pending"
    # pushed while it ran: its lines and its end, each naming the board
    _seq, events = va.events_since(seq)
    assert all(e["file"] == PCB and e["job"] == job["id"] for e in events)
    assert any(e.get("line", "").startswith("standin: pass 1") for e in events)
    assert events[-1]["state"] == "finished" and events[-1]["ghost"] == done["ghost"]
    assert not os.path.exists(va.JOBS[os.path.join(proj, PCB)]["routed_board"])   # temp folder gone


def test_applying_the_ghost_adds_the_copper_as_one_undo_step(proj):
    post(proj, "start", preset="fast-2-layer")
    done = va.wait(proj, PCB)
    assert copper(proj) == (0, 0)
    assert "ghosts" in view_chat.state(proj) and len(view_chat.state(proj)["ghosts"]) == 1
    out = view_chat.post("/api/v1/chat/ghost", {"id": done["ghost"], "action": "apply"}, proj)
    assert out["ok"] and copper(proj) == (13, 0)
    assert ev.read_ghosts(proj) == []
    import view_commands
    view_commands.apply("pcb", os.path.join(proj, PCB), proj, [{"op": "undo"}])
    assert copper(proj) == (0, 0)


def test_dismissing_the_ghost_leaves_the_board_byte_identical(proj):
    before = raw(proj)
    post(proj, "start", preset="fast-2-layer")
    done = va.wait(proj, PCB)
    view_chat.post("/api/v1/chat/ghost", {"id": done["ghost"], "action": "dismiss"}, proj)
    assert raw(proj) == before and ev.read_ghosts(proj) == []


def test_the_ghost_tools_and_drc_see_the_router_ghost(proj):
    post(proj, "start", preset="fast-2-layer")
    va.wait(proj, PCB)
    out = ac.execute_tool(proj, "agent.ghosts", {"action": "list"})
    assert out["ok"] and out["count"] == 1 and out["pending"][0]["op"] == "add-copper"
    drc = ac.execute_tool(proj, "run.kicad_drc", {"file": PCB, "pending_ghosts": True})
    assert drc["base"] == "staged" and len(drc["included_ghosts"]) == 1, drc
    assert not drc["skipped_ghosts"]


def test_a_fully_routed_board_finishes_with_nothing_and_no_ghost(proj):
    for name in ("rc_led.kicad_pcb",):
        shutil.copy(os.path.join(ROOT, "samples", "rc_led", name), proj)
    post(proj, "start", preset="balanced-2-layer")
    done = va.wait(proj, PCB)
    assert done["state"] == "finished" and (done["routed"], done["unrouted"]) == (0, 0)
    assert done["ghost"] is None and "nothing to route" in done["note"]
    assert ev.read_ghosts(proj) == []


def test_the_note_names_the_ghosts_connections_and_the_open_nets(proj, monkeypatch):
    monkeypatch.setattr(va.agent_board, "route_counts", lambda report: (3, 2, ["GND", "VCC"]))
    post(proj, "start", preset="balanced-2-layer")
    done = va.wait(proj, PCB)
    assert (done["routed"], done["unrouted"], done["open_nets"]) == (3, 2, ["GND", "VCC"])
    assert "13 track(s) and 0 via(s) close 3 connection(s)" in done["note"]
    assert "GND, VCC" in done["note"]
    assert done["ghost"] and ev.read_ghosts(proj)[0]["status"] == "pending"   # partial result still offered


def test_copper_that_closes_nothing_says_so_in_the_note(proj, monkeypatch):
    monkeypatch.setattr(va.agent_board, "route_counts", lambda report: (0, 2, ["GND"]))
    post(proj, "start", preset="balanced-2-layer")
    done = va.wait(proj, PCB)
    assert done["routed"] == 0 and done["ghost"]
    assert "no open connection gets closed" in done["note"]


def test_route_counts_and_note_are_shared_with_the_agent_tool():
    report = {"before": {"unconnected": 5}, "after": {"unconnected": 2, "unconnected_nets": ["GND"]}}
    assert va.agent_board.route_counts(report) == (3, 2, ["GND"])
    assert va.agent_board.route_counts({"before": {"unconnected": 0}, "after": {"unconnected": 0}}) == (0, 0, [])
    assert "close 3 connection(s)" in va.agent_board.route_note(3, 2, ["GND"], 4, 1)


# ---- refusals -------------------------------------------------------------------- #

def test_start_refusals(proj):
    assert refused(proj, "start", preset="turbo").code == 400
    assert refused(proj, "start").code == 400
    err = refused(proj, "start", preset="1-layer", layers=["F.Cu", "B.Cu"])
    assert err.code == 400 and "1 layer, not 2" in err.reason
    assert refused(proj, "start", preset="fast-2-layer", layers=["In1.Cu"]).code == 400
    assert refused(proj, "start", preset="fast-2-layer", layers="F.Cu").code == 400
    assert refused(proj, "start", preset="fast-2-layer", file="no.kicad_pcb").code == 404
    assert refused(proj, "stop").code == 409 and refused(proj, "keep").code == 409
    assert refused(proj, "nope").code == 404
    assert va.JOBS == {}


def test_a_board_without_outline_or_parts_is_refused_like_the_tool(proj):
    path = os.path.join(proj, PCB)
    m = pcb_model.PcbModel.load(path)
    m.delete_items([g["uuid"] for g in m.items()["graphics"] if g["layer"] == "Edge.Cuts"])
    err = refused(proj, "start", preset="fast-2-layer")
    tool = ac.execute_tool(proj, "design.autoroute", {"file": PCB})
    assert err.code == 409 and err.reason == tool["error"] and "no outline" in err.reason


def test_a_second_start_is_refused_while_one_runs_but_another_board_is_free(proj, monkeypatch):
    shutil.copy(os.path.join(proj, PCB), os.path.join(proj, "other.kicad_pcb"))
    shutil.copy(os.path.join(proj, "rc_led.kicad_pro"), os.path.join(proj, "other.kicad_pro"))
    running(proj, monkeypatch)
    err = refused(proj, "start", preset="fast-2-layer")
    assert err.code == 409 and "already active" in err.reason
    other = va.post(va.PREFIX + "/start", {"file": "other.kicad_pcb", "preset": "fast-2-layer"}, proj)
    assert other["job"]["state"] == "running" and other["job"]["file"] == "other.kicad_pcb"


# ---- stop, keep, discard ---------------------------------------------------------- #

def gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def test_stop_then_keep_turns_the_partial_result_into_a_ghost(proj, monkeypatch):
    before = raw(proj)
    running(proj, monkeypatch, STANDIN_EARLY="1")
    proc = va.JOBS[os.path.join(proj, PCB)]["proc"]
    router = __import__("json").load(open(os.path.join(proj, "standin.json")))["pid"]
    assert post(proj, "stop")["state"] == "stopping"
    stopped = va.wait(proj, PCB)
    assert stopped["state"] == "stopped" and stopped["partial"] is True
    assert (stopped["routed"], stopped["unrouted"]) == (5, 0) and stopped["ghost"] is None
    assert proc.poll() is not None and gone(router)
    assert raw(proj) == before and ev.read_ghosts(proj) == []
    err = refused(proj, "start", preset="fast-2-layer")
    assert err.code == 409 and "keep or discard" in err.reason
    kept = post(proj, "keep")
    assert kept["state"] == "kept" and kept["ghost"] and (kept["routed"], kept["unrouted"]) == (5, 0)
    assert [g["id"] for g in ev.read_ghosts(proj)] == [kept["ghost"]]
    assert raw(proj) == before
    monkeypatch.setenv("STANDIN_SLEEP", "0")
    assert post(proj, "start", preset="fast-2-layer")["state"] == "running"   # the slot is free
    va.wait(proj, PCB)


def test_stop_then_discard_leaves_nothing(proj, monkeypatch):
    before = raw(proj)
    running(proj, monkeypatch, STANDIN_EARLY="1")
    work = va.JOBS[os.path.join(proj, PCB)]["work"]
    post(proj, "stop")
    va.wait(proj, PCB)
    out = post(proj, "discard")
    assert out["state"] == "discarded" and out["ghost"] is None
    assert ev.read_ghosts(proj) == [] and raw(proj) == before and not os.path.exists(work)
    monkeypatch.setenv("STANDIN_SLEEP", "0")
    assert post(proj, "start", preset="fast-2-layer")["state"] == "running"
    va.wait(proj, PCB)


def test_keep_with_no_partial_result_says_so_and_makes_no_ghost(proj, monkeypatch):
    running(proj, monkeypatch)                       # the router leaves no session
    post(proj, "stop")
    stopped = va.wait(proj, PCB)
    assert stopped["state"] == "stopped" and stopped["partial"] is False
    kept = post(proj, "keep")
    assert "nothing to keep" in kept["note"] and kept["ghost"] is None
    assert ev.read_ghosts(proj) == []


# ---- failure ---------------------------------------------------------------------- #

@pytest.mark.parametrize("env,word", [({"STANDIN_RC": "7"}, "rc=7"),
                                      ({"NETLOOM_FREEROUTING": "/no/such/router"}, "not found")])
def test_a_failing_run_ends_in_error_and_frees_the_slot(proj, monkeypatch, env, word):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    seq = va.cursor()
    post(proj, "start", preset="fast-2-layer")
    done = va.wait(proj, PCB)
    assert done["state"] == "error" and word in done["error"], done
    assert ev.read_ghosts(proj) == []
    _seq, events = va.events_since(seq)
    assert events[-1]["state"] == "error" and word in events[-1]["error"]
    for key in env:
        monkeypatch.delenv(key)
    monkeypatch.setenv("NETLOOM_FREEROUTING", STANDIN)
    assert post(proj, "start", preset="fast-2-layer")["state"] == "running"
    assert va.wait(proj, PCB)["state"] == "finished"


def test_status_gives_the_lines_so_far_to_a_late_client(proj, monkeypatch):
    assert va.status(proj, PCB)["job"] is None
    running(proj, monkeypatch)
    job = va.get(va.PREFIX, {"file": [PCB]}, proj)["job"]
    assert job["state"] == "running" and job["lines"][0].startswith("standin: pass 1")
