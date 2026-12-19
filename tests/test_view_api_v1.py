"""/api/v1 + /v6 routes of netloom (view_api_v1.py) against a live server."""

import common
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from functools import partial
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import netloom as ev  # noqa: E402
import view_api_v1 as api  # noqa: E402
import web_build  # noqa: E402

HAVE_CLI = bool(shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI") or os.path.isfile(
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"))
needs_cli = pytest.mark.skipif(not HAVE_CLI, reason="kicad-cli missing")

HAVE_CLI = bool(shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI") or os.path.isfile(
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"))
needs_cli = pytest.mark.skipif(not HAVE_CLI, reason="kicad-cli missing")


@pytest.fixture()
def server(monkeypatch, tmp_path):
    proj = tempfile.mkdtemp(prefix="api-v1-", dir=str(tmp_path))
    for name in ("rc_led.kicad_sch", "rc_led.kicad_pcb", "rc_led.kicad_pro"):
        shutil.copy(os.path.join(ROOT, "samples", "rc_led", name), proj)
    os.makedirs(os.path.join(proj, "backups"))
    shutil.copy(os.path.join(ROOT, "samples", "rc_led", "rc_led.kicad_sch"),
                os.path.join(proj, "backups", "old.kicad_sch"))
    dist_parent = tempfile.mkdtemp(prefix="v6-", dir=str(tmp_path))   # secret.txt lands here
    dist = os.path.join(dist_parent, "dist")
    os.makedirs(dist)
    monkeypatch.setattr(api, "V6_DIST", dist)
    # settings live outside the project: never write the developer's real file
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH",
                       os.path.join(tempfile.mkdtemp(prefix="api-settings-", dir=str(tmp_path)), "settings.json"))
    monkeypatch.setattr(api, "EVENT_POLL_S", 0.05)
    viewer = SimpleNamespace(project_dir=proj)
    srv = ev.http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(ev.Handler, directory=proj, viewer=viewer))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield SimpleNamespace(port=srv.server_address[1], proj=proj, dist=dist, viewer=viewer)
    srv.shutdown()


def get(srv, path):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    conn.request("GET", path)
    res = conn.getresponse()
    body = res.read()
    return res.status, res.getheader("Content-Type"), body


def test_legacy_send_turn_is_busy_and_stoppable_over_http(server, monkeypatch):
    import agent_core
    started, release = threading.Event(), threading.Event()
    calls = {"n": 0}

    def complete(messages, tools, turn=None):  # the worker passes its turn snapshot
        calls["n"] += 1
        if calls["n"] > 1:
            return {"content": "done"}
        return {"content": "", "tool_calls": [
            {"id": "c%d" % i, "type": "function",
             "function": {"name": "model_pcb_add-via", "arguments": json.dumps({"at": [i, i]})}}
            for i in (1, 2)]}

    def execute(project_dir, name, arguments, auto_apply_small=False, **_mode):
        started.set()
        assert release.wait(10)
        return {"ok": True}

    monkeypatch.setattr(agent_core, "chat_complete", complete)
    monkeypatch.setattr(agent_core, "execute_tool", execute)
    status, out = _post(server, "/send", {"text": "go", "agent": True})
    assert status == 200 and out["agent"] is True
    _, _, body = get(server, "/api/v1/chat")
    assert json.loads(body)["busy"] is True
    assert started.wait(10)
    assert _post(server, "/api/v1/chat/stop", {}) == (200, {"ok": True})
    assert _post(server, "/api/v1/chat/stop", {"channel": "../x"})[0] == 400
    release.set()
    for _ in range(500):
        _, _, body = get(server, "/api/v1/chat")
        if not json.loads(body)["busy"]:
            break
        time.sleep(0.01)
    state = json.loads(body)
    assert state["busy"] is False
    agent = [r["text"] for r in state["rows"] if r.get("role") == "agent"]
    assert len(agent) == 3 and "stopped" in agent[-1]       # call, result, stopped


