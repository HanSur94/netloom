"""Fabrication jobs: steps, files, ZIP, audit rows, failures and the download guards.

Offline: the step runners (DRC included) are replaced (success path uses the real
translate and audit code on hand-written fab inputs); one test runs the whole
job through kicad-cli when it is installed."""

import io
import os
import shutil
import sys
import tempfile
import time
import zipfile

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, HERE)

import view_api_v1 as api  # noqa: E402
import view_fab as vf  # noqa: E402
from test_agent_new_project import needs_cli  # noqa: E402

PCB = "rc_led.kicad_pcb"
BOM = ("Reference,Value,Footprint,Quantity,LCSC\n"
       '"C1,C2",100n,Capacitor_SMD:C_0805_2012Metric,2,C49678\n'
       "R1,1k,Resistor_SMD:R_0805_2012Metric,1,\n"
       "U1,NE555,Package_SO:SOIC-8_3.9x4.9mm_P1.27mm,1,C7593\n"
       "U2,LM1117,Package_TO_SOT_SMD:SOT-223-3_TabPin2,1,\n"
       "J1,USB-C,Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12,1,C165948\n")
POS = ("Ref,Val,Package,PosX,PosY,Rot,Side\n"
       "C1,100n,C_0805,10,10,0,top\nC2,100n,C_0805,12,10,0,top\nR1,1k,R_0805,14,10,90,top\n"
       "U1,NE555,SOIC-8,20,20,0,top\nU2,LM1117,SOT-223,30,20,90,top\n"
       "J1,USB-C,USB_C,5,5,0,top\nTP9,test,TP,1,1,0,top\n")


def drc_result(ran=True, unrouted=0, errors=0, warnings=0, reason=""):
    """A DRC runner that reports a fixed result."""
    def stub(job):
        job["drc"] = {"ran": ran, "unrouted": unrouted, "errors": errors,
                      "warnings": warnings, "reason": reason}
    return stub


@pytest.fixture
def proj(monkeypatch, tmp_path):
    root = os.path.realpath(str(tmp_path / "proj"))
    os.makedirs(root)
    for name in ("rc_led.kicad_pcb", "rc_led.kicad_sch", "rc_led.kicad_pro"):
        shutil.copy(os.path.join(ROOT, "samples", "rc_led", name), root)
    monkeypatch.setattr(vf, "FAB_DIR", str(tmp_path / "fab"))
    monkeypatch.setattr(vf, "enrich", lambda code: {"lcsc": code, "basic": code == "C49678"})
    monkeypatch.setitem(vf.RUNNERS, "drc", drc_result())
    vf.JOBS.clear()
    yield root
    vf.JOBS.clear()
    shutil.rmtree(root, ignore_errors=True)


def fake_fab(job):
    """What kicad_fab + kicad_bom leave behind, written by hand."""
    for sub, names in (("gerbers", ("b-F_Cu.gtl", "b-Edge_Cuts.gm1", "b-job.gbrjob")),
                       ("drill", ("b.drl",))):
        os.makedirs(os.path.join(job["out"], sub))
        for name in names:
            with open(os.path.join(job["out"], sub, name), "w") as fh:
                fh.write("G04 %s*\n" % name)
    with open(os.path.join(job["work"], "bom.csv"), "w") as fh:
        fh.write(BOM)
    with open(os.path.join(job["work"], "pos.csv"), "w") as fh:
        fh.write(POS)
    job["dnp"] = [{"designators": ["R9"], "value": "0R", "footprint": "Resistor_SMD:R_0805_2012Metric"}]


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setitem(vf.RUNNERS, "kicad_fab", fake_fab)


def run(proj, **body):
    out = vf.start(proj, dict({"house": "jlcpcb"}, **body))
    return vf.wait(out["job"]["id"])


def refused(fn, *args):
    with pytest.raises(api.ApiError) as exc:
        fn(*args)
    return exc.value


# ---- start ----------------------------------------------------------------------- #

