"""Regression tests for the 2026-11 audit: cross-site requests, the session
backup, the two undefined names, tool results over the cap and the project
lock that browser edits now share with agents and MCP servers."""

import common
import hashlib
import http.client
import json
import os
import shutil
import subprocess
import sys
import uuid
import threading
import time
from functools import partial
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, ROOT)

import agent_core  # noqa: E402
import netloom as ev  # noqa: E402
import edit_session  # noqa: E402
import pcb_model  # noqa: E402
import view_api_v1 as api  # noqa: E402
import view_commands  # noqa: E402

HAVE_CLI = bool(shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI") or os.path.isfile(
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"))
needs_cli = pytest.mark.skipif(not HAVE_CLI, reason="kicad-cli missing")

SAMPLE = os.path.join(ROOT, "samples", "rc_led")


def _subdir(parent, prefix):
    """A fresh, uniquely named folder inside `parent` (which pytest owns and removes)."""
    path = os.path.join(str(parent), prefix + uuid.uuid4().hex[:8])
    os.makedirs(path)
    return path


def _project(parent, *names):
    """A sample project in its own folder inside `parent` (a folder the test owns)."""
    proj = _subdir(str(parent), "audit-")
    for name in names or ("rc_led.kicad_sch", "rc_led.kicad_pcb", "rc_led.kicad_pro"):
        shutil.copy(os.path.join(SAMPLE, name), proj)
    return proj


def _sha(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


# ---- cross-site writes and DNS rebinding ----------------------------------- #

@pytest.fixture()
def server(monkeypatch, tmp_path):
    proj = _project(tmp_path)
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH",
                       os.path.join(_subdir(str(tmp_path), "audit-settings-"), "settings.json"))
    monkeypatch.delenv("NETLOOM_VIEW_HOSTS", raising=False)
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")      # never reach the real Hermes kanban
    viewer = SimpleNamespace(project_dir=proj)
    srv = ev.http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(ev.Handler, directory=proj, viewer=viewer))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield SimpleNamespace(port=srv.server_address[1], proj=proj)
    srv.shutdown()


def _request(srv, method, path, payload=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=20)
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    conn.request(method, path, body=body, headers=headers or {})
    res = conn.getresponse()
    raw = res.read()
    try:
        return res.status, json.loads(raw)
    except ValueError:
        return res.status, raw


LABEL = {"file": "rc_led.kicad_sch",
         "commands": [{"op": "add-label", "text": "PWNED", "at": [50, 50]}]}


@pytest.mark.parametrize("headers", [
    {"Content-Type": "text/plain", "Origin": "https://evil.example"},
    {"Content-Type": "application/json", "Origin": "https://evil.example"},
    {"Content-Type": "text/plain", "Origin": "null"},
    {"Content-Type": "text/plain", "Sec-Fetch-Site": "cross-site"},
])
def test_a_foreign_page_cannot_edit_the_design(server, headers):
    sch = os.path.join(server.proj, "rc_led.kicad_sch")
    before = _sha(sch)
    status, out = _request(server, "POST", "/api/v1/sch/commands", LABEL, headers)
    assert status == 403 and out["ok"] is False
    assert _sha(sch) == before


@pytest.mark.parametrize("path, payload", [
    ("/git", {"op": "create", "branch": "evil"}),
    ("/run", {"tool": "route"}),
    ("/send", {"text": "delete everything", "agent": True}),
    ("/project/new", {"name": "evil"}),
    ("/model-edit", {"kind": "sch", "op": "undo"}),
    ("/api/v1/chat/send", {"text": "delete everything", "mode": "agent"}),
    ("/api/v1/project/open", {"path": "/tmp"}),
])
def test_every_write_endpoint_refuses_a_foreign_origin(server, path, payload):
    status, out = _request(server, "POST", path, payload,
                           {"Content-Type": "text/plain", "Origin": "https://evil.example"})
    assert status == 403 and "cross-site" in out["reason"]
    assert_nothing_written(server.proj)


def assert_nothing_written(proj):
    """Nothing named 'evil' next to the project and nothing queued in its inbox."""
    assert not os.path.exists(os.path.join(os.path.dirname(proj), "evil"))
    assert not os.path.exists(os.path.join(proj, ".netloom", "inbox"))     # nothing queued


def test_the_write_check_notices_evil_and_a_queued_inbox_entry(tmp_path):
    clean = _project(tmp_path)
    assert_nothing_written(clean)
    (tmp_path / "evil").mkdir()
    with pytest.raises(AssertionError):
        assert_nothing_written(clean)
    (tmp_path / "evil").rmdir()
    os.makedirs(os.path.join(clean, ".netloom", "inbox"))
    with pytest.raises(AssertionError):
        assert_nothing_written(clean)