def test_project_lists_design_files(server):
    status, _, body = get(server, "/api/v1/project")
    out = json.loads(body)
    assert status == 200 and out["ok"]
    assert [f["path"] for f in out["files"]] == ["rc_led.kicad_pcb", "rc_led.kicad_sch"]


def test_schematic_document(server):
    status, _, body = get(server, "/api/v1/sch")
    doc = json.loads(body)["document"]
    assert status == 200
    assert doc["file"] == "rc_led.kicad_sch"
    assert len(doc["symbols"]) == 8
    names = {n["name"] for n in doc["nets"] if any(not r.startswith("#") for r, _ in n["pins"])}
    assert names == {"+3V3", "GND", "/LED_A"}


@pytest.mark.parametrize("rel,code", [
    ("../etc/x.kicad_sch", 400),
    ("/abs.kicad_sch", 400),
    ("rc_led.kicad_pcb", 400),
    ("nope.kicad_sch", 404),
])
def test_schematic_rejects_bad_paths(server, rel, code):
    status, _, body = get(server, "/api/v1/sch?file=" + rel)
    assert status == code and json.loads(body)["ok"] is False


def test_unreadable_schematic_is_a_clean_error(server):
    with open(os.path.join(server.proj, "broken.kicad_sch"), "w") as fh:
        fh.write("(kicad_sch (version 1)")
    status, _, body = get(server, "/api/v1/sch?file=broken.kicad_sch")
    assert status == 422 and "cannot read" in json.loads(body)["reason"]


def test_events_push_doc_changed(server):
    conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    conn.request("GET", "/api/v1/events")
    res = conn.getresponse()
    assert res.getheader("Content-Type") == "text/event-stream"

    def next_event():
        lines = []
        while True:
            line = res.fp.readline().decode().rstrip("\n")
            if not line and lines:
                return lines
            if line and not line.startswith(":"):
                lines.append(line)

    assert next_event()[0] == "event: hello"
    time.sleep(0.1)
    path = os.path.join(server.proj, "rc_led.kicad_sch")
    with open(path, "a") as fh:
        fh.write("\n")
    ev_lines = next_event()
    assert ev_lines[0] == "event: doc-changed"
    data = json.loads(ev_lines[1][len("data: "):])
    assert {k: data[k] for k in ("file", "removed", "kind")} == {
        "file": "rc_led.kicad_sch", "removed": False, "kind": "sch"}
    assert data["actor"] == "external"
    conn.close()


def test_v6_static_and_missing_build(server):
    status, ctype, body = get(server, "/v6/")
    assert status == 503 and b"npm --prefix web install && npm --prefix web run build" in body
    with open(os.path.join(server.dist, "index.html"), "w") as fh:
        fh.write("<!doctype html><title>v6</title>")
    os.makedirs(os.path.join(server.dist, "assets"))
    with open(os.path.join(server.dist, "assets", "a.js"), "w") as fh:
        fh.write("export {}")
    assert get(server, "/v6/")[0] == 200
    status, ctype, _ = get(server, "/v6/assets/a.js")
    assert status == 200 and "javascript" in ctype
    assert get(server, "/v6/some/route")[0] == 200          # SPA fallback
    # traversal never leaves dist: dotted names 404, the rest get the index
    with open(os.path.join(os.path.dirname(server.dist), "secret.txt"), "w") as fh:
        fh.write("secret")
    status, _, body = get(server, "/v6/../secret.txt")
    assert status == 404 and b"secret" not in body
    status, _, body = get(server, "/v6/../../etc/passwd")
    assert body.startswith(b"<!doctype html>")


def post(srv, path, body):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=30)
    conn.request("POST", path, body=json.dumps(body), headers={"Content-Type": "application/json"})
    res = conn.getresponse()
    return res.status, json.loads(res.read())