def test_start_returns_at_once_with_the_three_steps(proj, offline):
    out = vf.start(proj, {"house": "jlcpcb"})
    job = out["job"]
    assert job["state"] in ("running", "done") and job["house"] == "jlcpcb" and job["file"] == PCB
    assert [s["name"] for s in job["steps"]] == ["drc", "kicad_fab", "translate_bom_pnp", "jlcpcb_audit"]
    assert vf.wait(job["id"])["state"] == "done"


@pytest.mark.parametrize("house", ["acme", "", None, 5])
def test_an_unknown_house_is_refused_and_no_job_is_created(proj, house):
    err = refused(vf.start, proj, {"house": house})
    assert err.code == 400 and "jlcpcb" in err.reason and vf.JOBS == {}


def test_a_missing_board_and_an_unknown_job_are_404(proj):
    assert refused(vf.start, proj, {"house": "jlcpcb", "file": "no.kicad_pcb"}).code == 404
    assert refused(vf.status, "nope").code == 404
    assert refused(vf.zip_bytes, "nope").code == 404


def test_a_second_start_while_one_runs_returns_the_running_job(proj, monkeypatch):
    import threading
    gate = threading.Event()

    def slow(job):
        gate.wait(20)
        fake_fab(job)
    monkeypatch.setitem(vf.RUNNERS, "kicad_fab", slow)
    first = vf.start(proj, {"house": "jlcpcb"})
    for _ in range(500):                        # the DRC step goes first
        state = vf.status(first["job"]["id"])["job"]
        if state["current"] == "kicad_fab":
            break
        time.sleep(0.01)
    assert state["state"] == "running" and state["current"] == "kicad_fab"
    assert state["steps"][1]["state"] == "running" and state["steps"][2]["state"] == "pending"
    again = vf.start(proj, {"house": "jlcpcb"})
    assert again["job"]["id"] == first["job"]["id"] and again["already_running"] is True
    assert len(vf.JOBS) == 1
    gate.set()
    assert vf.wait(first["job"]["id"])["state"] == "done"
    assert vf.start(proj, {"house": "jlcpcb"})["job"]["id"] != first["job"]["id"]


# ---- PCBWay and NextPCB ------------------------------------------------------------ #

MPN_BOM = ("Reference,Value,Footprint,Quantity,LCSC,MPN,Manufacturer\n"
           '"C1,C2",100n,Capacitor_SMD:C_0805_2012Metric,2,C49678,CL21B104,Samsung\n'
           "R1,1k,Resistor_SMD:R_0805_2012Metric,1,,,\n"
           "J1,USB-C,Connector_USB:USB_C_Receptacle,1,C165948,TYPE-C-31,HRO\n")


def fake_fab_mpn(job):
    fake_fab(job)
    with open(os.path.join(job["work"], "bom.csv"), "w") as fh:
        fh.write(MPN_BOM)


def read(job_id, name):
    return vf.download(job_id, name)[0].decode("utf-8-sig")


@pytest.mark.parametrize("house,files,writer", [
    ("pcbway", ["PCBWay_bom.csv", "PCBWay_positions.csv"], "pcbway"),
    ("nextpcb", ["BOM-rc_led.csv", "CPL-rc_led.csv"], "nextpcb")])
def test_a_new_house_runs_its_own_steps_and_lists_its_files(proj, monkeypatch, house, files, writer):
    monkeypatch.setitem(vf.RUNNERS, "kicad_fab", fake_fab_mpn)
    job = run(proj, house=house)
    assert job["state"] == "done" and job["house"] == house
    assert [s["name"] for s in job["steps"]] == ["drc", "kicad_fab", writer]
    names = {f["name"] for f in job["files"]}
    assert set(files) <= names and "bom.csv" not in names and "cpl.csv" not in names
    with zipfile.ZipFile(io.BytesIO(vf.zip_bytes(job["id"])[0])) as zf:
        assert set(files) <= set(zf.namelist())


