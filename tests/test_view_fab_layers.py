"""GET /api/v1/fab/<id>/layers: cached SVG layers of a finished fab job, served by /file.

The job is built by hand (out/ is a copy of the demo's fab folder); the renderer is replaced
where only the route's own behaviour matters, so most tests run without gerbonara."""

import hashlib
import json
import os
import shutil
import sys
import time
import zipfile

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import gerber_svg  # noqa: E402
import view_api_v1 as api  # noqa: E402
import view_fab as vf  # noqa: E402

DEMO = os.path.join(ROOT, "demos", "rc_led-loop")
MISSING = "Gerber view needs the optional gerbonara package: pip install -r requirements-gerber.txt"

try:
    import gerbonara  # noqa: F401
    HAVE_GERBONARA = True
except ImportError:
    HAVE_GERBONARA = False
needs_gerbonara = pytest.mark.skipif(not HAVE_GERBONARA, reason="gerbonara is not installed "
                                     "(pip install -r requirements-gerber.txt)")


def tree(folder):
    return sorted(os.path.relpath(os.path.join(d, n), folder).replace(os.sep, "/")
                  for d, _s, names in os.walk(folder) for n in names)


def zip_hash(job):
    with open(job["zip_path"], "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


@pytest.fixture
def job(monkeypatch, tmp_path):
    folder = str(tmp_path / "abc")
    out = os.path.join(folder, "out")
    shutil.copytree(os.path.join(DEMO, "fab"), out)
    with zipfile.ZipFile(os.path.join(folder, "package.zip"), "w") as zf:
        for rel in tree(out):
            zf.write(os.path.join(out, rel), arcname=rel)
    files = [{"name": rel, "kind": "other"} for rel in tree(out)]
    j = {"id": "abc", "state": "done", "house": "jlcpcb", "file": "rc_led.kicad_pcb",
         "board": os.path.join(DEMO, "rc_led.kicad_pcb"), "current": None, "steps": [],
         "drc": {"ran": False}, "zones": None, "started": time.time(), "ended": time.time(), "dir": folder,
         "work": os.path.join(folder, "work"), "out": out, "files": files, "audit": [],
         "totals": {}, "warnings": [], "zip_path": os.path.join(folder, "package.zip"),
         "zip_name": "rc_led-jlcpcb.zip", "failed_step": None, "message": ""}
    monkeypatch.setitem(vf.JOBS, "abc", j)
    return j


class FakeRender:
    """Stands in for gerber_svg.render: writes one SVG, counts calls, records the origin."""
    def __init__(self):
        self.calls = []

    def __call__(self, fab_dir, out_dir, origin=None):
        self.calls.append((fab_dir, origin))
        os.makedirs(out_dir)
        with open(os.path.join(out_dir, "b-F_Cu.gtl.svg"), "w") as fh:
            fh.write("<svg>top</svg>")
        ax, ay = origin
        return {"frame": [], "layers": [{"layer": "F.Cu", "file": "b-F_Cu.gtl.svg",
                                         "bounds": [ax, ay, ax + 10, ay + 5], "source": "x"}]}


@pytest.fixture
def fake(monkeypatch):
    r = FakeRender()
    monkeypatch.setattr(gerber_svg, "render", r)
    return r


def refused(fn, *args):
    with pytest.raises(api.ApiError) as exc:
        fn(*args)
    return exc.value


def test_layers_are_listed_with_urls_and_served_by_file(job, fake):
    out = vf.layers("abc")
    assert out["ok"] is True
    (entry,) = out["layers"]
    assert entry["layer"] == "F.Cu" and entry["file"] == "b-F_Cu.gtl.svg"
    assert entry["url"] == "/api/v1/fab/abc/file?name=b-F_Cu.gtl.svg"
    assert vf.download("abc", entry["file"]) == (b"<svg>top</svg>", "b-F_Cu.gtl.svg")


def test_the_aux_origin_comes_from_the_job_board(job, fake, monkeypatch):
    monkeypatch.setattr(vf.kicad_fab, "aux_origin", lambda pcb: (100.0, 50.0))
    assert vf.layers("abc")["layers"][0]["bounds"] == [100.0, 50.0, 110.0, 55.0]
    assert fake.calls == [(job["out"], (100.0, 50.0))]


def test_the_second_request_does_not_render_again(job, fake):
    first = vf.layers("abc")
    assert vf.layers("abc") == first
    assert len(fake.calls) == 1


def test_the_job_itself_is_unchanged_by_rendering(job, fake):
    before = (json.dumps(vf.public(job), sort_keys=True), tree(job["out"]), zip_hash(job))
    vf.layers("abc")
    after = (json.dumps(vf.public(job), sort_keys=True), tree(job["out"]), zip_hash(job))
    assert after == before
    assert not [n for n in after[1] if n.endswith(".svg") or n.endswith("manifest.json")]
    assert os.path.isfile(os.path.join(job["dir"], "layers", "manifest.json"))


def test_unknown_names_are_404_before_and_after_rendering(job, fake):
    assert refused(vf.download, "abc", "b-F_Cu.gtl.svg").code == 404
    vf.layers("abc")
    for name in ("nope.svg", "manifest.json", "../layers/b-F_Cu.gtl.svg", "", None):
        assert refused(vf.download, "abc", name).code == 404
    assert vf.download("abc", job["files"][0]["name"])[0]      # job files still work


def test_a_running_job_is_409_and_an_unknown_job_404(job, fake):
    job["state"] = "running"
    err = refused(vf.layers, "abc")
    assert err.code == 409 and err.reason.startswith("the job is running: ")
    err = refused(vf.layers, "nope")
    assert err.code == 404 and err.reason == "unknown fabrication job"
    assert fake.calls == []


def test_a_failed_render_leaves_no_cache(job, monkeypatch):
    def boom(fab_dir, out_dir, origin=None):
        os.makedirs(out_dir)
        raise ValueError("no Edge.Cuts Gerber")
    monkeypatch.setattr(gerber_svg, "render", boom)
    err = refused(vf.layers, "abc")
    assert err.code == 500 and "Edge.Cuts" in err.reason
    assert not os.path.exists(os.path.join(job["dir"], "layers"))
    assert not os.path.exists(os.path.join(job["dir"], "layers.tmp"))


def test_missing_gerbonara_gives_the_install_hint(job, monkeypatch):
    monkeypatch.setitem(sys.modules, "gerbonara", None)
    monkeypatch.setitem(sys.modules, "gerbonara.utils", None)
    err = refused(vf.layers, "abc")
    assert err.reason == MISSING
    assert not os.path.exists(os.path.join(job["dir"], "layers"))


@needs_gerbonara
def test_real_rendering_of_the_demo_board(job):
    out = vf.layers("abc")["layers"]
    assert {"F.Cu", "Edge.Cuts", "Drill"} <= {e["layer"] for e in out}
    for e in out:
        xmin, ymin, xmax, ymax = e["bounds"]
        assert xmax > xmin and ymax > ymin
        assert vf.download("abc", e["file"])[0].lstrip().startswith(b"<")


@needs_gerbonara
def test_real_rendering_shifts_by_the_aux_origin(job, monkeypatch):
    base = vf.layers("abc")["layers"][0]["bounds"]
    shutil.rmtree(os.path.join(job["dir"], "layers"))
    monkeypatch.setattr(vf.kicad_fab, "aux_origin", lambda pcb: (10.0, 20.0))
    shifted = vf.layers("abc")["layers"][0]["bounds"]
    assert shifted[0] - base[0] == pytest.approx(10.0)
    assert shifted[1] - base[1] == pytest.approx(20.0)
