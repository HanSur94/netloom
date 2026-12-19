"""Design writes of the in-app agent are registered, not guessed."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import view_api_v1  # noqa: E402


def _write(path, text):
    with open(path, "w") as fh:
        fh.write(text)


def test_registered_agent_write_names_agent_and_thread(tmp_path):
    root = str(tmp_path)
    path = os.path.join(root, "t1a.kicad_sch")
    _write(path, "a")
    view_api_v1.write_as_agent("t1a.kicad_sch", path, lambda: _write(path, "bb"), thread="th-1")
    key = view_api_v1._stat_key(path)
    got = view_api_v1.change_actor(root, "t1a.kicad_sch", key)
    assert got["actor"] == "agent" and got["thread"] == "th-1"
    assert view_api_v1.change_actor(root, "t1a.kicad_sch", "other-key")["actor"] == "external"


def test_agent_write_without_thread_has_no_thread_field(tmp_path):
    root = str(tmp_path)
    path = os.path.join(root, "t1b.kicad_pcb")
    view_api_v1.write_as_agent("t1b.kicad_pcb", path, lambda: _write(path, "x"))
    assert "thread" not in view_api_v1._WRITERS["t1b.kicad_pcb"]
    got = view_api_v1.change_actor(root, "t1b.kicad_pcb", view_api_v1._stat_key(path))
    assert got["actor"] == "agent" and "thread" not in got


def test_api_writer_keeps_its_actor_and_client(tmp_path):
    root = str(tmp_path)
    path = os.path.join(root, "t1c.kicad_sch")
    view_api_v1.write_attributed("t1c.kicad_sch", path, {"actor": "bob", "client": "tab1"},
                                 lambda: _write(path, "x"))
    got = view_api_v1.change_actor(root, "t1c.kicad_sch", view_api_v1._stat_key(path))
    assert got == {"actor": "bob", "client": "tab1"}


# ---- T2: every in-app agent design write is registered ---------------------- #

import shutil  # noqa: E402

import pytest  # noqa: E402

import agent_core as ac  # noqa: E402
import edit_session  # noqa: E402
import netloom as ev  # noqa: E402
from netloomcore import library  # noqa: E402

needs_libs = pytest.mark.skipif(library.find_symbol("Device:R") is None,
                                reason="KiCad symbol libraries not installed")
HAVE_CLI = bool(shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI") or os.path.isfile(
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"))
needs_cli = pytest.mark.skipif(not HAVE_CLI, reason="kicad-cli missing")

SCH = "rc_led.kicad_sch"
PCB = "rc_led.kicad_pcb"
R1 = "8aec24ce-166b-56bd-b0f7-01f51b80fd87"
AGENT = {"actor": "agent", "thread": "th-9"}


@pytest.fixture
def proj(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    folder = str(tmp_path / "proj")
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), folder)
    view_api_v1._WRITERS.clear()
    yield folder
    view_api_v1._WRITERS.clear()


def actor(proj, rel):
    return view_api_v1.change_actor(
        proj, rel, view_api_v1._stat_key(os.path.join(proj, rel)))


def run(proj, name, args, mode="review", thread="th-9"):
    with edit_session.turn_context(thread, "m1"):
        return ac.execute_tool(proj, name, args, apply_mode=mode)


@needs_libs
def test_place_symbol_is_the_agents(proj):
    out = run(proj, "design.place-symbol", {"lib_id": "Device:R", "at": [100, 100]}, "small")
    assert out["ok"], out
    assert actor(proj, SCH) == AGENT


@pytest.mark.parametrize("mode", ["all", "small"])
def test_model_edit_is_the_agents(proj, mode):
    out = run(proj, "model.sch.move-items", {"ids": [R1], "dx": 2.54, "dy": 0}, mode)
    assert out["applied"] is True, out
    assert actor(proj, SCH) == AGENT


@pytest.mark.parametrize("name,args", [
    ("design.autoplace", {}),
    ("design.update-pcb", {}),
])
@needs_cli
def test_board_writes_are_the_agents(proj, name, args):
    out = run(proj, name, args, "all")
    assert out.get("ok"), out
    assert actor(proj, PCB) == AGENT


def test_new_files_registers_created_files(proj):
    empty = os.path.join(os.path.dirname(proj), "empty")
    os.mkdir(empty)
    out = run(empty, "design.new-files", {}, "small")
    assert out["ok"] and out["created"], out
    names = [n for n in os.listdir(empty) if n.endswith((".kicad_sch", ".kicad_pcb"))]
    assert names
    for name in names:
        assert actor(empty, name) == AGENT


def stage(proj, op, **args):
    req = ev.model_edit_request({"kind": "sch", "file": SCH, "op": op, "args": args})
    with edit_session.turn_context("th-ghost", "deadbeef"):
        return ev.ghost_add(proj, req, ev.model_edit_preview(proj, req),
                            destructive=False, reason=op)


def test_ghost_resolve_registers_proposing_thread(proj):
    g = stage(proj, "move-items", ids=[R1], dx=2.54, dy=0)
    assert edit_session.current_turn() is None            # a user click
    assert ev.ghost_resolve(proj, g["id"], "apply")[1] is None
    assert actor(proj, SCH) == {"actor": "agent", "thread": "th-ghost"}


def test_ghost_batch_registers_proposing_thread(proj):
    g = stage(proj, "move-items", ids=[R1], dx=2.54, dy=0)
    rep, err = ev.ghost_batch(proj, "apply")
    assert err is None and rep["applied"] == [g["id"]]
    assert actor(proj, SCH) == {"actor": "agent", "thread": "th-ghost"}