def test_pcbway_job_carries_mpn_and_mount_type_and_warns_about_missing_mpn(proj, monkeypatch):
    monkeypatch.setitem(vf.RUNNERS, "kicad_fab", fake_fab_mpn)
    job = run(proj, house="pcbway")
    bom = read(job["id"], "PCBWay_bom.csv")
    assert "CL21B104" in bom and "TYPE-C-31" in bom
    assert any("1 part" in w and "MPN" in w for w in job["warnings"])


def test_no_warning_when_every_part_has_an_mpn(proj, monkeypatch):
    def full(job):
        fake_fab(job)
        with open(os.path.join(job["work"], "bom.csv"), "w") as fh:
            fh.write(MPN_BOM.replace("R1,1k,Resistor_SMD:R_0805_2012Metric,1,,,", "R1,1k,R,1,,RC0805,Yageo"))
    monkeypatch.setitem(vf.RUNNERS, "kicad_fab", full)
    assert run(proj, house="nextpcb")["warnings"] == []


def test_the_mount_map_comes_from_the_boards_footprint_attributes(proj):
    mount = vf._mount_map(proj, PCB)
    assert mount and set(mount.values()) <= {"smt", "tht"}
    doc = api.document(proj, "pcb", PCB)
    for fp in doc["footprints"]:
        if fp["ref"] and "through_hole" in fp["attrs"]:
            assert mount[fp["ref"]] == "tht"
        elif fp["ref"] and "smd" in fp["attrs"]:
            assert mount[fp["ref"]] == "smt"


def test_the_writer_gets_that_mount_map_and_the_aux_origin(proj, monkeypatch):
    seen = {}
    import fab_formats
    real = fab_formats.write_pcbway

    def spy(bom, pos, mount, out_dir):
        seen["mount"] = mount
        seen["pos"] = open(pos).read()
        return real(bom, pos, mount, out_dir)
    monkeypatch.setattr(fab_formats, "write_pcbway", spy)
    monkeypatch.setattr(vf, "_mount_map", lambda root, rel: {"C1": "tht"})
    monkeypatch.setattr(vf, "_aux_origin", lambda board: (2.0, 3.0))
    monkeypatch.setitem(vf.RUNNERS, "kicad_fab", fake_fab_mpn)
    job = run(proj, house="pcbway")
    assert seen["mount"] == {"C1": "tht"}
    assert "C1,100n,C_0805,8.000000,13.000000," in seen["pos"]
    assert job["state"] == "done"


def test_a_jlcpcb_job_does_not_apply_the_aux_origin(proj, offline, monkeypatch):
    monkeypatch.setattr(vf, "_aux_origin", lambda board: (2.0, 3.0))
    job = run(proj)
    assert [s["name"] for s in job["steps"]] == ["drc", "kicad_fab", "translate_bom_pnp", "jlcpcb_audit"]
    assert job["warnings"] == []
    assert "pos-origin.csv" not in os.listdir(os.path.join(vf.FAB_DIR, job["id"], "out"))
    assert "C1,10.0000mm,10.0000mm," in read(job["id"], "cpl.csv")


# ---- success ---------------------------------------------------------------------- #

def test_a_finished_job_lists_its_files_and_serves_their_bytes(proj, offline):
    job = run(proj)
    assert job["state"] == "done" and all(s["state"] == "done" for s in job["steps"])
    kinds = [(f["kind"], f["name"]) for f in job["files"]]
    assert kinds == [("gerber", "gerbers/b-Edge_Cuts.gm1"), ("gerber", "gerbers/b-F_Cu.gtl"),
                     ("gerber", "gerbers/b-job.gbrjob"), ("drill", "drill/b.drl"),
                     ("bom", "bom.csv"), ("cpl", "cpl.csv")]
    folder = vf.JOBS[job["id"]]["out"]
    for f in job["files"]:
        data, name = vf.download(job["id"], f["name"])
        with open(os.path.join(folder, f["name"]), "rb") as fh:
            assert data == fh.read() and len(data) == f["size"]
        assert name == os.path.basename(f["name"])
        assert f["url"].startswith("/api/v1/fab/%s/file?name=" % job["id"])
    bom = vf.download(job["id"], "bom.csv")[0].decode()
    assert bom.splitlines()[0] == "Comment,Designator,Footprint,LCSC Part #,MPN,Manufacturer,Quantity,Notes"
    assert "C49678" in bom and "C7593" in bom
    cpl = vf.download(job["id"], "cpl.csv")[0].decode()
    assert cpl.splitlines()[0] == "Designator,Mid X,Mid Y,Layer,Rotation" and "TP9" not in cpl