def test_actor_lands_on_the_undo_ledger(server):
    d = server.proj
    status, _, body = get(server, "/api/v1/pcb")
    doc = json.loads(body)["document"]
    c1 = next(f for f in doc["footprints"] if f["ref"] == "C1")
    status, out = post(server, "/api/v1/pcb/commands", {
        "file": "rc_led.kicad_pcb", "actor": "egm-goldfish",
        "commands": [{"op": "move-footprint", "uuid": c1["uuid"],
                      "at": [c1["at"][0] + 1, c1["at"][1]]}]})
    assert status == 200
    import edit_session
    ledger = edit_session.read_ledger(edit_session.ledger_path(d))
    assert ledger[-1]["session"] == "egm-goldfish"
    # no actor -> the running session, never an empty string
    c1 = next(f for f in out["document"]["footprints"] if f["ref"] == "C1")
    post(server, "/api/v1/pcb/commands", {
        "file": "rc_led.kicad_pcb",
        "commands": [{"op": "move-footprint", "uuid": c1["uuid"],
                      "at": [c1["at"][0] + 1, c1["at"][1]]}]})
    ledger = edit_session.read_ledger(edit_session.ledger_path(d))
    assert ledger[-1]["session"]


def test_board_document_survives_a_broken_rules_file(server):
    d = server.proj
    with open(os.path.join(d, "rc_led.kicad_dru"), "w", encoding="utf-8") as fh:
        fh.write("((( unparsable")
    status, _, body = get(server, "/api/v1/pcb")
    assert status == 200 and json.loads(body)["document"]["footprints"]
    os.remove(os.path.join(d, "rc_led.kicad_dru"))


def test_board_document_and_commands(server):
    status, _, body = get(server, "/api/v1/pcb")
    doc = json.loads(body)["document"]
    assert status == 200 and doc["kind"] == "pcb" and doc["unrouted"] == 0
    c1 = next(f for f in doc["footprints"] if f["ref"] == "C1")
    status, out = post(server, "/api/v1/pcb/commands", {
        "file": "rc_led.kicad_pcb", "client": "t1", "actor": "you",
        "commands": [{"op": "move-footprint", "uuid": c1["uuid"], "at": [c1["at"][0] + 5, c1["at"][1]]}]})
    assert status == 200 and out["document"]["unrouted"] > 0
    status, out = post(server, "/api/v1/pcb/commands", {"file": "rc_led.kicad_pcb", "commands": [{"op": "undo"}]})
    assert status == 200 and out["document"]["unrouted"] == 0
    status, out = post(server, "/api/v1/pcb/commands", {"file": "rc_led.kicad_pcb", "commands": [{"op": "explode"}]})
    assert status == 400 and "unknown pcb op" in out["reason"]


def read_event(res):
    lines = []
    while True:
        line = res.fp.readline().decode().rstrip("\n")
        if not line and lines:
            return lines[0][len("event: "):], json.loads(lines[1][len("data: "):])
        if line and not line.startswith(":"):
            lines.append(line)


def test_agent_edits_are_attributed(server):
    conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
    conn.request("GET", "/api/v1/events")
    res = conn.getresponse()
    assert read_event(res)[0] == "hello"
    status, _ = post(server, "/api/v1/presence", {"actor": "Hermes", "file": "rc_led.kicad_pcb",
                                                  "at": [110, 105], "note": "routing GND"})
    assert status == 200
    kind, data = read_event(res)
    assert kind == "presence" and data["presence"][0]["actor"] == "Hermes"
    doc = json.loads(get(server, "/api/v1/pcb")[2])["document"]
    fp = doc["footprints"][0]
    post(server, "/api/v1/pcb/commands", {"file": "rc_led.kicad_pcb", "actor": "Hermes", "client": "agent-1",
                                          "commands": [{"op": "rotate-footprint", "uuid": fp["uuid"], "angle": 90}]})
    while True:
        kind, data = read_event(res)
        if kind == "doc-changed":
            break
    assert data["file"] == "rc_led.kicad_pcb" and data["actor"] == "Hermes" and data["client"] == "agent-1"
    conn.close()


