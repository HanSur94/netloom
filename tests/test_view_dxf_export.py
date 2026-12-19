"""DXF export through the real kicad-cli, read back with dxf_outline."""
import os
import shutil
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ezdxf = pytest.importorskip("ezdxf")
import view_api_v1 as api  # noqa: E402
import view_export  # noqa: E402

if not api.find_tool("kicad_cli"):
    pytest.skip("kicad-cli not installed", allow_module_level=True)
import dxf_outline  # noqa: E402


def export(tmp_path, monkeypatch, **extra):
    proj = tmp_path / "proj"
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), proj)
    monkeypatch.setattr(view_export, "EXPORT_DIR", str(tmp_path / "exports"))
    monkeypatch.setattr(view_export, "JOBS", {})
    body = dict({"file": "rc_led.kicad_pcb", "format": "dxf"}, **extra)
    jid = view_export.start_render(str(proj), body)["job"]["id"]
    end = time.time() + 60
    while view_export.status(jid, "render")["job"]["state"] == "running" and time.time() < end:
        time.sleep(0.1)
    job = view_export.status(jid, "render")["job"]
    assert job["state"] == "done", job
    data, _, name = view_export.download(jid, "render")
    out = tmp_path / name
    out.write_bytes(data)
    return str(out), name


def circles(path):
    return len(ezdxf.readfile(path).modelspace().query("CIRCLE"))


def test_edge_cuts_outline_is_30_by_18_mm(tmp_path, monkeypatch):
    path, name = export(tmp_path, monkeypatch)
    assert name == "rc_led.dxf"
    plan = dxf_outline.plan_outline(path, "Edge.Cuts")
    assert round(plan["width_mm"], 1) == 30.0 and round(plan["height_mm"], 1) == 18.0
    assert circles(path) == 0


def test_drill_holes_are_circles_only_when_asked(tmp_path, monkeypatch):
    on, _ = export(tmp_path, monkeypatch, drill_holes=True)
    assert circles(on) > 0