def test_the_zip_holds_exactly_the_listed_files(proj, offline):
    job = run(proj)
    data, name = vf.zip_bytes(job["id"])
    assert name == "rc_led-jlcpcb.zip" and job["zip"] == "/api/v1/fab/%s/zip" % job["id"]
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert zf.testzip() is None
        assert sorted(zf.namelist()) == sorted(f["name"] for f in job["files"])
        assert zf.read("drill/b.drl") == vf.download(job["id"], "drill/b.drl")[0]


def test_audit_rows_name_only_parts_with_a_problem_and_every_problem(proj, offline):
    job = run(proj)
    rows = {",".join(r["designators"]): r for r in job["audit"]}
    assert set(rows) == {"R1", "U1", "U2", "J1", "R9"}          # C1, C2 are fine
    assert rows["R1"]["problems"] == [{"kind": "missing_lcsc"}]
    assert rows["R1"]["value"] == "1k" and rows["R1"]["footprint"].endswith("R_0805_2012Metric")
    assert rows["U1"]["problems"] == [{"kind": "rotation_offset", "from": "0", "to": "270.00"}]
    assert rows["U2"]["problems"] == [{"kind": "missing_lcsc"},
                                      {"kind": "rotation_offset", "from": "90", "to": "270.00"}]
    assert rows["J1"]["problems"] == [{"kind": "rotation_manual"}]
    assert rows["R9"]["problems"] == [{"kind": "dnp"}]
    assert [",".join(r["designators"]) for r in job["audit"]] == ["J1", "R1", "R9", "U1", "U2"]


def test_totals_are_the_audits(proj, offline):
    totals = run(proj)["totals"]
    assert totals["bom_rows"] == 5 and totals["cpl_rows"] == 6
    assert totals["filtered_orphans"] == 1 and totals["filtered_orphan_samples"] == ["TP9"]
    assert totals["basic_count"] == 1 and totals["extended_count"] == 2
    assert totals["extended_fee_usd"] == 6 and "enrich_errors" not in totals


def test_a_failing_part_lookup_does_not_fail_the_job(proj, offline, monkeypatch):
    def broken(code):
        raise OSError("network is down")
    monkeypatch.setattr(vf, "enrich", broken)
    job = run(proj)
    assert job["state"] == "done"
    errors = job["totals"]["enrich_errors"]
    assert len(errors) == 3 and "network is down" in errors[0]["error"]
    assert job["totals"]["basic_count"] == 0 and job["totals"]["extended_count"] == 0


# ---- the DRC step ------------------------------------------------------------------ #

def test_a_clean_board_is_ready_and_the_drc_comes_first(proj, offline):
    job = run(proj)
    assert job["state"] == "done" and job["steps"][0]["name"] == "drc"
    assert job["drc"] == {"ran": True, "unrouted": 0, "errors": 0, "warnings": 0, "reason": ""}
    assert job["ready"] is True


def test_the_drc_runs_before_kicad_fab(proj, offline, monkeypatch):
    order = []
    for name in ("drc", "kicad_fab"):
        real = vf.RUNNERS[name]
        monkeypatch.setitem(vf.RUNNERS, name, lambda job, real=real, name=name: (order.append(name), real(job))[1])
    run(proj)
    assert order == ["drc", "kicad_fab"]


