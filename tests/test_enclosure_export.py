"""Enclosure export job (#576): POST /api/v1/assembly/enclosure/export and its job routes."""
import json
import os
import shutil
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import enclosure_cad  # noqa: E402
import view_export  # noqa: E402
from test_view_api_v1 import get, post, server  # noqa: E402,F401

FIXTURE = os.path.join(ROOT, "tests", "fixtures", "enclosure")
URL = "/api/v1/assembly/enclosure/export"
CTYPES = {"step": "model/step", "stl": "model/stl", "glb": "model/gltf-binary"}
BODY = {"file": "usb.assembly.json", "format": "stl"}


@pytest.fixture
def project(server):
    for name in ("usb.assembly.json", "usb.kicad_pcb"):
        shutil.copy(os.path.join(FIXTURE, name), server.proj)
    return server


@pytest.fixture
def fake_builder(monkeypatch):
    """A stand-in for build123d: available, writes a small file."""
    calls = []

    def write(plan, path, fmt):
        calls.append((plan, fmt))
        with open(path, "wb") as fh:
            fh.write(b"fake-" + fmt.encode())
        return path
    monkeypatch.setattr(enclosure_cad, "available", lambda: None)
    monkeypatch.setattr(enclosure_cad, "write", write)
    return calls


@pytest.fixture
def no_build123d(monkeypatch):
    monkeypatch.setitem(sys.modules, "build123d", None)


def wait(srv, jid):
    end = time.time() + 15
    while time.time() < end:
        _, _, body = get(srv, URL + "/" + jid)
        job = json.loads(body)["job"]
        if job["state"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("export did not finish")


@pytest.mark.parametrize("fmt", [None, "obj", ["stl"], 3, "STL", ""])
def test_other_formats_are_a_400(project, fake_builder, fmt):
    body = dict(BODY, format=fmt)
    status, out = post(project, URL, body)
    assert status == 400, out
    assert not fake_builder


def test_missing_format_is_a_400(project, fake_builder):
    status, _ = post(project, URL, {"file": "usb.assembly.json"})
    assert status == 400
    assert not fake_builder


def test_without_build123d_it_fails_at_once_and_makes_no_job(project, no_build123d):
    before = dict(view_export.JOBS)
    status, out = post(project, URL, BODY)
    assert status >= 400
    assert "build123d" in out["reason"] and "requirements-enclosure.txt" in out["reason"]
    assert view_export.JOBS == before
    status, plan = post(project, "/api/v1/assembly/enclosure", {"file": "usb.assembly.json"})
    assert status == 200 and plan["box"]


@pytest.mark.parametrize("fmt", ["step", "stl", "glb"])
def test_job_runs_and_downloads(project, fake_builder, fmt):
    status, out = post(project, URL, dict(BODY, format=fmt))
    assert status == 200 and out["ok"] is True
    job = wait(project, out["job"]["id"])
    assert job["state"] == "done", job
    assert job["download"] == URL + "/" + job["id"] + "/download"
    status, ctype, data = get(project, job["download"])
    assert status == 200 and ctype == CTYPES[fmt]
    assert data == b"fake-" + fmt.encode()
    assert job["filename"] == "usb-gehaeuse." + fmt
    plan, got = fake_builder[0]
    assert got == fmt and plan["box"] and "lid" in plan


def test_a_throwing_build_ends_as_failed(project, monkeypatch):
    def boom(plan, path, fmt):
        raise RuntimeError("OCCT fillet failed")
    monkeypatch.setattr(enclosure_cad, "available", lambda: None)
    monkeypatch.setattr(enclosure_cad, "write", boom)
    _, out = post(project, URL, BODY)
    job = wait(project, out["job"]["id"])
    assert job["state"] == "failed" and "OCCT fillet failed" in job["message"]
    assert get(project, URL + "/" + job["id"] + "/download")[0] == 409


def test_a_plan_field_missing_fails_the_job(project, monkeypatch):
    def lacking(plan, path, fmt):
        enclosure_cad.build({"box": {}})        # the real check names the missing field
    monkeypatch.setattr(enclosure_cad, "available", lambda: None)
    monkeypatch.setattr(enclosure_cad, "write", lacking)
    _, out = post(project, URL, BODY)
    job = wait(project, out["job"]["id"])
    assert job["state"] == "failed" and job["message"]


def test_an_unreadable_assembly_is_a_4xx_without_a_job(project, fake_builder):
    before = dict(view_export.JOBS)
    status, _ = post(project, URL, dict(BODY, file="missing.assembly.json"))
    assert 400 <= status < 500
    assert view_export.JOBS == before
    assert not fake_builder


def test_job_ids_stay_under_their_own_prefix(project, fake_builder):
    _, out = post(project, URL, BODY)
    jid = out["job"]["id"]
    wait(project, jid)
    assert get(project, "/api/v1/assembly/export/" + jid)[0] == 404
    assert get(project, "/api/v1/assembly/export/" + jid + "/download")[0] == 404
    view_export.JOBS["abc"] = dict(view_export.JOBS[jid], id="abc", kind="assembly",
                                   prefix=view_export.ASSEMBLY_PREFIX)
    try:
        assert get(project, URL + "/abc")[0] == 404
        assert get(project, "/api/v1/assembly/export/abc")[0] == 200
    finally:
        del view_export.JOBS["abc"]


def test_old_assembly_export_still_wants_step(project):
    status, _ = post(project, "/api/v1/assembly/export", {"file": "usb.assembly.json", "format": "stl"})
    assert status == 400


def test_real_stl_export(project):
    pytest.importorskip("build123d")
    _, out = post(project, URL, BODY)
    job = wait(project, out["job"]["id"])
    assert job["state"] == "done", job
    status, ctype, data = get(project, job["download"])
    assert status == 200 and ctype == "model/stl" and len(data) > 84


def test_the_job_builds_the_plan_of_the_plan_endpoint(project, fake_builder):
    _, out = post(project, URL, BODY)
    wait(project, out["job"]["id"])
    _, plan = post(project, "/api/v1/assembly/enclosure", {"file": "usb.assembly.json"})
    assert fake_builder[0][0] == plan
