"""view.3d: the plan is checked without kicad-cli, the render with a faked
kicad-cli; one real render is skipped without kicad-cli."""
import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, ROOT)

import agent_core as ac  # noqa: E402
import view_3d as v3  # noqa: E402
import view_api_v1  # noqa: E402
import view_common as vc  # noqa: E402
from netloomcore.board.document import load_document  # noqa: E402

FIXTURE = os.path.join(ROOT, "tests", "fixtures", "view", "two_resistors.kicad_pcb")
PRESETS = ["top", "bottom", "front-left", "front-right", "back-left", "back-right"]
needs_cli = pytest.mark.skipif(not v3.can_render(), reason="needs kicad-cli")


@pytest.fixture(scope="module")
def doc():
    return load_document(FIXTURE)[0]


def _arg(cli, name):
    return cli[cli.index(name) + 1] if name in cli else None


def test_every_preset_has_its_own_camera(doc):
    cams = {}
    for p in PRESETS:
        cli = v3.plan(doc, {"preset": p})["cli_args"]
        cams[p] = (_arg(cli, "--side"), _arg(cli, "--rotate"))
    assert len(set(cams.values())) == 6
    assert cams["bottom"][0] == "bottom"


def test_unknown_preset_and_reference_are_named(doc):
    with pytest.raises(vc.ViewError, match="sideways"):
        v3.plan(doc, {"preset": "sideways"})
    with pytest.raises(vc.ViewError, match="Z9"):
        v3.plan(doc, {"reference": "Z9"})


def test_unknown_names_make_no_render_call(monkeypatch):
    calls = []
    monkeypatch.setattr(v3, "_run", lambda *a, **k: calls.append(a) or (0, ""))
    monkeypatch.setattr(v3, "_find_cli", lambda: "/fake/kicad-cli")
    for args in ({"preset": "sideways"}, {"reference": "Z9"}):
        res = v3.view(FIXTURE, args)
        assert res["ok"] is False
        assert list(args.values())[0] in res["error"]
    assert calls == []


def test_close_up_region_is_the_part_plus_margin(doc):
    whole = v3.plan(doc, {})
    cu = v3.plan(doc, {"reference": "R1"})
    x0, y0, x1, y1 = cu["region"]
    assert (x0, y0, x1, y1) == pytest.approx((5.2, 6.0, 14.8, 14.0))
    assert (x1 - x0) < (whole["region"][2] - whole["region"][0])
    assert "R1" in cu["caption"] and "5.2,6–14.8,14 mm" in cu["caption"]
    assert "--zoom" in cu["cli_args"]
    wide = v3.plan(doc, {"reference": "R1", "margin": 6})["region"]
    assert wide[0] < x0


def test_size_default_cap_and_errors(doc):
    def long_side(a):
        cli = v3.plan(doc, a)["cli_args"]
        return max(int(_arg(cli, "--width")), int(_arg(cli, "--height")))
    assert long_side({}) == 1200
    assert long_side({"size": 5000}) == 1600
    assert long_side({"size": 800}) == 800
    for bad in (0, -5, "big", True):
        with pytest.raises(vc.ViewError, match="size"):
            v3.plan(doc, {"size": bad})


def test_caption_has_target_scale_and_region(doc):
    for args, target in (({"preset": "bottom"}, "bottom"), ({"reference": "R2"}, "R2")):
        cap = v3.plan(doc, args)["caption"]
        assert target in cap and "px/mm" in cap
        assert re.search(r"region -?[\d.]+,-?[\d.]+–[\d.]+,[\d.]+ mm", cap)


def test_highlight_is_reported_as_not_applied(doc):
    p = v3.plan(doc, {"highlight": ["R1"]})
    assert p["highlight_applied"] is False
    assert "highlight not applied" in p["caption"]
    assert "highlight" not in " ".join(p["cli_args"])
    assert "highlight not applied" not in v3.plan(doc, {})["caption"]


# ---- the render with a faked kicad-cli --------------------------------------- #

def _project(tmp_path):
    proj = tmp_path / "proj"
    (proj / "models").mkdir(parents=True)
    (proj / "models" / "a.step").write_text("x")
    (proj / "models" / "b.step").write_text("x")
    text = open(FIXTURE, encoding="utf-8").read()
    fp = text.index("(footprint")
    end = text.index("\n", fp)
    models = ('\n(model "${KIPRJMOD}/models/a.step")\n(model "models/b.step")\n'
              '(model "${KICAD6_3DMODEL_DIR}/Resistor_SMD.3dshapes/R_0603.wrl")')
    board = proj / "b.kicad_pcb"
    board.write_text(text[:end] + models + text[end:], encoding="utf-8")
    return proj, board


