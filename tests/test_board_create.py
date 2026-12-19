"""Create <project>.kicad_pcb from the schematic of a project that has no board.

The create runs the existing Update PCB from Schematic on an empty board made
from the project_new template; it is one undoable entry on the ledger.
"""

import http.client
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
from functools import partial
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import board_sync  # noqa: E402
import netloom as ev  # noqa: E402
import pcb_model  # noqa: E402
import project_new  # noqa: E402
import view_commands as vc  # noqa: E402
from netloomcore import footprints  # noqa: E402

CLI = os.environ.get("NETLOOM_KICAD_CLI") or shutil.which("kicad-cli")
needs_cli = pytest.mark.skipif(not CLI, reason="kicad-cli missing")
needs_libs = pytest.mark.skipif(not footprints.system_dir(), reason="KiCad footprint libraries missing")
SAMPLE = os.path.join(ROOT, "samples", "rc_led")


_BASE = {}


@pytest.fixture(autouse=True)
def _tmp_base(tmp_path):
    """Helpers that are not fixtures create their folders under the test's tmp_path."""
    _BASE["dir"] = str(tmp_path)
    yield
    _BASE.clear()


def _mkdtemp(prefix="tmp"):
    return tempfile.mkdtemp(prefix=prefix, dir=_BASE["dir"])


def make_project(with_board=False):
    d = _mkdtemp("create-")
    for name in os.listdir(SAMPLE):
        if name.endswith(".kicad_pcb") and not with_board:
            continue
        src = os.path.join(SAMPLE, name)
        if os.path.isfile(src):
            shutil.copy(src, d)
    return d


@pytest.fixture()
def server(monkeypatch, tmp_path):
    proj = make_project()
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH",
                       os.path.join(tempfile.mkdtemp(prefix="api-settings-", dir=str(tmp_path)), "settings.json"))
    srv = ev.http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(ev.Handler, directory=proj, viewer=SimpleNamespace(project_dir=proj)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield SimpleNamespace(port=srv.server_address[1], proj=proj)
    srv.shutdown()


def post(srv, path, body):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=60)
    conn.request("POST", path, body=json.dumps(body), headers={"Content-Type": "application/json"})
    res = conn.getresponse()
    return res.status, json.loads(res.read())


def get_json(srv, path):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=30)
    conn.request("GET", path)
    res = conn.getresponse()
    return res.status, json.loads(res.read())


def read(path):
    with open(path, "rb") as fh:
        return fh.read()


def listing(proj):
    """The folder's files; kicad-cli's own .kicad_prl (written by every netlist export) aside."""
    return sorted(n for n in os.listdir(proj) if not n.endswith(".kicad_prl"))


def board_files(proj):
    return [n for n in os.listdir(proj) if ".kicad_pcb" in n]


@needs_libs
def test_preview_names_the_target_and_writes_nothing(server):
    before = listing(server.proj)
    status, out = post(server, "/api/v1/pcb/create-preview", {})
    assert status == 200, out
    assert out["target"] == "rc_led.kicad_pcb"
    assert {c["ref"] for c in out["changes"] if c["kind"] == "add"} >= {"R1", "D1"}
    assert out["nets"] and out["skipped"] == []
    assert listing(server.proj) == before


@needs_cli
def test_preview_reports_symbols_without_a_usable_footprint(server):
    sch = os.path.join(server.proj, "rc_led.kicad_sch")
    text = read(sch).decode()
    assert '"Resistor_SMD:R_0805_2012Metric"' in text
    with open(sch, "w", encoding="utf-8") as fh:
        fh.write(text.replace('"Resistor_SMD:R_0805_2012Metric"', '""', 1)
                 .replace('"LED_SMD:LED_0805_2012Metric"', '"Nope:Missing_Footprint"', 1))
    status, out = post(server, "/api/v1/pcb/create-preview", {})
    assert status == 200, out
    reasons = {s["ref"]: s["reason"] for s in out["skipped"]}
    assert reasons and all(r for r in reasons.values())
    assert any("no footprint" in r for r in reasons.values())
    assert any("not found" in r for r in reasons.values()) or len(reasons) == 1