def test_the_viewer_itself_and_scripts_still_write(server):
    sch = os.path.join(server.proj, "rc_led.kicad_sch")
    for headers in ({"Content-Type": "application/json"},                       # curl, an agent
                    {"Content-Type": "application/json",
                     "Origin": "http://127.0.0.1:%d" % server.port},             # the viewer
                    {"Content-Type": "application/json",
                     "Origin": "http://localhost:5173"}):                        # vite dev client
        before = _sha(sch)
        status, out = _request(server, "POST", "/api/v1/sch/commands", LABEL, headers)
        assert status == 200 and out["ok"], out
        assert _sha(sch) != before


def test_a_rebound_host_name_is_refused(server):
    for method, path in (("GET", "/api/v1/project"), ("GET", "/status.json"),
                         ("HEAD", "/index.html")):
        status, _ = _request(server, method, path, headers={"Host": "evil.example:%d" % server.port})
        assert status == 403, (method, path)
    for host in ("127.0.0.1:%d" % server.port, "localhost:%d" % server.port,
                 "[::1]:%d" % server.port, "my-mac.tail1234.ts.net"):
        status, out = _request(server, "GET", "/api/v1/project", headers={"Host": host})
        assert status == 200 and out["ok"], host


def test_a_tailscale_name_writes_from_its_own_origin_only(server, monkeypatch):
    name = "my-mac.tail1234.ts.net"
    ok = {"Content-Type": "application/json", "Host": name, "Origin": "https://" + name}
    status, out = _request(server, "POST", "/api/v1/presence", {"actor": "me"}, ok)
    assert status == 200 and out["ok"]
    other = dict(ok, Origin="https://attacker.tail9999.ts.net")
    assert _request(server, "POST", "/api/v1/presence", {"actor": "me"}, other)[0] == 403
    # any other name has to be listed
    lan = {"Content-Type": "application/json", "Host": "bench-pc.lan:8765"}
    assert _request(server, "GET", "/api/v1/project", headers=lan)[0] == 403
    monkeypatch.setenv("NETLOOM_VIEW_HOSTS", "other.lan, bench-pc.lan")
    assert _request(server, "GET", "/api/v1/project", headers=lan)[0] == 200


def test_a_viewer_opened_from_another_machine_writes_its_settings_and_git_state(server, monkeypatch):
    """Settings and git writes used to need a loopback Origin: a page opened
    under a Tailscale or listed name could not answer the version question."""
    name = "my-mac.tail1234.ts.net"
    own = {"Content-Type": "application/json", "Host": name, "Origin": "https://" + name}
    status, out = _request(server, "POST", "/api/v1/git/answer", {"answer": "no"}, own)
    assert status == 200 and out["ok"], out
    monkeypatch.setenv("NETLOOM_VIEW_HOSTS", "bench-pc.lan")
    lan = {"Content-Type": "application/json", "Host": "bench-pc.lan:%d" % server.port,
           "Origin": "http://bench-pc.lan:%d" % server.port}
    status, out = _request(server, "POST", "/api/v1/settings", {"model": "deepseek-chat"}, lan)
    assert status == 200 and out["ok"], out
    # another site, another port on the same name, or a body that is not JSON: refused
    for bad in (dict(own, Origin="https://attacker.tail9999.ts.net"),
                dict(lan, Origin="http://bench-pc.lan:9999"),
                dict(own, **{"Content-Type": "text/plain"})):
        status, _ = _request(server, "POST", "/api/v1/git/answer", {"answer": "yes"}, bad)
        assert status == 403, bad


def test_host_side_actions_stay_loopback_only_under_another_name(server):
    """Share, reveal and the fab hand-off act on the host machine: the page's
    own non-loopback origin does not open them (settings and git only)."""
    name = "my-mac.tail1234.ts.net"
    own = {"Content-Type": "application/json", "Host": name, "Origin": "https://" + name}
    for path in ("/api/v1/share/start", "/api/v1/files/reveal", "/api/v1/fab/send-to-quote"):
        assert _request(server, "POST", path, {}, own)[0] == 403, path


# ---- the session .bak ------------------------------------------------------- #