def test_presence_validation(server):
    assert post(server, "/api/v1/presence", {"actor": ""})[0] == 400
    assert post(server, "/api/v1/presence", {"actor": "a", "at": [1, "x"]})[0] == 400
    assert post(server, "/api/v1/presence", {"actor": "a", "leave": True})[0] == 200


def _png(size):
    """A valid PNG of roughly `size` bytes (incompressible pixels)."""
    import struct
    import zlib
    w = h = int((size / 3) ** 0.5) + 1
    rows = b"".join(b"\x00" + os.urandom(w * 3) for _ in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(rows, 0)) + chunk(b"IEND", b""))


def test_large_images_fit_through_schematic_commands_only(server):
    import base64
    data = base64.b64encode(_png(2 * 1024 * 1024)).decode()          # ~2.7 MB of base64
    status, out = post(server, "/api/v1/sch/commands", {
        "file": "rc_led.kicad_sch", "commands": [{"op": "add-drawing", "kind": "image", "at": [200, 200], "data": data}]})
    assert status == 200, out
    assert len(out["document"]["images"]) == 1 and out["document"]["images"][0]["px"]
    # other endpoints keep the small limit, with a clear answer
    status, out = post(server, "/api/v1/presence", {"actor": "x", "note": "y" * (300 * 1024)})
    assert status == 413 and "KiB" in out["reason"]


@needs_cli
def test_update_pcb_from_schematic_over_the_api(server):
    pcb = os.path.join(server.proj, "rc_led.kicad_pcb")
    with open(pcb, encoding="utf-8") as fh:
        before = fh.read()
    # the board DRC carries pcbnew's schematic-parity check
    status, out = post(server, "/api/v1/pcb/drc", {"file": "rc_led.kicad_pcb"})
    assert status == 200 and any(v["group"] == "schematic_parity" for v in out["violations"])
    status, out = post(server, "/api/v1/pcb/sync-preview", {"file": "rc_led.kicad_pcb", "delete_extra": True, "replace": True})
    assert status == 200 and out["changes"] and out["schematic"] == "rc_led.kicad_sch"
    with open(pcb, encoding="utf-8") as fh:
        assert fh.read() == before                      # a preview writes nothing
    status, out = post(server, "/api/v1/pcb/sync-preview", {"file": "rc_led.kicad_pcb", "replace": 1})
    assert status == 400
    status, out = post(server, "/api/v1/pcb/commands", {"file": "rc_led.kicad_pcb", "commands": [{"op": "update-from-schematic"}]})
    assert status == 200 and out["results"][0]["changes"]
    libs = {f["ref"]: f["lib"] for f in out["document"]["footprints"]}
    assert libs["R1"] == "Resistor_SMD:R_0805_2012Metric"
    status, out = post(server, "/api/v1/pcb/drc", {"file": "rc_led.kicad_pcb"})
    assert not [v for v in out["violations"] if v["group"] == "schematic_parity"]


def test_footprint_library_endpoints(server):
    from netloomcore import footprints
    if not footprints.system_dir():
        pytest.skip("KiCad footprint libraries missing")
    status, _, body = get(server, "/api/v1/fp/search?q=0805&filters=R_*&pins=2")
    rows = json.loads(body)["results"]
    assert status == 200 and rows and all(r["name"].startswith("R_") for r in rows)
    status, _, body = get(server, "/api/v1/fp/libs")
    assert status == 200 and "Resistor_SMD" in json.loads(body)["libs"]
    status, _, body = get(server, "/api/v1/fp/footprint?id=Resistor_SMD:R_0805_2012Metric")
    fp = json.loads(body)["footprint"]
    assert status == 200 and len(fp["pads"]) == 2 and fp["descr"]
    for bad in ("Resistor_SMD:Nope", "../x:y", "nocolon"):
        status, _, _ = get(server, "/api/v1/fp/footprint?id=" + bad)
        assert status == 404
    status, _, _ = get(server, "/api/v1/fp/search?q=x&pins=two")
    assert status == 400


