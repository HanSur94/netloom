"""bench_route.py: the routing benchmark, run on stub tools (no KiCad) and once on the real ones."""

import hashlib
import json
import os
import shutil
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import common  # noqa: E402

SCRIPT = os.path.join(ROOT, "scripts", "netloom", "bench_route.py")
FIXTURES = os.path.join(HERE, "fixtures", "bench_route")
STUB = "%s %s" % (sys.executable, os.path.join(FIXTURES, "stub_tool.py"))


def run(tmp_path, *args, env=None, stubs=True):
    log = tmp_path / "stub.jsonl"
    full = dict(os.environ, BENCH_STUB_LOG=str(log))
    if stubs:
        full.update(NETLOOM_BENCH_STRIP=STUB + " strip", NETLOOM_BENCH_ROUTE=STUB + " route",
                    NETLOOM_BENCH_DRC=STUB + " drc")
    full.update(env or {})
    out = tmp_path / "out.json"
    proc = subprocess.run([sys.executable, SCRIPT, "--out", str(out)] + list(args),
                          capture_output=True, text=True, env=full, timeout=60)
    calls = [json.loads(l) for l in log.read_text().splitlines()] if log.exists() else []
    data = json.loads(out.read_text()) if out.exists() else None
    return proc, data, calls


def fixture_dir(tmp_path):
    shutil.copytree(FIXTURES, tmp_path / "fx")
    return str(tmp_path / "fx")


def test_board_list():
    boards = json.load(open(os.path.join(ROOT, "bench", "route", "boards.json")))
    assert [b["name"] for b in boards] == ["rc_led", "rc_led_zone"]
    for b in boards:
        assert {"name", "path", "layers", "source", "license"} <= set(b)
        assert b["path"].startswith("samples/") and os.path.isfile(os.path.join(ROOT, b["path"]))