def test_warnings_alone_do_not_stop_or_unready_the_job(proj, offline, monkeypatch):
    monkeypatch.setitem(vf.RUNNERS, "drc", drc_result(warnings=7))
    job = run(proj)
    assert job["state"] == "done" and job["ready"] is True and job["drc"]["warnings"] == 7


@pytest.mark.parametrize("found", [{"unrouted": 2}, {"errors": 3}, {"unrouted": 1, "errors": 1, "warnings": 4}])
def test_problems_stop_the_job_after_the_drc_until_confirmed(proj, offline, monkeypatch, found):
    ran = []
    real = vf.RUNNERS["kicad_fab"]
    monkeypatch.setitem(vf.RUNNERS, "kicad_fab", lambda job: (ran.append(1), real(job))[1])
    monkeypatch.setitem(vf.RUNNERS, "drc", drc_result(**found))
    job = run(proj)
    assert job["state"] == "needs_confirmation" and job["ready"] is False
    assert job["drc"]["ran"] is True
    assert {k: job["drc"][k] for k in found} == found
    assert [s["state"] for s in job["steps"]] == ["done", "pending", "pending", "pending"]
    assert ran == [] and "files" not in job and "zip" not in job
    assert refused(vf.zip_bytes, job["id"]).code == 409
    assert refused(vf.download, job["id"], "bom.csv").code == 409
    again = run(proj, confirm=True)             # a waiting job does not block a new start
    assert again["id"] != job["id"] and again["state"] == "done"
    assert again["ready"] is False and again["drc"]["unrouted"] == found.get("unrouted", 0)
    assert again["files"] and again["zip"]
    assert vf.zip_bytes(again["id"])[0]


@pytest.mark.parametrize("reason", ["kicad-cli not found", "DRC timed out"])
def test_a_board_that_was_not_checked_goes_on_and_is_never_ready(proj, offline, monkeypatch, reason):
    monkeypatch.setitem(vf.RUNNERS, "drc", drc_result(ran=False, reason=reason))
    job = run(proj)
    assert job["state"] == "done" and job["ready"] is False
    assert job["drc"]["ran"] is False and job["drc"]["reason"] == reason


def test_a_drc_runner_that_raises_means_not_checked(proj, offline, monkeypatch):
    monkeypatch.setitem(vf.RUNNERS, "drc", lambda job: 1 / 0)
    job = run(proj)
    assert job["state"] == "done" and job["ready"] is False
    assert job["drc"]["ran"] is False and "division by zero" in job["drc"]["reason"]


def _fake_drc(monkeypatch, code, out="", err=""):
    import subprocess
    monkeypatch.setattr(vf.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, code, out, err))


def test_the_real_drc_step_counts_unrouted_apart_from_errors(monkeypatch):
    import json
    _fake_drc(monkeypatch, 5, json.dumps({"unconnected_count": 2, "violations": [
        {"severity": "error", "group": "violation"}, {"severity": "warning", "group": "violation"},
        {"severity": "warning", "group": "violation"},
        {"severity": "error", "group": "unconnected_items"},
        {"severity": "error", "group": "unconnected_items"}]}))
    job = {"board": "x.kicad_pcb"}
    vf.step_drc(job)
    assert job["drc"] == {"ran": True, "unrouted": 2, "errors": 1, "warnings": 2, "reason": ""}


@pytest.mark.parametrize("code,err", [(4, '{"error": {"message": "kicad-cli not found"}}'),
                                      (1, "garbage"), (3, "")])
def test_the_real_drc_step_reports_a_failed_check_as_not_run(monkeypatch, code, err):
    _fake_drc(monkeypatch, code, err=err)
    job = {"board": "x.kicad_pcb"}
    vf.step_drc(job)
    assert job["drc"]["ran"] is False and job["drc"]["reason"]


def test_the_real_drc_step_reports_a_timeout_as_not_run(monkeypatch):
    import subprocess

    def slow(*a, **k):
        raise subprocess.TimeoutExpired("x", 1)
    monkeypatch.setattr(vf.subprocess, "run", slow)
    job = {"board": "x.kicad_pcb"}
    vf.step_drc(job)
    assert job["drc"]["ran"] is False and "within" in job["drc"]["reason"]