@needs_libs
def test_create_matches_update_on_the_template_board(server):
    status, out = post(server, "/api/v1/pcb/create", {"actor": "you"})
    assert status == 200, out
    made = os.path.join(server.proj, "rc_led.kicad_pcb")
    assert out["target"] == "rc_led.kicad_pcb" and os.path.isfile(made)
    # the same sync on an empty template board, run the usual way
    other = make_project()
    ref = os.path.join(other, "rc_led.kicad_pcb")
    with open(ref, "w", encoding="utf-8") as fh:
        fh.write(project_new.PCB)
    res = vc.apply("pcb", ref, other, [{"op": "update-from-schematic"}])[0]

    def parts(path):
        m = pcb_model.PcbModel.load(path)
        fps = sorted((m._fp_ref(f), f[1].text) for f in m.tree[1:] if getattr(f, "head", "") == "footprint")
        nets = sorted(str(n) for n in m.tree[1:] if getattr(n, "head", "") == "net")
        return fps, nets
    assert parts(made)[0] == parts(ref)[0] and parts(made)[0]
    assert sorted(c["ref"] for c in out["changes"] if c["kind"] == "add") == \
        sorted(c["ref"] for c in res["changes"] if c["kind"] == "add")
    assert board_files(server.proj) == ["rc_led.kicad_pcb"]          # no temp file left


@needs_libs
def test_create_lists_the_board_and_one_undo_entry_round_trips(server):
    status, info = get_json(server, "/api/v1/project")
    assert "rc_led.kicad_pcb" not in [f["path"] for f in info["files"]]
    status, out = post(server, "/api/v1/pcb/create", {"actor": "you"})
    assert status == 200, out
    made = os.path.join(server.proj, "rc_led.kicad_pcb")
    content = read(made)
    status, info = get_json(server, "/api/v1/project")
    assert "rc_led.kicad_pcb" in [f["path"] for f in info["files"]]
    # one ledger entry
    import edit_session
    entries = edit_session.read_ledger(edit_session.ledger_path(server.proj))
    assert len(entries) == 1 and entries[0]["op"] == "create-board"
    # undo: pre-creation state
    status, res = post(server, "/api/v1/pcb/commands",
                       {"file": "rc_led.kicad_pcb", "commands": [{"op": "undo"}]})
    assert status == 200, res
    assert not os.path.exists(made) and board_files(server.proj) == []
    status, info = get_json(server, "/api/v1/project")
    assert "rc_led.kicad_pcb" not in [f["path"] for f in info["files"]]
    # redo: same content
    status, res = post(server, "/api/v1/pcb/commands",
                       {"file": "rc_led.kicad_pcb", "commands": [{"op": "redo"}]})
    assert status == 200, res
    assert read(made) == content


@needs_libs
def test_created_board_has_a_user_version_in_the_history(server):
    post(server, "/api/v1/pcb/create", {"actor": "you"})
    status, out = get_json(server, "/api/v1/history?file=rc_led.kicad_pcb")
    assert status == 200 and out["versions"], out
    assert out["versions"][0]["author"] == "user"


@needs_libs
def test_create_refuses_an_existing_board_untouched(server):
    made = os.path.join(server.proj, "rc_led.kicad_pcb")
    with open(made, "wb") as fh:
        fh.write(b"(kicad_pcb (version 1))\n")
    for path in ("/api/v1/pcb/create", "/api/v1/pcb/create-preview"):
        status, out = post(server, path, {})
        assert status == 409 and "already exists" in out["reason"]
    assert read(made) == b"(kicad_pcb (version 1))\n"


@needs_libs
@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores directory modes")
def test_read_only_folder_gives_a_readable_error_and_leaves_nothing(server):
    os.chmod(server.proj, stat.S_IRUSR | stat.S_IXUSR)
    try:
        status, out = post(server, "/api/v1/pcb/create", {})
        assert status in (400, 403, 500) and out["reason"] and "Traceback" not in out["reason"]
        assert board_files(server.proj) == []
    finally:
        os.chmod(server.proj, stat.S_IRWXU)
    assert board_files(server.proj) == []


@needs_cli
@needs_libs
def test_created_board_is_in_schematic_parity(server, tmp_path):
    status, out = post(server, "/api/v1/pcb/create", {})
    assert status == 200, out
    drc = str(tmp_path / "drc.json")
    run = subprocess.run([CLI, "pcb", "drc", "--schematic-parity", "--format", "json", "-o", drc,
                          os.path.join(server.proj, "rc_led.kicad_pcb")],
                         capture_output=True, text=True, check=False)
    assert os.path.isfile(drc), run.stderr
    with open(drc, encoding="utf-8") as fh:
        report = json.load(fh)
    missing = [v for v in report.get("schematic_parity", []) if v["type"] == "missing_footprint"]
    assert missing == []


@needs_cli
def test_other_boards_are_left_to_the_update(server):
    shutil.copy(os.path.join(SAMPLE, "rc_led.kicad_pcb"), server.proj)
    status, out = post(server, "/api/v1/pcb/sync-preview", {"file": "rc_led.kicad_pcb"})
    assert status == 200 and out["changes"]


@needs_cli
def test_build_new_board_is_pure():
    d = make_project()
    sch = os.path.join(d, "rc_led.kicad_sch")
    before = listing(d)
    built = board_sync.build_new_board(sch, d)
    assert built["text"].startswith("(kicad_pcb")
    assert listing(d) == before
