#!/usr/bin/env python3
"""assert checks for the M5 freshness layer (python3 tests/test_freshness.py)."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "scripts", "netloom"))
import freshness  # noqa: E402


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def by_name(status):
    return {a["name"]: a for a in status["artifacts"]}


def check(tmp):
    d = os.path.join(tmp, "project")
    os.makedirs(d)
    sch = write(os.path.join(d, "a.kicad_sch"), "sch v1")
    pcb = write(os.path.join(d, "b.kicad_pcb"), "pcb v1")
    os.utime(sch, (100, 100))
    os.utime(pcb, (100, 100))

    # fingerprint: per-file mtime + sha; the digest tracks content, not mtime
    fp = freshness.fingerprint(d)
    assert set(fp["files"]) == {"a.kicad_sch", "b.kicad_pcb"}, fp["files"]
    assert fp["files"]["a.kicad_sch"]["mtime"] == 100
    assert len(fp["files"]["a.kicad_sch"]["sha"]) == 40
    assert fp["digest"] == freshness.fingerprint(d)["digest"]
    write(pcb, "pcb v2")
    os.utime(pcb, (100, 100))                  # same mtime, different content
    assert freshness.fingerprint(d)["digest"] != fp["digest"]
    v2 = freshness.fingerprint(d)["digest"]

    # no artifacts generated yet -> nothing listed, nothing stale
    st = freshness.status(d)
    assert st["source"]["digest"] == v2 and st["artifacts"] == [], st

    # on-disk artifacts back-fill from mtimes: postdating the deps = fresh
    gerber = write(os.path.join(d, "fab", "b-fab.zip"), "zip")
    os.utime(gerber, (200, 200))
    st = by_name(freshness.status(d))
    assert st["fab"]["stale"] is False and st["fab"]["generated_ts"] == 200, st

    # ... predating the newest dependency source = stale
    drc = write(os.path.join(d, "reports", "drc.json"), "{}")
    os.utime(drc, (50, 50))
    st = by_name(freshness.status(d))
    assert st["fab"]["stale"] is False
    assert st["drc"]["stale"] is True and st["drc"]["generated_ts"] == 50, st

    # out-of-project artifacts (view dir renders/bom) arrive via `extra`
    bom_csv = write(os.path.join(tmp, "extra-bom", "bom.csv"), "csv")
    os.utime(bom_csv, (200, 200))
    extra = {"bom": [bom_csv], "renders": []}
    st = by_name(freshness.status(d, extra))
    assert st["bom"]["stale"] is False and st["bom"]["generated_ts"] == 200, st

    # stamp: generation records the dep digest; reported as generated_ts
    freshness.stamp(d, "fab", ts=300)
    freshness.stamp(d, "drc")
    assert os.path.isfile(freshness.state_path(d))
    st = by_name(freshness.status(d, extra))
    assert st["fab"]["generated_ts"] == 300 and st["fab"]["stale"] is False

    # board edit -> board-derived artifacts go stale, schematic ones do not
    write(pcb, "pcb v3")
    os.utime(pcb, (350, 350))
    st = by_name(freshness.status(d, extra))
    assert st["fab"]["stale"] is True and st["drc"]["stale"] is True, st
    assert st["bom"]["stale"] is False, st["bom"]
    assert freshness.stale_names(d, extra) == ["drc", "fab"], \
        freshness.stale_names(d, extra)

    # digests, not mtimes: restoring the stamped content makes it fresh again
    write(pcb, "pcb v2")
    os.utime(pcb, (400, 400))
    st = by_name(freshness.status(d, extra))
    assert st["fab"]["stale"] is False and st["drc"]["stale"] is False, st

    # schematic edit -> schematic-derived artifacts go stale, fab does not
    write(sch, "sch v2")
    os.utime(sch, (500, 500))
    st = by_name(freshness.status(d, extra))
    assert st["bom"]["stale"] is True
    assert st["fab"]["stale"] is False, st["fab"]
    assert sorted(freshness.auto_stale_names(d, extra)) == ["bom"]

    # auto-rebuild stamp clears staleness; renders auto-rebuild too
    freshness.stamp(d, "bom")
    assert freshness.stale_names(d, extra) == []
    png = write(os.path.join(tmp, "extra-png", "pcb.png"), "png")
    os.utime(png, (600, 600))
    extra["renders"] = [png]
    assert by_name(freshness.status(d, extra))["renders"]["stale"] is False
    write(pcb, "pcb v4")
    os.utime(pcb, (700, 700))
    st = by_name(freshness.status(d, extra))
    assert st["renders"]["stale"] is True and st["fab"]["stale"] is True, st
    assert sorted(freshness.auto_stale_names(d, extra)) == ["renders"]
    print("PASS")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        check(tmp)


if __name__ == "__main__":
    main()
