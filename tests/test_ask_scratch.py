"""Ask mode writes nothing into the project: the derived output of run.render,
run.netlist and run.bom of a read-only execute_tool call goes to a scratch
folder that is removed after the call; edit mode keeps writing into the project.
"""
import hashlib
import json
import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core as ac  # noqa: E402
import view_common  # noqa: E402
import view_sim  # noqa: E402

HAVE_NGSPICE = bool(shutil.which("ngspice") or os.environ.get("NETLOOM_NGSPICE"))
HAVE_KICAD = bool(shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI"))
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


@pytest.fixture(autouse=True)
def scratch_base(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_SCRATCH", str(tmp_path / "scratch"))
    monkeypatch.delenv("NETLOOM_KEEP", raising=False)
    return tmp_path / "scratch"


@pytest.fixture
def proj(tmp_path):
    p = tmp_path / "proj"
    p.mkdir()
    (p / "demo.kicad_sch").write_text("(kicad_sch)\n")
    (p / "demo.kicad_pcb").write_text("(kicad_pcb)\n")
    return str(p)


def tree(root):
    """relative path -> content hash, everything outside .netloom/"""
    out = {}
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != ".netloom"]
        for name in files:
            path = os.path.join(base, name)
            with open(path, "rb") as fh:
                out[os.path.relpath(path, root)] = hashlib.sha256(fh.read()).hexdigest()
        for d in dirs:
            out[os.path.relpath(os.path.join(base, d), root) + "/"] = ""
    return out


class _Proc:
    def __init__(self, stdout=""):
        self.stdout = stdout


def stub_cmd(monkeypatch):
    """_run_cmd without kicad: writes the files each helper would write."""
    def run(cmd, timeout, what, project_dir=None):
        if what == "bom":
            out = cmd[cmd.index("-o") + 1]
            with open(out, "w") as fh:
                fh.write("Reference,Value\nR1,10k\nC1,100n\n")
        elif what == "netlist":
            out = cmd[cmd.index("--output") + 1]
            with open(out, "w") as fh:
                fh.write("* spice deck\nR1 a b 10k\n")
        elif what == "render":
            outdir = cmd[cmd.index("-o") + 1]
            png = os.path.join(outdir, "demo.png")
            with open(png, "wb") as fh:
                fh.write(PNG)
            return _Proc(json.dumps({"files": [{"path": png, "bytes": len(PNG)}]}))
        return _Proc()
    monkeypatch.setattr(ac, "_run_cmd", run)
    monkeypatch.setattr(ac, "_kicad_cli", lambda: "kicad-cli")   # absent on CI


def scratch_left(base):
    return os.path.isdir(base) and bool(os.listdir(base))


def test_bom_read_only_writes_no_bom_folder(proj, monkeypatch, scratch_base):
    stub_cmd(monkeypatch)
    out = ac.execute_tool(proj, "run.bom", {}, read_only=True)
    assert out["ok"] and out["count"] == 2 and out["rows"][0]["Reference"] == "R1"
    assert not os.path.exists(os.path.join(proj, "bom"))
    assert os.path.isabs(out["path"]) and not out["path"].startswith(proj)
    assert not scratch_left(scratch_base)


def test_netlist_read_only_writes_no_netlists_folder(proj, monkeypatch, scratch_base):
    stub_cmd(monkeypatch)
    out = ac.execute_tool(proj, "run.netlist", {}, read_only=True)
    assert out["ok"] and out["format"] == "spice" and out["bytes"] > 0
    assert "R1 a b 10k" in out["head"]
    assert not os.path.exists(os.path.join(proj, "netlists"))
    assert os.path.isabs(out["path"])
    assert not scratch_left(scratch_base)


def test_render_read_only_returns_inline_image(proj, monkeypatch, scratch_base):
    stub_cmd(monkeypatch)
    out = ac.execute_tool(proj, "run.render", {"target": "sch", "format": "png"},
                          read_only=True)
    assert out["ok"]
    image = view_common.image_of(out)
    assert image is not None and image[0] == PNG
    assert not os.path.exists(os.path.join(proj, "renders"))
    assert not scratch_left(scratch_base)


def test_render_read_only_without_image_keeps_the_result(proj, monkeypatch):
    def run(cmd, timeout, what, project_dir=None):
        svg = os.path.join(cmd[cmd.index("-o") + 1], "demo.svg")
        with open(svg, "w") as fh:
            fh.write("<svg/>")
        return _Proc(json.dumps({"files": [{"path": svg, "bytes": 6}]}))
    monkeypatch.setattr(ac, "_run_cmd", run)
    monkeypatch.setattr(ac, "_kicad_cli", lambda: "kicad-cli")
    import kicad_render
    monkeypatch.setattr(kicad_render, "rasterize", lambda svgs, outdir: ([], None))
    out = ac.execute_tool(proj, "run.render", {"target": "sch"}, read_only=True)
    assert out["ok"] and view_common.image_of(out) is None and out["note"]
    assert not os.path.exists(os.path.join(proj, "renders"))


def test_keep_env_keeps_the_scratch_folder(proj, monkeypatch, scratch_base):
    stub_cmd(monkeypatch)
    monkeypatch.setenv("NETLOOM_KEEP", "1")
    out = ac.execute_tool(proj, "run.bom", {}, read_only=True)
    assert os.path.isfile(out["path"])
    assert scratch_left(scratch_base)


def test_edit_mode_still_writes_into_the_project(proj, monkeypatch):
    stub_cmd(monkeypatch)
    bom = ac.execute_tool(proj, "run.bom", {})
    net = ac.execute_tool(proj, "run.netlist", {})
    ren = ac.execute_tool(proj, "run.render", {"target": "sch", "format": "png"})
    assert bom["path"] == os.path.join("bom", "demo.csv")
    assert net["path"] == os.path.join("netlists", "demo.cir")
    assert ren["files"][0]["path"] == os.path.join("renders", "demo", "sch", "demo.png")
    for rel in (bom["path"], net["path"], ren["files"][0]["path"]):
        assert os.path.isfile(os.path.join(proj, rel))
    assert view_common.image_of(ren) is None


def test_read_only_state_does_not_leak_into_the_next_call(proj, monkeypatch):
    stub_cmd(monkeypatch)
    ac.execute_tool(proj, "run.bom", {}, read_only=True)
    assert ac._READ_ONLY_SCRATCH.get() is None
    out = ac.execute_tool(proj, "run.bom", {})
    assert out["path"] == os.path.join("bom", "demo.csv")
    assert os.path.isfile(os.path.join(proj, "bom", "demo.csv"))


def test_scratch_is_removed_when_the_tool_fails(proj, monkeypatch, scratch_base):
    def boom(cmd, timeout, what, project_dir=None):
        raise ValueError("kicad failed")
    monkeypatch.setattr(ac, "_run_cmd", boom)
    out = ac.execute_tool(proj, "run.bom", {}, read_only=True)
    assert out["ok"] is False
    assert not scratch_left(scratch_base)
    assert ac._READ_ONLY_SCRATCH.get() is None


def test_tools_outside_ask_are_still_refused(proj):
    out = ac.execute_tool(proj, "design.batch", {}, read_only=True)
    assert out["ok"] is False and "read-only" in out["error"]


DECK = "rc\nV1 in 0 DC 1\nR1 in out 1k\nC1 out 0 100n\n.tran 1u 1m\n.end\n"


@pytest.mark.skipif(not HAVE_NGSPICE, reason="ngspice missing")
def test_run_spice_file_deck_writes_nothing_into_the_project(proj):
    with open(os.path.join(proj, "rc.cir"), "w") as fh:
        fh.write(DECK)
    before = tree(proj)
    out = ac.execute_tool(proj, "design.run-spice", {"file": "rc.cir"}, read_only=True)
    assert out.get("result_id")
    assert tree(proj) == before
    assert not os.path.exists(os.path.join(proj, "derived"))


@pytest.mark.skipif(not (HAVE_NGSPICE and HAVE_KICAD),
                    reason="ngspice / kicad-cli missing")
def test_run_spice_schematic_deck_writes_nothing_into_the_project(tmp_path):
    p = str(tmp_path / "sch")
    os.makedirs(p)
    made = view_sim.new_schematic(p, {"name": "rc", "template": "rc"})
    before = tree(p)
    out = ac.execute_tool(p, "design.run-spice",
                          {"file": made["file"], "analysis": "tran",
                           "step": "1u", "stop": "1m"}, read_only=True)
    assert out.get("result_id")
    assert tree(p) == before
    assert not os.path.exists(os.path.join(p, "derived"))