def test_the_backup_survives_alternating_between_files(tmp_path):
    proj = _project(tmp_path)
    sch, pcb = (os.path.join(proj, n) for n in ("rc_led.kicad_sch", "rc_led.kicad_pcb"))
    raw_sch, raw_pcb = _sha(sch), _sha(pcb)

    def label(text, x):
        view_commands.apply("sch", sch, proj, [{"op": "add-label", "text": text, "at": [x, 180]}])

    def track(x):
        view_commands.apply("pcb", pcb, proj, [
            {"op": "add-track", "points": [[x, 140], [x + 4, 140]], "layer": "F.Cu",
             "net": "GND", "force": True}])

    label("A1", 30)
    track(120)
    label("A2", 40)          # back on the schematic: this used to re-take the .bak
    track(130)
    assert _sha(sch) != raw_sch and _sha(pcb) != raw_pcb
    assert _sha(common.backup_path(proj, sch)) == raw_sch
    assert _sha(common.backup_path(proj, pcb)) == raw_pcb


def test_a_new_session_still_takes_a_fresh_backup_and_old_state_is_understood(tmp_path):
    proj = _project(tmp_path)
    pcb = os.path.join(proj, "rc_led.kicad_pcb")
    raw = _sha(pcb)
    # state written by a viewer before the per-file map existed
    os.makedirs(edit_session.workflow_dir(proj))
    edit_session.write_json(os.path.join(edit_session.workflow_dir(proj), edit_session.SESSION_FILE),
                            {"session": "sA", "board": "rc_led.kicad_pcb", "backup": "rc_led.kicad_pcb.bak"})
    assert edit_session.backup_once(pcb, "sA", proj) is None           # already backed up
    m = pcb_model.PcbModel.load(pcb, session="sB")
    m.add_track_segment((120, 120), (124, 120), netname="GND")
    assert _sha(common.backup_path(proj, pcb)) == raw
    m2 = pcb_model.PcbModel.load(pcb, session="sC")
    m2.add_track_segment((130, 130), (134, 130), netname="GND")
    assert _sha(common.backup_path(proj, pcb)) != raw, "a new session backs up the then-current file"


# ---- the two undefined names ------------------------------------------------ #

def test_push_entry_renames_reissued_uuids_in_the_ledger(tmp_path):
    proj = _subdir(str(tmp_path), "audit-ledger-")
    edit_session.push_entry(proj, "s", "add", [{"uuid": "old", "uuids": ["old", "keep"]}],
                            [{"nested": {"uuid": "old"}}])
    edit_session.push_entry(proj, "s", "re-add", [], [], mapping={"old": "new"})
    first = edit_session.read_ledger(edit_session.ledger_path(proj))[0]
    assert first["forward"] == [{"uuid": "new", "uuids": ["new", "keep"]}]
    assert first["inverse"] == [{"nested": {"uuid": "new"}}]
    assert pcb_model.rename_uuids is edit_session.rename_uuids      # one implementation


@needs_cli
def test_the_sim_pane_gets_a_real_netlist(tmp_path):
    proj = _project(tmp_path)
    view_dir = _subdir(proj, "audit-view-")   # inside NETLOOM_ROOTS
    viewer = ev.Viewer(proj, 0, view_dir, os.path.join(view_dir, "viewer.log"))
    xml_text = viewer._sim_netlist(os.path.join(proj, "rc_led.kicad_sch"))
    assert "<net " in xml_text and 'ref="R1"' in xml_text


# ---- tool results over the cap ---------------------------------------------- #

def test_an_oversized_result_is_shortened_not_sliced():
    result = agent_core._list_items(os.path.join(ROOT, "samples", "rc_led_zone"), {"kind": "pcb"})
    raw = json.dumps(result, ensure_ascii=False)
    assert len(raw) > agent_core.TOOL_RESULT_CAP
    with pytest.raises(ValueError):
        json.loads(raw[:agent_core.TOOL_RESULT_CAP])           # what the model used to get
    text = agent_core.result_text(result)
    shown = json.loads(text)
    assert len(text) <= agent_core.TOOL_RESULT_CAP
    assert shown["counts"] == result["counts"]                 # the totals stay true
    # the zone polygons go first, so every net, track and zone is still listed
    for kind in ("nets", "segments", "zones"):
        assert len(shown["items"][kind]) == len(result["items"][kind])
    note = shown["truncated"]
    # the listing names a fill by its point count; where long point lists do come
    # back (the model's own items), those are what gets shortened first
    board = next(n for n in os.listdir(os.path.join(ROOT, "samples", "rc_led_zone"))
                 if n.endswith(".kicad_pcb"))
    raw_items = pcb_model.PcbModel.load(os.path.join(ROOT, "samples", "rc_led_zone", board)).items()
    cut = json.loads(agent_core.result_text({"ok": True, "items": raw_items}))
    assert cut["truncated"]["points_shortened"] >= 1
    for name, (kept, total) in note["lists"].items():
        assert kept < total and name.startswith("items.")
    assert result["items"]["zones"] == agent_core._list_items(
        os.path.join(ROOT, "samples", "rc_led_zone"), {"kind": "pcb"})["items"]["zones"], \
        "the tool's own result is not modified"


