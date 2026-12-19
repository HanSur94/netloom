"""Every ASK_TOOLS call leaves the project unchanged outside .netloom/, through
agent_core.execute_tool(read_only=True) and through mcp_server.build(read_only=True)
(what `mcp_server.py --read-only` serves). A tool added to ASK_TOOLS needs
arguments in ASK_ARGS, or the test fails.
"""
import asyncio
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core as ac  # noqa: E402

HAVE_KICAD = bool(shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI"))
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
DECK = "rc\nV1 in 0 DC 1\nR1 in out 1k\nC1 out 0 100n\n.tran 1u 1m\n.end\n"

# plausible arguments per ask tool; a missing name fails test_every_ask_tool_has_arguments
ASK_ARGS = {
    "design.assembly": {},
    "design.board-setup": {},
    "calc.trace-width": {"current_a": 2},
    "calc.impedance": {"type": "microstrip", "width_mm": 0.3, "height_mm": 0.2, "er": 4.3},
    "calc.via-current": {"drill_mm": 0.3},
    "design.comments": {},
    "design.read-example": {"name": "rc_led"},
    "design.run-firmware": {"file": "fw.ino"},
    "design.run-spice": {"file": "rc.cir"},
    "design.search-footprints": {"query": "0603"},
    "design.search-parts": {"query": "resistor 10k"},
    "doc.read": {"file": "notes.md"},
    "doc.search": {"query": "notes"},
    "doc.view-image": {"file": "pic.png"},
    "model.list-items": {},
    "parts.datasheet": {"query": "NE555"},
    "parts.show-datasheet": {"query": "NE555"},
    "run.bom": {},
    "run.kicad_drc": {},
    "run.kicad_erc": {},
    "run.netlist": {},
    "run.render": {"target": "sch", "format": "png"},
    "view.3d": {},
    "view.current": {},
    "view.pcb": {},
    "view.schematic": {},
    "web.fetch": {"url": "https://example.com/"},
    "web.search": {"query": "ne555 datasheet"},
}


def tree(root):
    """relative path -> content hash (dirs -> ""), everything outside .netloom/"""
    out = {}
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d != ".netloom")
        for name in files:
            path = os.path.join(base, name)
            with open(path, "rb") as fh:
                out[os.path.relpath(path, root)] = hashlib.sha256(fh.read()).hexdigest()
        for d in dirs:
            out[os.path.relpath(os.path.join(base, d), root) + "/"] = ""
    return out


class _Proc:
    returncode = 0

    def __init__(self, stdout=""):
        self.stdout = stdout
        self.stderr = ""


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_SCRATCH", str(tmp_path / "scratch"))
    monkeypatch.delenv("NETLOOM_KEEP", raising=False)

    if not HAVE_KICAD:      # stub kicad-cli only where it is not installed
        def run(cmd, timeout, what, project_dir=None):     # kicad-cli stand-in, as in test_ask_scratch
            if what == "bom":
                with open(cmd[cmd.index("-o") + 1], "w") as fh:
                    fh.write("Reference,Value\nR1,10k\n")
            elif what == "netlist":
                with open(cmd[cmd.index("--output") + 1], "w") as fh:
                    fh.write("* spice deck\nR1 a b 10k\n")
            elif what == "render":
                png = os.path.join(cmd[cmd.index("-o") + 1], "demo.png")
                with open(png, "wb") as fh:
                    fh.write(PNG)
                return _Proc(json.dumps({"files": [{"path": png, "bytes": len(PNG)}]}))
            return _Proc()
        monkeypatch.setattr(ac, "_run_cmd", run)
        monkeypatch.setattr(ac, "_kicad_cli", lambda: "kicad-cli")

        def fake_kicad(argv, **kwargs):     # stands in for kicad-cli, and like the real one
            # rewrites <name>.kicad_prl in the directory it runs in, so a check that
            # runs on the project itself shows up as a changed tree
            cwd = kwargs.get("cwd") or "."
            with open(os.path.join(cwd, "demo.kicad_prl"), "w") as fh:
                fh.write("prl %s\n" % os.getpid())
            return _Proc(json.dumps({"violations": [], "unconnected_items": []}))

        class _Subprocess:
            def __getattr__(self, attr):
                return getattr(subprocess, attr)

            @staticmethod
            def run(argv, **kwargs):
                return fake_kicad(argv, **kwargs)
        monkeypatch.setattr(ac, "subprocess", _Subprocess())

    def no_network(*a, **k):
        raise OSError("network is stubbed out in tests")
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)


@pytest.fixture
def proj(tmp_path):
    p = tmp_path / "proj"
    p.mkdir()
    (p / "demo.kicad_sch").write_text("(kicad_sch)\n")
    (p / "demo.kicad_pcb").write_text("(kicad_pcb)\n")
    (p / "rc.cir").write_text(DECK)
    (p / "fw.ino").write_text("void setup(){}\nvoid loop(){}\n")
    (p / "notes.md").write_text("# notes\nrc filter\n")
    (p / "pic.png").write_bytes(PNG)
    return str(p)


def test_every_ask_tool_has_arguments():
    assert set(ac.ASK_TOOLS) <= set(ASK_ARGS), \
        "ASK_TOOLS without test arguments: %s" % sorted(set(ac.ASK_TOOLS) - set(ASK_ARGS))
    assert set(ASK_ARGS) <= set(ac.ASK_TOOLS), \
        "stale test arguments: %s" % sorted(set(ASK_ARGS) - set(ac.ASK_TOOLS))


def test_ask_tools_leave_the_tree_unchanged(proj):
    before = tree(proj)
    assert any(k.endswith(".kicad_sch") for k in before)
    for name in ac.ASK_TOOLS:
        assert name in ASK_ARGS, "no test arguments for ask tool %s" % name
        out = ac.execute_tool(proj, name, dict(ASK_ARGS[name]), read_only=True)
        assert isinstance(out, dict), name
        after = tree(proj)
        assert after == before, "%s changed the project: %s" % (
            name, sorted(set(after.items()) ^ set(before.items())))


def test_tree_snapshot_detects_a_write(proj):
    before = tree(proj)
    with open(os.path.join(proj, "demo.kicad_sch"), "a") as fh:
        fh.write(" ")
    assert tree(proj) != before
    before = tree(proj)
    os.makedirs(os.path.join(proj, "renders"))
    assert tree(proj) != before
    before = tree(proj)
    os.makedirs(os.path.join(proj, ".netloom"))
    assert tree(proj) == before


def test_mcp_read_only_server_leaves_the_tree_unchanged(proj):
    pytest.importorskip("fastmcp")
    import mcp_server
    from fastmcp import Client

    srv = mcp_server.build(proj, read_only=True)

    async def run():
        async with Client(srv) as client:
            listed = {t.name for t in await client.list_tools()}
            for name in ac.ASK_TOOLS:
                assert name in ASK_ARGS, "no test arguments for ask tool %s" % name
                if name not in listed:      # e.g. web tools are offered only with Web access
                    continue
                before = tree(proj)
                try:
                    await client.call_tool(name, dict(ASK_ARGS[name]), raise_on_error=False)
                except Exception:
                    pass                    # a tool error is fine; a write is not
                assert tree(proj) == before, "%s changed the project" % name
            return listed
    listed = asyncio.run(run())
    assert {"run.bom", "run.netlist", "run.render"} <= listed