@needs_cli
def test_refill_is_a_barrier(tmp_path):
    """S4: refill counts fills, rewrites once (2nd run no-op), leaves a .bak
    and closes the ledger — undo across it refuses."""
    import view_commands as vc
    proj = str(tmp_path / "api-refill")
    os.makedirs(proj)
    for name in os.listdir(os.path.join(ROOT, "samples", "rc_led_zone")):
        src = os.path.join(ROOT, "samples", "rc_led_zone", name)
        if os.path.isfile(src):
            shutil.copy(src, proj)
    file = "rc_led_zone.kicad_pcb"
    pcb = os.path.join(proj, file)
    out = api.refill_board(proj, {"file": file})
    assert out["ok"] and out["fills_before"] >= 1 and out["fills_after"] >= 1
    assert out["kicad_cli_version"] and out["drc"]["violations"] == 0
    assert os.path.exists(common.backup_path(proj, pcb))
    once = open(pcb, encoding="utf-8").read()
    again = api.refill_board(proj, {"file": file})
    assert open(pcb, encoding="utf-8").read() == once   # idempotent
    assert again["fills_before"] == again["fills_after"]
    with pytest.raises(vc.CommandError, match="refill barrier"):
        vc.apply("pcb", pcb, proj, [{"op": "undo"}])
    # a normal edit after the barrier still works and can be undone
    vc.apply("pcb", pcb, proj, [{"op": "add-graphic", "kind": "line",
                                 "points": [[101, 116], [104, 116]],
                                 "layer": "Dwgs.User"}])
    vc.apply("pcb", pcb, proj, [{"op": "undo"}])
    with pytest.raises(vc.CommandError, match="refill barrier"):
        vc.apply("pcb", pcb, proj, [{"op": "undo"}])


def test_git_autocommit_skips_directories_inside_a_work_tree(tmp_path, tmp_path_factory):
    """A project inside an existing repo must not get a nested .git: that hides
    its files from the parent (seen when a sample was opened in the viewer)."""
    import pathlib
    import subprocess
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    inner = tmp_path / "proj"
    inner.mkdir()
    (inner / "x.txt").write_text("x", encoding="utf-8")
    ev.git_autocommit(str(inner))
    assert not (inner / ".git").exists()
    # a standalone folder is not turned into a repository behind the user's back
    solo = pathlib.Path(tempfile.mkdtemp(prefix="solo-git-"))
    (solo / "y.txt").write_text("y", encoding="utf-8")
    ev.git_autocommit(str(solo))
    assert not (solo / ".git").exists()
    # only a stored "yes" lets the snapshot loop create the repository
    __import__("view_git")._write_mode(str(solo), versions="no")
    ev.git_autocommit(str(solo))
    assert not (solo / ".git").exists()
    __import__("view_git")._write_mode(str(solo), versions="yes")
    ev.git_autocommit(str(solo))
    assert (solo / ".git").exists()


def _post(srv, path, payload, ctype="application/json", origin=None):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    headers = {"Content-Type": ctype}
    if origin:
        headers["Origin"] = origin
    conn.request("POST", path, body=json.dumps(payload).encode("utf-8"), headers=headers)
    res = conn.getresponse()
    return res.status, json.loads(res.read())