# ---- failures --------------------------------------------------------------------- #

@pytest.mark.parametrize("step,at", [("kicad_fab", 0), ("translate_bom_pnp", 1), ("jlcpcb_audit", 2)])
def test_a_failing_step_ends_the_job_and_the_later_steps_do_not_run(proj, offline, monkeypatch, step, at):
    ran = []

    def boom(job):
        raise vf.StepError("kicad-cli not found" if step == "kicad_fab" else "cannot parse the BOM")
    for name in vf.STEPS:
        real = vf.RUNNERS[name]
        monkeypatch.setitem(vf.RUNNERS, name, boom if name == step else
                            (lambda job, real=real, name=name: (ran.append(name), real(job))[1]))
    job = run(proj)
    assert job["state"] == "failed" and job["failed_step"] == step
    assert job["message"] in ("kicad-cli not found", "cannot parse the BOM")
    assert [s["state"] for s in job["steps"]] == ["done"] * (at + 1) + ["failed"] + ["pending"] * (2 - at)
    assert ran == list(vf.STEPS[:at])
    assert "zip" not in job and "files" not in job
    assert refused(vf.zip_bytes, job["id"]).code == 409
    assert refused(vf.download, job["id"], "bom.csv").code == 409


def test_an_unparsable_bom_fails_the_translate_step(proj, monkeypatch):
    def bad(job):
        fake_fab(job)
        open(os.path.join(job["work"], "bom.csv"), "w").write("just,some,text\n1,2,3\n")
    monkeypatch.setitem(vf.RUNNERS, "kicad_fab", bad)
    job = run(proj)
    assert job["state"] == "failed" and job["failed_step"] == "translate_bom_pnp" and job["message"]


def test_an_unexpected_error_in_a_step_fails_the_job_instead_of_hanging(proj, monkeypatch):
    monkeypatch.setitem(vf.RUNNERS, "kicad_fab", lambda job: 1 / 0)
    job = run(proj)
    assert job["state"] == "failed" and "ZeroDivisionError" in job["message"]


# ---- download guards --------------------------------------------------------------- #

@pytest.mark.parametrize("name", ["../bom.csv", "/etc/passwd", "gerbers/../../work/pos.csv",
                                  "nope.csv", "", None, "package.zip", "gerbers"])
def test_only_files_of_the_job_are_served(proj, offline, name):
    job = run(proj)
    assert refused(vf.download, job["id"], name).code == 404


def test_one_jobs_files_are_not_anothers(proj, offline):
    a, b = run(proj), run(proj)
    assert a["id"] != b["id"]
    assert vf.download(a["id"], "bom.csv")[0] == vf.download(b["id"], "bom.csv")[0]
    assert vf.JOBS[a["id"]]["out"] != vf.JOBS[b["id"]]["out"]
    assert not os.path.exists(vf.JOBS[a["id"]]["work"])       # scratch of a job is gone


def test_the_project_is_not_written_to(proj, offline):
    before = sorted(os.listdir(proj))
    run(proj)
    assert sorted(os.listdir(proj)) == before


# ---- the real tools ---------------------------------------------------------------- #

@needs_cli
def test_the_whole_job_through_kicad_cli(proj, monkeypatch):
    monkeypatch.setenv("NETLOOM_ROOTS", proj)
    job = run(proj)
    assert job["state"] == "done", job
    kinds = {f["kind"] for f in job["files"]}
    assert kinds == {"gerber", "drill", "bom", "cpl"}
    assert any(f["name"].endswith(".drl") for f in job["files"])
    assert job["totals"]["bom_rows"] >= 3 and job["totals"]["cpl_rows"] >= 3
    refs = {d for r in job["audit"] for d in r["designators"]}
    assert {"R1", "C1", "D1"} <= refs                  # the sample carries no LCSC codes
    assert all({"kind": "missing_lcsc"} in r["problems"] for r in job["audit"])
