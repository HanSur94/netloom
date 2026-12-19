"""GET /api/v1/parts/model: an LCSC part's .wrl (easyeda2kicad mocked) and a
KiCad footprint's .wrl (read only from inside the KiCad 3D folder)."""

import http.client
import json
import os
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import view_parts  # noqa: E402
from test_view_api_v1 import server  # noqa: E402,F401  (fixture)

FIXTURE = os.path.join(ROOT, "tests", "fixtures", "parts", "box.wrl")
with open(FIXTURE, "rb") as _fh:
    WRL = _fh.read()


def call(srv, path):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=30)
    conn.request("GET", path)
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    return resp, data


def err(data):
    out = json.loads(data)
    assert out["ok"] is False and out["reason"]
    return out["reason"]


@pytest.fixture
def easyeda(monkeypatch, tmp_path):
    monkeypatch.setattr(view_parts, "DETAIL_CACHE", str(tmp_path / "cache"))
    state = SimpleNamespace(calls=[], rc=0, stdout="", stderr="", write=True, raises=None)

    def run(cmd, **kw):
        state.calls.append((cmd, kw))
        if state.raises:
            raise state.raises
        if state.write:
            out = cmd[cmd.index("--output") + 1] + ".3dshapes"
            os.makedirs(out)
            shutil.copy(FIXTURE, os.path.join(out, "BOX.wrl"))
        return subprocess.CompletedProcess(cmd, state.rc, state.stdout, state.stderr)

    monkeypatch.setattr(view_parts.subprocess, "run", run)
    return state


def test_lcsc_serves_wrl_and_caches(server, easyeda):  # noqa: F811
    resp, data = call(server, "/api/v1/parts/model?lcsc=C7593")
    assert resp.status == 200 and resp.getheader("Content-Type") == "model/vrml" and data == WRL
    with open(os.path.join(view_parts.DETAIL_CACHE, "C7593.wrl"), "rb") as fh:
        assert fh.read() == WRL
    resp, data = call(server, "/api/v1/parts/model?lcsc=C7593")
    assert resp.status == 200 and data == WRL
    assert len(easyeda.calls) == 1
    assert easyeda.calls[0][1]["timeout"] > 0
    assert "--3d" in easyeda.calls[0][0]


@pytest.mark.parametrize("code", ["C12", "X7593", "C7593/../x", "C7593%2F..%2Fx"])
def test_lcsc_rejects_bad_codes_without_process(server, easyeda, code):  # noqa: F811
    resp, data = call(server, "/api/v1/parts/model?lcsc=" + code)
    assert resp.status == 400
    err(data)
    assert easyeda.calls == []


def test_timeout_is_a_json_error(server, easyeda):  # noqa: F811
    easyeda.raises = subprocess.TimeoutExpired("easyeda2kicad", 120)
    resp, data = call(server, "/api/v1/parts/model?lcsc=C7593")
    assert resp.status != 200
    err(data)


def test_missing_tool_names_easyeda2kicad(server, easyeda):  # noqa: F811
    easyeda.raises = FileNotFoundError("easyeda2kicad")
    resp, data = call(server, "/api/v1/parts/model?lcsc=C7593")
    assert resp.status != 200 and "easyeda2kicad" in err(data)


def test_no_wrl_or_no_3d_model_is_404(server, easyeda):  # noqa: F811
    easyeda.write = False
    resp, data = call(server, "/api/v1/parts/model?lcsc=C7593")
    assert resp.status == 404 and "no 3D model" in err(data)
    easyeda.rc, easyeda.stderr = 1, "ERROR: No 3D model available for this component"
    resp, data = call(server, "/api/v1/parts/model?lcsc=C7594")
    assert resp.status == 404 and "no 3D model" in err(data)


def test_other_failure_is_502_with_stderr_tail(server, easyeda):  # noqa: F811
    easyeda.write, easyeda.rc, easyeda.stderr = False, 2, "x" * 500 + "boom: network down"
    resp, data = call(server, "/api/v1/parts/model?lcsc=C7593")
    assert resp.status == 502 and "boom: network down" in err(data)
    assert not os.path.exists(os.path.join(view_parts.DETAIL_CACHE, "C7593.wrl"))


# ---- footprints ------------------------------------------------------------ #

MOD = '(footprint "%s"\n\t(model "%s"\n\t\t(offset (xyz 0 0 0))))\n'