def test_settings_round_trip_and_key_secrecy(server, monkeypatch):
    status, _, body = get(server, "/api/v1/settings")
    assert status == 200
    assert json.loads(body)["key_set"] is False
    status, out = _post(server, "/api/v1/settings", {
        "backend": "agent", "model": "deepseek-chat",
        "base_url": "https://api.deepseek.com/v1", "key": "sk-live-abcdefgh1234"})
    assert status == 200 and out["key_set"] is True and out["key_hint"] == "…1234"
    assert "sk-live-abcdefgh1234" not in json.dumps(out)
    status, _, body = get(server, "/api/v1/settings")
    assert b"sk-live-abcdefgh1234" not in body          # never echoed back
    status, out = _post(server, "/api/v1/settings", {"model": "bad model!"})
    assert status == 422


def test_settings_web_access_round_trip_and_secrecy(server, monkeypatch):
    monkeypatch.setenv("NETLOOM_SEARCH_API_KEY", "env-search-ENVKEY99")
    status, _, body = get(server, "/api/v1/settings")
    assert status == 200 and json.loads(body)["web"]["enabled"] is True
    status, out = _post(server, "/api/v1/settings", {"web": {
        "search_provider": "brave", "search_key": "stored-search-STOREDKEY"}})
    assert status == 200 and out["web"]["search_provider"] == "brave"
    assert out["web"]["key_set"] and out["web"]["key_source"] == "env"
    status, _, body = get(server, "/api/v1/settings")
    for secret in ("stored-search-STOREDKEY", "env-search-ENVKEY99"):
        assert secret.encode() not in body and secret not in json.dumps(out)
    status, out = _post(server, "/api/v1/settings", {"web": {"search_provider": "bing"}})
    assert status == 422
    assert json.loads(get(server, "/api/v1/settings")[2])["web"]["search_provider"] == "brave"


def test_settings_writes_refuse_foreign_origins_and_non_json(server):
    status, out = _post(server, "/api/v1/settings", {"backend": "agent"},
                        origin="https://evil.example")
    assert status == 403 and out["ok"] is False
    status, out = _post(server, "/api/v1/settings", {"backend": "agent"}, ctype="text/plain")
    assert status == 403 and out["ok"] is False
    status, out = _post(server, "/api/v1/settings", {"backend": "agent"},
                        origin="http://127.0.0.1:9999")
    assert status == 200


def test_events_stream_agent_activity(server):
    """The SSE stream carries `activity` rows the agent publishes."""
    import activity
    conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
    conn.request("GET", "/api/v1/events")
    res = conn.getresponse()
    assert res.getheader("Content-Type") == "text/event-stream"
    # The handler takes its activity baseline after the headers and before
    # `hello`: publishing earlier folds the row into the baseline, so no
    # `activity` event follows (a flake under load). Wait for `hello` first.
    for _ in range(40):
        if res.fp.readline().decode("utf-8", "replace").startswith("event: hello"):
            break
    else:
        raise AssertionError("no hello event on the stream")
    activity.publish({"tool": "model.pcb.add-track", "label": "adding a track", "at": [1, 2]})
    seen = []
    for _ in range(40):
        line = res.fp.readline().decode("utf-8", "replace").strip()
        if line:
            seen.append(line)
        if any("adding a track" in s for s in seen):
            break
    assert any(s.startswith("event: activity") for s in seen)
    assert any("adding a track" in s for s in seen)
    conn.close()


def _stub_models(monkeypatch, answer):
    import agent_core
    seen = []

    class Resp:
        def read(self):
            return answer if isinstance(answer, bytes) else json.dumps(answer).encode()

        def close(self):
            pass

    def fake(req, timeout=None):
        seen.append(req.full_url)
        if isinstance(answer, Exception):
            raise answer
        return Resp()
    monkeypatch.setattr(agent_core, "_urlopen", fake)
    return seen