def test_result_text_edge_cases():
    small = {"ok": True, "a": [1, 2, 3]}
    assert agent_core.result_text(small) == json.dumps(small)
    blob = json.loads(agent_core.result_text({"ok": True, "blob": "x" * 9000}))
    assert blob["blob"].endswith("(truncated)") and len(blob["blob"]) < 500
    rows = [{"i": i, "sub": [{"a": i}, {"b": i}]} for i in range(900)]
    text = agent_core.result_text({"ok": True, "rows": rows})
    shown = json.loads(text)
    assert len(text) <= agent_core.TOOL_RESULT_CAP
    assert shown["rows"] == rows[:len(shown["rows"])]          # a prefix, in order
    assert shown["truncated"]["lists"]["rows"] == [len(shown["rows"]), 900]
    flat = json.loads(agent_core.result_text({"k%d" % i: i for i in range(2000)}))
    assert flat["ok"] is False and "narrow" in flat["error"]
    assert len(agent_core.result_text({"ok": True, "rows": rows}, cap=600)) <= 600


def test_the_agent_loop_feeds_the_model_valid_json(monkeypatch, tmp_path):
    proj = _project(tmp_path)
    seen = []

    def fake_llm(messages, tools):
        seen.append(messages[-1])
        if len(seen) == 1:
            return {"content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {
                "name": "model_list-items", "arguments": json.dumps({"kind": "pcb"})}}]}
        return {"content": "done"}

    monkeypatch.setattr(agent_core, "chat_complete", fake_llm)
    monkeypatch.setattr(agent_core, "execute_tool",
                        lambda *a, **k: {"ok": True, "items": {"pads": [{"n": i, "at": [i, i]} for i in range(2000)]}})
    out = agent_core.run_agent(proj, "list the board", emit=lambda line: None)
    assert out["ok"]
    tool_message = seen[1]
    assert tool_message["role"] == "tool"
    shown = json.loads(tool_message["content"])
    assert shown["truncated"]["lists"]["items.pads"][1] == 2000


# ---- one writer per project -------------------------------------------------- #

def test_the_project_lock_is_reentrant_in_one_thread(tmp_path):
    proj = _subdir(str(tmp_path), "audit-lock-")
    with edit_session.project_lock(proj):
        with edit_session.project_lock(proj):                  # an agent tool applying its edit
            with edit_session.project_lock(os.path.join(proj, ".")):
                pass
    done = []
    worker = threading.Thread(target=lambda: (edit_session.project_lock(proj).__enter__(), done.append(1)))
    worker.start()
    worker.join(5)
    assert done, "released after the outermost exit"


def _holder(proj):
    """Another process holding the project lock until its stdin closes."""
    code = ("import sys; sys.path.insert(0, %r); import edit_session\n"
            "with edit_session.project_lock(%r):\n"
            "    print('held', flush=True); sys.stdin.read()\n"
            % (os.path.join(ROOT, "scripts", "netloom"), proj))
    proc = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "held"
    return proc


def test_a_browser_edit_waits_for_another_process(server):
    sch = os.path.join(server.proj, "rc_led.kicad_sch")
    before = _sha(sch)
    holder = _holder(server.proj)
    result = {}
    worker = threading.Thread(target=lambda: result.update(zip(("status", "out"), _request(
        server, "POST", "/api/v1/sch/commands", LABEL, {"Content-Type": "application/json"}))))
    try:
        worker.start()
        time.sleep(0.8)
        assert worker.is_alive() and _sha(sch) == before, "the edit must wait for the lock"
    finally:
        holder.stdin.close()
        holder.wait(10)
    worker.join(20)
    assert result["status"] == 200 and _sha(sch) != before


def test_checks_do_not_wait_for_the_lock_but_agent_edits_do(tmp_path):
    proj = _project(tmp_path)
    holder = _holder(proj)
    try:
        started = time.monotonic()
        listed = agent_core.execute_tool(proj, "model.list-items", {"kind": "pcb"})
        assert listed["ok"] and time.monotonic() - started < 5
        result = {}
        worker = threading.Thread(target=lambda: result.update(agent_core.execute_tool(
            proj, "model.pcb.add-track", {"points": [[120, 140], [124, 140]]})))
        worker.start()
        time.sleep(0.8)
        assert worker.is_alive(), "staging an edit writes the ghost queue: it waits"
    finally:
        holder.stdin.close()
        holder.wait(10)
    worker.join(20)
    assert result.get("ok"), result