@pytest.fixture
def kicad(monkeypatch, server, tmp_path):  # noqa: F811
    d3 = tmp_path / "3dmodels"
    (d3 / "Lib.3dshapes").mkdir(parents=True)
    shutil.copy(FIXTURE, d3 / "Lib.3dshapes" / "Box.wrl")
    (d3 / "Lib.3dshapes" / "Only.step").write_bytes(b"ISO-10303")
    secret = tmp_path / "secret.wrl"
    secret.write_bytes(b"SECRET")
    os.symlink(secret, d3 / "Lib.3dshapes" / "Link.wrl")
    monkeypatch.setenv("NETLOOM_KICAD_3DMODEL_DIR", str(d3))
    pretty = os.path.join(server.proj, "lib.pretty")
    os.makedirs(pretty)
    with open(os.path.join(server.proj, "fp-lib-table"), "w") as fh:
        fh.write('(fp_lib_table\n  (lib (name "T")(type "KiCad")(uri "${KIPRJMOD}/lib.pretty")'
                 '(options "")(descr ""))\n)\n')

    def add(name, model=None):
        body = (MOD % (name, model)) if model else '(footprint "%s")\n' % name
        with open(os.path.join(pretty, name + ".kicad_mod"), "w") as fh:
            fh.write(body)
    add("Good", "${KICAD9_3DMODEL_DIR}/Lib.3dshapes/Box.wrl")
    add("Sys", "${KISYS3DMOD}/Lib.3dshapes/Box.wrl")
    add("NoModel")
    add("Missing", "${KICAD9_3DMODEL_DIR}/Lib.3dshapes/Nope.wrl")
    add("Step", "${KICAD9_3DMODEL_DIR}/Lib.3dshapes/Only.step")
    add("Dots", "${KICAD9_3DMODEL_DIR}/../secret.wrl")
    add("Abs", str(secret))
    add("Sym", "${KICAD9_3DMODEL_DIR}/Lib.3dshapes/Link.wrl")
    return server


@pytest.mark.parametrize("name", ["Good", "Sys"])
def test_fp_serves_wrl_from_3d_folder(kicad, name):
    resp, data = call(kicad, "/api/v1/parts/model?fp=T:" + name)
    assert resp.status == 200 and resp.getheader("Content-Type") == "model/vrml" and data == WRL


@pytest.mark.parametrize("name", ["NoModel", "Missing", "Step"])
def test_fp_without_wrl_is_404(kicad, name):
    resp, data = call(kicad, "/api/v1/parts/model?fp=T:" + name)
    assert resp.status == 404 and "no 3D model" in err(data)


def test_unknown_fp_404_and_malformed_400(kicad):
    assert call(kicad, "/api/v1/parts/model?fp=T:Nope")[0].status == 404
    assert call(kicad, "/api/v1/parts/model?fp=Nope:Good")[0].status == 404
    for bad in ("Good", "T:../x", "T:a/b"):
        resp, data = call(kicad, "/api/v1/parts/model?fp=" + bad)
        assert resp.status == 400
        err(data)


@pytest.mark.parametrize("name", ["Dots", "Abs", "Sym"])
def test_fp_cannot_escape_3d_folder(kicad, name):
    resp, data = call(kicad, "/api/v1/parts/model?fp=T:" + name)
    assert resp.status != 200 and b"SECRET" not in data
    err(data)


def test_fp_step_uses_sibling_wrl(kicad):
    d3 = os.environ["NETLOOM_KICAD_3DMODEL_DIR"]
    shutil.copy(FIXTURE, os.path.join(d3, "Lib.3dshapes", "Only.wrl"))
    resp, data = call(kicad, "/api/v1/parts/model?fp=T:Step")
    assert resp.status == 200 and data == WRL


def test_real_easyeda2kicad(tmp_path, monkeypatch):
    if not shutil.which("easyeda2kicad") or not os.path.isfile(FIXTURE):
        pytest.skip("easyeda2kicad is not installed or the WRL fixture is absent")
    monkeypatch.setattr(view_parts, "DETAIL_CACHE", str(tmp_path))
    try:
        data = view_parts.lcsc_model("C7593")
    except view_parts.PartsError as exc:
        pytest.skip("real easyeda2kicad run unavailable: %s" % exc)
    assert data.startswith(b"#VRML")