def test_models_endpoint_lists_the_ids(server, monkeypatch):
    seen = _stub_models(monkeypatch, {"object": "list",
                                      "data": [{"id": "qwen2.5-coder"}, {"id": "llama3"}]})
    status, _, body = get(server, "/api/v1/settings/models?provider=ollama")
    out = json.loads(body)
    assert status == 200 and out == {"ok": True, "reachable": True,
                                     "models": ["qwen2.5-coder", "llama3"]}
    assert seen == ["http://localhost:11434/v1/models"]
    get(server, "/api/v1/settings/models?provider=custom&base_url=http://127.0.0.1:8080/v1")
    assert seen[-1] == "http://127.0.0.1:8080/v1/models"


def test_models_endpoint_explains_unreachable_servers(server, monkeypatch):
    import urllib.error
    for answer in (urllib.error.URLError(ConnectionRefusedError(61, "Connection refused")),
                   TimeoutError("timed out"), b"<html>nope</html>", {"data": "x"}):
        _stub_models(monkeypatch, answer)
        status, _, body = get(server, "/api/v1/settings/models?provider=ollama")
        out = json.loads(body)
        assert status == 200 and out["ok"] is False and out["reachable"] is False
        assert "http://localhost:11434/v1" in out["error"] and "Ollama" in out["error"]
        for bad in ("Traceback", "Error", "errno", "Errno", "61"):
            assert bad not in out["error"]


def test_models_endpoint_only_contacts_loopback(server, monkeypatch):
    import urllib.parse
    seen = _stub_models(monkeypatch, {"data": []})
    for url in ("https://api.openai.com/v1", "http://192.168.1.5:11434/v1",
                "http://localhost.evil.com/v1", "http://[::2]:1/v1"):
        status, _, _ = get(server, "/api/v1/settings/models?provider=custom&base_url="
                           + urllib.parse.quote(url, safe=""))
        assert 400 <= status < 500, url
    assert seen == []
    status, _, _ = get(server, "/api/v1/settings/models?provider=openai")
    assert 400 <= status < 500 and seen == []


def test_preview_auto_connect_is_read_only_and_validates(server):
    shutil.copy(os.path.join(ROOT, "samples", "i2c_sensor", "i2c_sensor.kicad_sch"), server.proj)
    path = os.path.join(server.proj, "i2c_sensor.kicad_sch")
    before = open(path, "rb").read()
    files = sorted(os.listdir(server.proj))
    _, _, body = get(server, "/api/v1/sch?file=i2c_sensor.kicad_sch")
    uuids = [s["uuid"] for s in json.loads(body)["document"]["symbols"]]
    req = {"file": "i2c_sensor.kicad_sch", "uuids": uuids}
    status, first = post(server, "/api/v1/sch/preview-auto-connect", req)
    assert status == 200 and first["ok"]
    assert sorted(p["a"]["name"] for p in first["proposals"]) == ["GND", "SCL", "SDA", "VDD"]
    assert {p["kind"] for p in first["proposals"]} <= {"wire", "label", "power"}
    _, second = post(server, "/api/v1/sch/preview-auto-connect", req)
    assert [p["id"] for p in first["proposals"]] == [p["id"] for p in second["proposals"]]
    assert open(path, "rb").read() == before and sorted(os.listdir(server.proj)) == files
    for bad in ("x", [], None):
        status, out = post(server, "/api/v1/sch/preview-auto-connect",
                           {"file": "i2c_sensor.kicad_sch", "uuids": bad})
        assert status == 400 and out["ok"] is False


BUILD = b"npm --prefix web install && npm --prefix web run build"


def fake_build(server):
    with open(os.path.join(server.dist, "index.html"), "w") as fh:
        fh.write("<!doctype html><title>v6</title>")