def test_stub_run_counts_and_rows(tmp_path):
    proc, data, _ = run(tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines()[-1] == "routed 1/2, DRC-clean 0/2"
    assert len(proc.stdout.splitlines()) == 3
    rows = {r["name"]: r for r in data["rows"]}
    assert rows["rc_led"]["routed"] is True and rows["rc_led"]["drc_errors"] == 2
    assert rows["rc_led"]["drc_clean"] is False
    assert (rows["rc_led"]["tracks"], rows["rc_led"]["vias"]) == (14, 1)
    assert rows["rc_led_zone"]["routed"] is False and rows["rc_led_zone"]["drc_clean"] is False
    assert "seconds" in rows["rc_led"]


def test_route_has_output_and_drc_checks_that_file(tmp_path):
    proc, _, calls = run(tmp_path)
    assert proc.returncode == 0, proc.stderr
    routes = [c["args"] for c in calls if c["step"] == "route"]
    drcs = [c["args"] for c in calls if c["step"] == "drc"]
    assert len(routes) == len(drcs) == 2
    for route, drc in zip(routes, drcs):
        assert "-o" in route and "--json" in route
        out = route[route.index("-o") + 1]
        assert drc[0] == out
        assert os.path.abspath(out) != os.path.abspath(route[0])  # never routed in place
        assert os.path.dirname(out) == os.path.dirname(route[0])
        assert not os.path.abspath(out).startswith(os.path.join(ROOT, "samples"))
        assert "netloom-bench-" in out


def test_samples_unchanged(tmp_path):
    def digest():
        h = {}
        for base, _d, files in os.walk(os.path.join(ROOT, "samples")):
            for f in files:
                p = os.path.join(base, f)
                h[p] = hashlib.sha256(open(p, "rb").read()).hexdigest()
        return h
    before = digest()
    proc, _, _ = run(tmp_path)
    assert proc.returncode == 0
    assert digest() == before


def test_only_and_preset(tmp_path):
    proc, data, calls = run(tmp_path, "--only", "rc_led", "--preset", "fast-2-layer")
    assert proc.returncode == 0
    assert [r["name"] for r in data["rows"]] == ["rc_led"]
    route = [c["args"] for c in calls if c["step"] == "route"][0]
    assert route[route.index("--preset") + 1] == "fast-2-layer"
    assert proc.stdout.splitlines()[-1] == "routed 1/1, DRC-clean 0/1"


def test_warnings_ignored_errors_not(tmp_path):
    clean = {"violations": [], "counts": {"error": 0, "warning": 3}}
    fx = fixture_dir(tmp_path)
    (tmp_path / "fx" / "drc_rc_led.json").write_text(json.dumps(clean))
    proc, data, _ = run(tmp_path, "--only", "rc_led", env={"BENCH_STUB_DIR": fx})
    assert data["rows"][0]["drc_clean"] is True and data["rows"][0]["drc_errors"] == 0
    assert proc.stdout.splitlines()[-1] == "routed 1/1, DRC-clean 1/1"
    one = {"violations": [], "counts": {"error": 1, "warning": 0}}
    (tmp_path / "fx" / "drc_rc_led.json").write_text(json.dumps(one))
    _, data, _ = run(tmp_path, "--only", "rc_led", env={"BENCH_STUB_DIR": fx})
    assert data["rows"][0]["drc_clean"] is False and data["rows"][0]["routed"] is True


@pytest.mark.parametrize("fail", ["strip:rc_led", "route:rc_led"])
def test_step_failure_keeps_going(tmp_path, fail):
    proc, data, _ = run(tmp_path, env={"BENCH_STUB_FAIL": fail})
    assert proc.returncode == 0
    rows = {r["name"]: r for r in data["rows"]}
    assert rows["rc_led"]["routed"] is False and "broke" in rows["rc_led"]["error"]
    assert rows["rc_led_zone"]["error"] is None
    assert len(data["rows"]) == 2


def test_unreadable_report(tmp_path):
    fx = fixture_dir(tmp_path)
    os.remove(os.path.join(fx, "route_rc_led.json"))
    proc, data, _ = run(tmp_path, env={"BENCH_STUB_DIR": fx})
    assert proc.returncode == 0
    row = data["rows"][0]
    assert row["routed"] is False and "unreadable" in row["error"]
    assert data["rows"][1]["name"] == "rc_led_zone"


def test_null_count_in_report_fails_only_that_board(tmp_path):
    fx = fixture_dir(tmp_path)
    path = os.path.join(fx, "drc_rc_led.json")
    report = json.load(open(path))
    report["counts"]["error"] = None
    json.dump(report, open(path, "w"))
    proc, data, _ = run(tmp_path, env={"BENCH_STUB_DIR": fx})
    assert proc.returncode == 0, proc.stderr
    assert len(data["rows"]) == 2
    assert data["rows"][0]["routed"] is False and data["rows"][0]["error"]
    assert proc.stdout.splitlines()[-1] == "routed 0/2, DRC-clean 0/2"


def test_results_metadata(tmp_path):
    _, data, _ = run(tmp_path)
    assert set(data) >= {"netloom_version", "kicad_version", "freerouting_version", "machine", "rows"}
    assert set(data["machine"]) == {"platform", "machine", "cpu_count"}
    assert data["netloom_version"]


def test_default_results_path_uses_version(tmp_path):
    full = dict(os.environ, NETLOOM_BENCH_STRIP=STUB + " strip", NETLOOM_BENCH_ROUTE=STUB + " route",
                NETLOOM_BENCH_DRC=STUB + " drc")
    sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
    import bench_route
    version = bench_route.netloom_version()
    expect = os.path.join(ROOT, "bench", "route", "results", version + ".json")
    existed = os.path.exists(expect)
    try:
        proc = subprocess.run([sys.executable, SCRIPT, "--only", "rc_led"], capture_output=True,
                              text=True, env=full, timeout=60)
        assert proc.returncode == 0, proc.stderr
        assert os.path.isfile(expect)
    finally:
        if not existed and os.path.exists(expect):
            os.remove(expect)


def test_missing_tools_exit_4(tmp_path):
    env = {"NETLOOM_KICAD_PYTHON": str(tmp_path / "nope"), "NETLOOM_KICAD_CLI": str(tmp_path / "nope"),
           "NETLOOM_FREEROUTING": str(tmp_path / "nope"), "PATH": "/nonexistent", "HOME": str(tmp_path)}
    full = {k: v for k, v in os.environ.items() if not k.startswith("NETLOOM_BENCH")}
    full.update(env)
    proc = subprocess.run([sys.executable, SCRIPT, "--out", str(tmp_path / "o.json")],
                          capture_output=True, text=True, env=full, timeout=60)
    assert proc.returncode == 4
    for what in ("KiCad 10's Python", "Freerouting", "kicad-cli", "NETLOOM_FREEROUTING"):
        assert what in proc.stderr


def test_drc_report_without_counts_is_counted_from_violations(tmp_path):
    fx = fixture_dir(tmp_path)
    path = os.path.join(fx, "drc_rc_led.json")
    data = json.load(open(path))
    del data["counts"]
    data["violations"].append({"severity": "warning"})
    json.dump(data, open(path, "w"))
    proc, out, _ = run(tmp_path, env={"BENCH_STUB_DIR": fx})
    assert proc.returncode == 0, proc.stderr
    assert {r["name"]: r for r in out["rows"]}["rc_led"]["drc_errors"] == 2


def _real_tools():
    try:
        common.kicad_python()
        common.kicad_cli()
        common.find_tool("freerouting-cli", None, env="NETLOOM_FREEROUTING",
                         fallbacks=("~/bin/freerouting/freerouting", "~/bin/freerouting/freerouting-cli"))
        return True
    except SystemExit:
        return False


@pytest.mark.skipif(not _real_tools(), reason="KiCad or Freerouting missing")
def test_real_tools(tmp_path):
    proc = subprocess.run([sys.executable, SCRIPT, "--out", str(tmp_path / "o.json")],
                          capture_output=True, text=True, timeout=1800)
    assert proc.returncode == 0, proc.stderr
    assert len(proc.stdout.splitlines()) == 3
    assert proc.stdout.splitlines()[-1].startswith("routed ")
    data = json.load(open(tmp_path / "o.json"))
    assert all(r["tracks"] for r in data["rows"] if r["routed"])


TABLE_HEAD = ["| version | board | routed | drc_errors | drc_clean | tracks | vias | seconds |",
              "|---|---|---|---|---|---|---|---|"]
FX_RESULTS = os.path.join(FIXTURES, "results")


def table(*args):
    return subprocess.run([sys.executable, SCRIPT, "--table"] + list(args), capture_output=True,
                          text=True, timeout=60)


def test_table_sorted_by_version_then_board():
    proc = table("--results-dir", FX_RESULTS)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines() == TABLE_HEAD + [
        "| v0.9.0 | rc_led | true | 2 | false | 16 | 2 | 5.0 |",
        "| v0.10.0 | rc_led | true | 0 | true | 14 | 1 | 4.2 |",
        "| v0.10.0 | rc_led_zone | false | 3 | false | 20 | 2 | 9.5 |"]


def test_table_without_results_is_header_only(tmp_path):
    proc = table("--results-dir", str(tmp_path))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines() == TABLE_HEAD


def test_table_runs_no_board(tmp_path):
    env = dict(os.environ, BENCH_STUB_LOG=str(tmp_path / "log"))
    proc = subprocess.run([sys.executable, SCRIPT, "--table", "--results-dir", FX_RESULTS],
                          capture_output=True, text=True, env=env, timeout=60)
    assert proc.returncode == 0 and not (tmp_path / "log").exists()


def test_benchmark_doc_contains_table():
    doc = open(os.path.join(ROOT, "docs", "benchmark.md"), encoding="utf-8").read()
    assert "PCBWorld" in doc and "BSD-3-Clause" in doc and "--table" in doc
    assert "\n".join(table().stdout.splitlines()) in doc


def test_default_strip_uses_pcbnew_and_removes_arcs_too():
    sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
    import bench_route
    # Removes every PCB_TRACK (segments, arcs, vias) through KiCad's python, not pcb_model.
    assert "import pcbnew" in bench_route.STRIP_SNIPPET
    assert "GetTracks()" in bench_route.STRIP_SNIPPET and "pcb_model" not in bench_route.STRIP_SNIPPET


@pytest.mark.skipif(not _real_tools(), reason="KiCad missing")
def test_real_strip_removes_all_tracks(tmp_path):
    import shutil
    boards = json.load(open(os.path.join(ROOT, "bench", "route", "boards.json")))
    shutil.copytree(os.path.dirname(os.path.join(ROOT, boards[0]["path"])), tmp_path / "b")
    pcb = str(tmp_path / "b" / os.path.basename(boards[0]["path"]))
    assert subprocess.run([sys.executable, SCRIPT, "--strip", pcb], timeout=120).returncode == 0
    text = open(pcb, encoding="utf-8").read()
    import re
    assert not re.search(r"^\s*\((segment|via|arc)\b", text, re.M)
