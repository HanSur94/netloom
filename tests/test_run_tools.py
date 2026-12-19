#!/usr/bin/env python3
"""assert checks for the /run whitelist (python3 tests/test_run_tools.py)."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "scripts", "netloom"))
import netloom as ev  # noqa: E402


def check(d):
    # trust boundary: unknown tools and junk never build an argv
    assert ev.build_run_argv("rm -rf /", d) is None
    assert ev.build_run_argv("", d) is None
    assert ev.build_run_argv("erc", d) is None            # no design file yet
    open(os.path.join(d, "a.kicad_sch"), "w").close()
    open(os.path.join(d, "b.kicad_pcb"), "w").close()

    a = ev.build_run_argv("erc", d)
    assert a[1].endswith("kicad_erc.py") and a[2] == os.path.join(d, "a.kicad_sch")
    assert "--json" in a
    f = ev.build_run_argv("fab", d)
    assert f[1].endswith("kicad_fab.py") and f[-2:] == ["-o", os.path.join(d, "fab")]
    r = ev.build_run_argv("route", d)
    assert r[-2:] == ["-o", r[2]]                          # route in place
    assert ev.build_run_argv("drc", d)[2] == os.path.join(d, "b.kicad_pcb")
    p = ev.build_run_argv("place", d)
    assert p[1].endswith("pcb_autoplace.py") and p[-2:] == ["--project", d]
    assert p[4:6] == ["-o", p[2]]                          # place in place
    g = {"kind": "place-overflow", "pcb": "b.kicad_pcb"}
    e = ev.build_enlarge_argv(d, g)
    assert e[1].endswith("pcb_autoplace.py") and e[4] == "--enlarge"
    assert e[-2:] == ["--project", d]
    # trust boundary: enlarge only for a place-overflow gate with a safe ref
    assert ev.build_enlarge_argv(d, {"kind": "approval", "pcb": "b.kicad_pcb"}) is None
    assert ev.build_enlarge_argv(d, {"kind": "place-overflow",
                                     "pcb": "../b.kicad_pcb"}) is None
    assert ev.build_enlarge_argv(d, {"kind": "place-overflow", "pcb": "b.kicad_sch"}) is None

    detail, metrics = ev.run_detail({"counts": {"error": 2, "warning": 1}}, 5)
    assert detail == "2 errors, 1 warnings" and metrics == {"errors": 2, "warnings": 1}
    detail, _ = ev.run_detail({"counts": {"error": 0, "warning": 0}}, 0)
    assert detail == "clean"
    detail, metrics = ev.run_detail({"after": {"unconnected": 0, "tracks": 42,
                                               "vias": 3}}, 0)
    assert detail == "0 unconnected, 42 tracks" and metrics["vias"] == 3
    detail, metrics = ev.run_detail({"files": ["/x", "/y"]}, 0)
    assert detail == "2 files" and metrics == {"files": 2}
    detail, _ = ev.run_detail(None, 1)
    assert detail == "exit 1"
    detail, metrics = ev.run_detail({"tidy": {"moved": 2, "removed": 3}}, 0)
    assert detail == "2 moved, 3 removed" and metrics == {"moved": 2, "removed": 3}

    # tidy tool: wrapper argv shape (board file in, verbs chosen by the wrapper)
    t = ev.build_run_argv("tidy", d)
    assert t[1].endswith("kicad_tidy.py") and t[2] == os.path.join(d, "b.kicad_pcb")
    assert t[3:] == ["--json"]

    # hard DRC gate: newest whitelisted drc report -> severity-error count
    import json
    rep = os.path.join(d, "reports")
    os.makedirs(rep, exist_ok=True)
    assert ev.drc_error_count(d) == 0                     # no reports yet
    with open(os.path.join(rep, "erc.json"), "w") as fh:
        json.dump({"counts": {"error": 9}}, fh)           # not a drc report
    assert ev.drc_error_count(d) == 0
    with open(os.path.join(rep, "drc-old.json"), "w") as fh:
        json.dump({"violations": [{"severity": "error"}]}, fh)
    os.utime(os.path.join(rep, "drc-old.json"), (1, 1))   # older than drc-new
    with open(os.path.join(rep, "drc-new.json"), "w") as fh:
        json.dump({"violations": [{"severity": "warning"}],
                   "counts": {"error": 0, "warning": 1}}, fh)
    assert ev.drc_error_count(d) == 0                     # newest wins
    with open(os.path.join(rep, "drc-new.json"), "w") as fh:
        json.dump({"violations": [{"severity": "error"}, {"severity": "error"},
                                  {"severity": "warning"}]}, fh)
    assert ev.drc_error_count(d) == 2
    with open(os.path.join(rep, "drc-new.json"), "w") as fh:
        json.dump({"counts": {"error": 1, "warning": 0}}, fh)  # counts fallback
    assert ev.drc_error_count(d) == 1
    detail, metrics = ev.run_detail({"status": "overflow", "placed": 3,
                                     "overflow": 2}, 5)
    assert detail == "placed 3, overflow 2" and metrics == {"placed": 3, "overflow": 2}
    print("PASS")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        check(tmp)


if __name__ == "__main__":
    main()


def test_scratch_cleanup_removes_empty_netloom_tools_base(tmp_path, monkeypatch):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                    "scripts", "netloom"))
    import common
    monkeypatch.delenv("NETLOOM_SCRATCH", raising=False)
    monkeypatch.delenv("NETLOOM_KEEP", raising=False)
    monkeypatch.setattr(common.tempfile, "gettempdir", lambda: str(tmp_path))
    a, b = common.scratch("t"), common.scratch("t")
    common.cleanup(a)
    assert os.path.isdir(os.path.dirname(b))      # still in use by the other run
    common.cleanup(b)
    assert not os.path.exists(os.path.join(str(tmp_path), "netloom-tools"))