def test_root_is_the_web_client_when_built(server):
    fake_build(server)
    os.makedirs(os.path.join(server.dist, "assets"), exist_ok=True)
    with open(os.path.join(server.dist, "assets", "root.js"), "w") as fh:
        fh.write("console.log('root')")
    for path in ("/", "/index.html", "/?view=sch", "/v6/"):
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
        conn.request("GET", path)
        res = conn.getresponse()
        body = res.read()
        # the page itself, with no redirect: the address stays as it was typed
        assert res.status == 200 and res.getheader("Location") is None and b"<title>v6</title>" in body, path
        conn.close()
    # the client's files are found below / and, for old links, below /v6/
    for path in ("/assets/root.js", "/v6/assets/root.js"):
        status, ctype, body = get(server, path)
        assert status == 200 and "javascript" in ctype and b"root" in body, path
    assert get(server, "/assets/missing.js")[0] == 404
    status, _, body = get(server, "/assets/../../secret.txt")
    assert b"TOP SECRET" not in body


def test_root_without_a_build_explains_how_to_build(server):
    for dist_state in ("empty", "gone"):
        if dist_state == "gone":
            shutil.rmtree(server.dist)
        for path in ("/", "/v6/"):
            status, ctype, body = get(server, path)
            assert status == 503 and "text/html" in ctype and BUILD in body, (dist_state, path)


def test_v5_and_legacy_are_still_served(server):
    for path in ("/v5/", "/v5"):
        status, _, body = get(server, path)
        assert status == 200 and b"old interface" in body.lower() and b'href="/"' in body, path
    status, _, body = get(server, "/legacy")
    assert status == 200 and b"<html" in body.lower()


def test_build_status_endpoint(server):
    status, _, body = get(server, "/api/v1/build")
    out = json.loads(body)
    assert status == 200 and out["missing"] is True and out["stale"] is False
    fake_build(server)
    out = json.loads(get(server, "/api/v1/build")[2])
    assert out["missing"] is False and out["stale"] is True            # no record yet
    assert "npm --prefix web run build" in out["message"]
    for key in ("recorded_commit", "recorded_hash", "current_commit", "current_hash"):
        assert key in out
    web_build.write_record(server.dist)
    out = json.loads(get(server, "/api/v1/build")[2])
    assert out["stale"] is False and out["recorded_hash"] == out["current_hash"]


def test_stale_build_is_logged_at_start_and_on_v6_index(server):
    lines = []
    server.viewer.log = lines.append
    fake_build(server)
    api.log_build_state(lines.append)
    assert len(lines) == 1 and "npm --prefix web run build" in lines[0]
    get(server, "/v6/")
    assert len(lines) == 2
    get(server, "/v6/assets/x.js")
    assert len(lines) == 2                              # only the index request
    web_build.write_record(server.dist)
    api.log_build_state(lines.append)
    get(server, "/v6/")
    assert len(lines) == 2                              # current build: silent


def _mask_of(*layers):
    body = "".join('(layer "%s" (type "Top Solder Mask")%s)' % (n, (" (color \"%s\")" % c) if c else "")
                   for n, c in layers)
    text = "(kicad_pcb (version 20240108) (setup (stackup %s)))" % body
    return api.board_mask_color(api.ks.parse(text))


def test_mask_color_names_and_custom_values():
    assert _mask_of(("F.Mask", "Black")) == "#000000"
    assert _mask_of(("F.Mask", "Blue"))[0] == "#" and _mask_of(("F.Mask", "Blue")) != "#000000"
    assert _mask_of(("F.Mask", "#AB12CDFF")) == "#ab12cd"
    assert _mask_of(("F.Mask", "#AB12CD")) == "#ab12cd"


def test_mask_color_falls_back_and_prefers_front():
    assert _mask_of(("B.Mask", "Red")) == _mask_of(("F.Mask", "Red")) is not None
    assert _mask_of(("F.Mask", "Black"), ("B.Mask", "Red")) == "#000000"
    assert _mask_of(("F.Mask", None), ("B.Mask", "Black")) == "#000000"
    assert _mask_of(("F.Mask", "Chartreuse")) is None
    assert _mask_of(("F.Mask", None)) is None
    assert api.board_mask_color(api.ks.parse("(kicad_pcb (version 1))")) is None
