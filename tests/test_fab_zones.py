"""Empty copper zones in the fab DRC: the refilled copy is read, the user's board never written."""

import hashlib
import os
import shutil
import stat
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
import view_fab as vf  # noqa: E402

SAMPLE = os.path.join(ROOT, "samples", "rc_led_zone")
BOARD = os.path.join(SAMPLE, "rc_led_zone.kicad_pcb")
GND = "703485e6-b31c-44b3-8451-e354d0ff6ad6"
KEEPOUT = "52db8ce1-d04c-4345-a547-a739906825ba"


def read():
    with open(BOARD, encoding="utf-8") as fh:
        return fh.read()


def zones_of(tmp_path, text):
    path = tmp_path / "b.kicad_pcb"
    path.write_text(text, encoding="utf-8")
    job = {}
    vf.step_zones(job, str(path))
    return job["zones"]


def without_fill(text):
    """The sample as a refill leaves it when the GND zone lies off the board."""
    a = text.index("(filled_polygon")
    depth, i = 0, a
    while True:
        depth += {"(": 1, ")": -1}.get(text[i], 0)
        i += 1
        if depth == 0:
            return text[:a] + text[i:]


def test_the_shipped_sample_has_no_empty_zone(tmp_path):
    z = zones_of(tmp_path, read())
    assert z["ran"] is True and z["empty"] == []


def test_a_zone_moved_off_the_board_is_listed_and_the_keepout_is_not(tmp_path):
    z = zones_of(tmp_path, without_fill(read()))
    assert z["ran"] is True
    assert z["empty"] == [{"uuid": GND, "name": "", "net": "GND", "layer": "F.Cu"}]
    assert KEEPOUT not in [e["uuid"] for e in z["empty"]]


def test_a_zone_filled_on_one_of_two_layers_is_reported_for_the_empty_one(tmp_path):
    text = read().replace('(zone\n\t\t(net "GND")\n\t\t(layer "F.Cu")',
                          '(zone\n\t\t(net "GND")\n\t\t(layers "F.Cu" "B.Cu")')
    assert '(layers "F.Cu" "B.Cu")\n\t\t(uuid "703485e6' in text
    z = zones_of(tmp_path, text)
    assert z["empty"] == [{"uuid": GND, "name": "", "net": "GND", "layer": "B.Cu"}]


def test_an_unreadable_board_is_not_checked(tmp_path):
    z = zones_of(tmp_path, "(kicad_pcb (zone")
    assert z["ran"] is False and z["reason"] and z["empty"] == []


def test_ready_takes_empty_zones_into_account():
    drc = {"ran": True, "unrouted": 0, "errors": 0}
    assert vf._ready(drc, {"ran": True, "empty": []}) is True
    assert vf._ready(drc, {"ran": True, "empty": [{"uuid": "u"}]}) is False
    assert vf._ready(drc, {"ran": False, "empty": []}) is False


STUB = """#!%s
import json, sys
a = sys.argv[1:]
out = a[a.index("--output") + 1]
json.dump({"violations": [], "unconnected_items": []}, open(out, "w"))
if "--save-board" in a:
    open(a[-1], "w").write('(kicad_pcb (layers (0 "F.Cu" signal)) '
                           '(zone (net "GND") (layer "F.Cu") (uuid "z1") (name "pour")))')
"""


@pytest.fixture
def stub_cli(tmp_path, monkeypatch):
    cli = tmp_path / "kicad-cli"
    cli.write_text(STUB % sys.executable)
    cli.chmod(cli.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("NETLOOM_KICAD_CLI", str(cli))


def project(tmp_path):
    root = tmp_path / "proj"
    shutil.copytree(SAMPLE, root)
    work = tmp_path / "work"
    work.mkdir()
    return root, {"board": str(root / "rc_led_zone.kicad_pcb"), "work": str(work)}


def digest(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def test_the_users_board_is_not_written_and_the_copy_is_read(stub_cli, tmp_path):
    root, job = project(tmp_path)
    (root / "rc_led_zone.kicad_dru").write_text("(version 1)\n")
    before = digest(job["board"])
    vf.step_drc(job)
    assert digest(job["board"]) == before
    assert job["drc"]["ran"] is True
    assert job["zones"] == {"ran": True, "reason": "", "empty": [
        {"uuid": "z1", "name": "pour", "net": "GND", "layer": "F.Cu"}]}
    assert sorted(os.listdir(os.path.join(job["work"], "drc"))) == [
        "rc_led_zone.kicad_dru", "rc_led_zone.kicad_pcb", "rc_led_zone.kicad_pro"]


def test_without_kicad_cli_the_zones_are_not_checked(tmp_path, monkeypatch):
    monkeypatch.setenv("NETLOOM_KICAD_CLI", str(tmp_path / "missing"))
    monkeypatch.setattr("common.DEFAULT_KICAD_CLI", str(tmp_path / "missing"), raising=False)
    monkeypatch.setattr("shutil.which", lambda *a, **k: None)
    _root, job = project(tmp_path)
    vf.step_drc(job)
    assert job["drc"]["ran"] is False
    assert job["zones"]["ran"] is False and job["zones"]["reason"]
    assert vf._ready(job["drc"], job["zones"]) is False


def test_a_job_with_an_empty_zone_stops_for_confirmation_and_is_not_ready(stub_cli, tmp_path, monkeypatch):
    monkeypatch.setattr(vf, "FAB_DIR", str(tmp_path / "fab"))
    vf.JOBS.clear()
    root, _ = project(tmp_path)
    out = vf.start(str(root), {"house": "jlcpcb"})
    job = vf.wait(out["job"]["id"])
    vf.JOBS.clear()
    assert job["state"] == "needs_confirmation" and job["ready"] is False
    assert job["zones"]["empty"][0]["uuid"] == "z1"


def test_the_copy_is_checked_when_the_work_folder_is_outside_netloom_roots(stub_cli, tmp_path, monkeypatch):
    root, job = project(tmp_path)
    other = tmp_path / "elsewhere"
    other.mkdir()
    monkeypatch.setenv("NETLOOM_ROOTS", str(other))
    vf.step_drc(job)
    assert job["drc"]["ran"] is True, job["drc"]["reason"]
    assert job["zones"]["ran"] is True