class Fake:
    def __init__(self, rc=0, write=True):
        self.rc, self.write, self.cmd, self.copy_text = rc, write, None, None

    def __call__(self, cmd, timeout):
        self.cmd = cmd
        self.copy_text = open(cmd[-1], encoding="utf-8").read()
        if self.write:
            with open(cmd[cmd.index("--output") + 1], "wb") as fh:
                fh.write(b"\x89PNG fake")
        return self.rc, "boom" if self.rc else ""


@pytest.fixture
def scratch_dir(tmp_path, monkeypatch):
    d = tmp_path / "scratch"
    monkeypatch.setenv("NETLOOM_SCRATCH", str(d))
    monkeypatch.delenv("NETLOOM_KEEP", raising=False)
    monkeypatch.setattr(v3, "_find_cli", lambda: "/fake/kicad-cli")
    return d


def _left(d):
    return [p for p in d.rglob("*") if p.is_file()] if d.exists() else []


def test_render_uses_a_model_resolved_scratch_copy(tmp_path, scratch_dir, monkeypatch):
    proj, board = _project(tmp_path)
    before = board.read_bytes()
    fake = Fake()
    monkeypatch.setattr(v3, "_run", fake)
    res = v3.view(str(board), {"preset": "front-left"})
    assert res["ok"] is True and res[vc.IMAGE_KEY].startswith(b"\x89PNG")
    used = fake.cmd[-1]
    assert used != str(board) and str(scratch_dir) in used
    assert fake.cmd[:3] == ["/fake/kicad-cli", "pcb", "render"]
    real = os.path.realpath(proj)
    expect = view_api_v1.resolve_models(before.decode(), real)
    assert fake.copy_text == expect and fake.copy_text != before.decode()
    assert os.path.join(real, "models", "a.step") in fake.copy_text
    assert os.path.join(real, "models", "b.step") in fake.copy_text
    assert "${KIPRJMOD}" not in fake.copy_text
    assert board.read_bytes() == before
    assert _left(scratch_dir) == []


def test_scratch_is_removed_when_the_render_fails(tmp_path, scratch_dir, monkeypatch):
    _, board = _project(tmp_path)
    monkeypatch.setattr(v3, "_run", Fake(rc=1, write=False))
    res = v3.view(str(board), {})
    assert res["ok"] is False and "failed" in res["error"] and vc.IMAGE_KEY not in res
    assert _left(scratch_dir) == []


def test_no_output_file_is_an_error(tmp_path, scratch_dir, monkeypatch):
    _, board = _project(tmp_path)
    monkeypatch.setattr(v3, "_run", Fake(rc=0, write=False))
    res = v3.view(str(board), {})
    assert res["ok"] is False and "no output" in res["error"] and vc.IMAGE_KEY not in res
    assert _left(scratch_dir) == []


def test_missing_kicad_cli_is_an_error(scratch_dir, monkeypatch):
    monkeypatch.setattr(v3, "_find_cli", lambda: None)
    res = v3.view(FIXTURE, {})
    assert res["ok"] is False and "kicad-cli" in res["error"] and vc.IMAGE_KEY not in res


def test_a_kicad_cli_that_cannot_start_is_an_error(tmp_path, scratch_dir, monkeypatch):
    monkeypatch.setattr(v3, "_find_cli", lambda: str(tmp_path / "nope"))
    res = v3.view(FIXTURE, {})
    assert res["ok"] is False and "kicad-cli" in res["error"]
    assert _left(scratch_dir) == []


def test_tool_is_wired_into_agent_core():
    for group in (ac.ASK_TOOLS, ac.EXTRA_TOOLS, ac.UNLOCKED_TOOLS):
        assert "view.3d" in group
    assert "view.3d" in ac._LABELS and "view.3d" in ac._PLACES


# ---- real kicad-cli ---------------------------------------------------------- #

@needs_cli
@pytest.mark.parametrize("args", [{"preset": "front-right", "size": 400},
                                  {"reference": "R1", "size": 400}])
def test_real_render_makes_a_png(args):
    res = v3.view(FIXTURE, args)
    assert res["ok"] is True, res
    assert res[vc.IMAGE_KEY][:8] == b"\x89PNG\r\n\x1a\n"
