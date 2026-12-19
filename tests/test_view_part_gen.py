"""Part generator API: job, preview, save (offline, faked extraction)."""

import base64
import copy
import json
import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, ROOT)

import part_extract  # noqa: E402
import view_partgen as vp  # noqa: E402

REF = json.load(open(os.path.join(ROOT, "tests", "fixtures", "part_extract",
                                  "ne555_reference.json")))["pins"]


def draft(package="SOIC-8"):
    return {"part": "NE555", "package": package, "pins": copy.deepcopy(REF)}


def wait(job):
    for _ in range(200):
        out = vp.status(job)
        if out["status"] != "running":
            return out
        time.sleep(0.02)
    raise AssertionError("job did not end")


@pytest.fixture
def fake_extract(monkeypatch):
    box = type("Box", (), {"calls": [], "result": {"ok": True, "draft": draft(),
                                                    "errors": [], "warnings": ["look again"]},
                           "hold": None})

    def extract(part, source, progress=None):
        box.calls.append((part, source, os.path.isfile(source) and open(source, "rb").read()))
        progress({"step": "fetch", "text": "reading"})
        if box.hold is not None:
            box.hold.wait(5)
        progress({"step": "ask", "text": "asking"})
        return box.result
    monkeypatch.setattr(part_extract, "extract", extract)
    return box


def test_a_url_job_runs_in_the_background(fake_extract):
    import threading
    fake_extract.hold = threading.Event()
    job = vp.start({"part": " NE555 ", "url": "https://example.com/ne555.pdf"})["job"]
    for _ in range(100):
        mid = vp.status(job)
        if mid["log"]:
            break
        time.sleep(0.01)
    assert mid["status"] == "running" and mid["log"] == [{"step": "fetch", "text": "reading"}]
    assert "draft" not in mid
    fake_extract.hold.set()
    out = wait(job)
    assert out["status"] == "done" and out["draft"]["pins"] == REF
    assert [r["step"] for r in out["log"]] == ["fetch", "ask"] and out["warnings"] == ["look again"]
    assert fake_extract.calls[0][:2] == ("NE555", "https://example.com/ne555.pdf")


def test_an_upload_reaches_the_extractor_and_is_removed(fake_extract):
    blob = b"%PDF-1.4 " + os.urandom(3 * 1024 * 1024)            # several MB
    job = vp.start({"part": "NE555", "name": "../ne555.PDF",
                    "data": base64.b64encode(blob).decode()})["job"]
    assert wait(job)["status"] == "done"
    _part, path, seen = fake_extract.calls[0]
    assert seen == blob and path.endswith("source.pdf") and not os.path.exists(path)


def test_refused_requests(fake_extract, monkeypatch):
    for body, said in (({"url": "https://x/y.pdf"}, "name"),
                       ({"part": "X"}, "url or upload"),
                       ({"part": "X", "url": "file:///etc/passwd"}, "http(s)"),
                       ({"part": "X", "name": "a.exe", "data": "AAAA"}, "PDF or a PNG"),
                       ({"part": "X", "name": "a.pdf", "data": "!!!"}, "base64")):
        with pytest.raises(vp.PartGenError) as err:
            vp.start(body)
        assert said in str(err.value) and err.value.code == 400
    monkeypatch.setattr(vp, "UPLOAD_MAX", 10)
    with pytest.raises(vp.PartGenError) as err:
        vp.start({"part": "X", "name": "a.pdf", "data": base64.b64encode(b"x" * 11).decode()})
    assert err.value.code == 413 and "file over" in str(err.value)
    with pytest.raises(vp.PartGenError) as err:
        vp.status("0123456789ab")
    assert err.value.code == 404
    with pytest.raises(vp.PartGenError) as err:
        vp.status("../x")
    assert err.value.code == 400
    assert not fake_extract.calls


def test_a_failed_job_carries_the_reason_and_writes_nothing(fake_extract, tmp_path):
    fake_extract.result = {"ok": False, "error": "the model's answer does not fit the part "
                                                 "format: pins[0].type must be one of: input"}
    out = wait(vp.start({"part": "NE555", "url": "https://example.com/a.pdf"})["job"])
    assert out["status"] == "failed" and "pins[0].type" in out["reason"]
    assert "draft" not in out and not os.listdir(tmp_path)


def test_preview_returns_drawing_data_and_writes_nothing(tmp_path):
    out = vp.preview({"draft": draft()}, str(tmp_path))
    assert out["errors"] == [] and out["warnings"] == [] and out["package"] == "SOIC-8"
    sym, fp = out["symbol"], out["footprint"]
    assert sorted(p["number"] for p in sym["pins"]) == [str(i) for i in range(1, 9)]
    assert {p["name"] for p in sym["pins"]} == {p["name"] for p in REF}
    assert sym["graphics"] and len(sym["bbox"]) == 4
    assert sorted(p["number"] for p in fp["pads"]) == [str(i) for i in range(1, 9)]
    assert fp["graphics"] and fp["courtyard"]
    assert out["dims"]["pad_count"] == 8 and out["dims_source"] == "table"
    assert not os.listdir(tmp_path)


def test_edits_change_the_preview(tmp_path):
    edited = draft()
    edited["pins"][2].update(name="OUT", type="tri_state")
    sym = vp.preview({"draft": edited}, str(tmp_path))["symbol"]
    pin = next(p for p in sym["pins"] if p["number"] == "3")
    assert pin["name"] == "OUT" and pin["type"] == "tri_state"
    soic = vp.preview({"draft": draft()}, str(tmp_path))["footprint"]
    dip = vp.preview({"draft": draft("DIP-8")}, str(tmp_path))["footprint"]
    assert {p["type"] for p in soic["pads"]} == {"smd"}
    assert {p["type"] for p in dip["pads"]} == {"thru_hole"}


def test_preview_reports_findings(tmp_path):
    short = draft()
    short["pins"].pop()
    out = vp.preview({"draft": short}, str(tmp_path))
    assert any("7 pin(s)" in w and "8 pad(s)" in w for w in out["warnings"])
    assert out["symbol"] and out["footprint"]
    dup = draft()
    dup["pins"][1]["number"] = 1
    assert any("duplicate" in e for e in vp.preview({"draft": dup}, str(tmp_path))["errors"])
    broken = vp.preview({"draft": {"part": "X", "pins": "no"}}, str(tmp_path))
    assert broken["errors"] and broken["symbol"] is None
    with pytest.raises(vp.PartGenError):
        vp.preview({"draft": 3}, str(tmp_path))


def test_save_writes_and_registers_the_part(tmp_path):
    warn = draft()
    warn["pins"].pop()                                   # a warning only: still saved
    out = vp.save({"draft": warn}, str(tmp_path))
    assert out["lib_id"] == "parts:NE555" and out["footprint"] == "parts:SOIC-8"
    local = tmp_path / "local-parts"
    assert '(symbol "NE555"' in (local / "parts.kicad_sym").read_text()
    assert (local / "parts.pretty" / "SOIC-8.kicad_mod").is_file()
    assert json.loads((local / "parts-index.json").read_text())["NE555"]["symbols"] == ["NE555"]
    for table in ("sym-lib-table", "fp-lib-table"):
        assert '(name "parts")' in (tmp_path / table).read_text()
    with pytest.raises(vp.PartGenError) as err:           # the server stays up
        vp.save({"draft": draft()}, str(tmp_path))
    assert err.value.code == 409 and "already exists" in str(err.value)


def test_save_refuses_errors_and_writes_nothing(tmp_path):
    dup = draft()
    dup["pins"][1]["number"] = 1
    for bad in (dup, {"part": "X", "pins": []}):
        with pytest.raises(vp.PartGenError) as err:
            vp.save({"draft": bad}, str(tmp_path))
        assert err.value.code == 422
    assert not os.listdir(tmp_path)


PDF = b"%PDF-1.4\nfake datasheet\n%%EOF\n"


def _sym(root):
    return (root / "local-parts" / "parts.kicad_sym").read_text()


def _sheet(root, name="NE555.pdf"):
    return root / ".netloom" / "datasheets" / name


def test_save_with_a_url_downloads_into_the_cache(tmp_path, monkeypatch):
    import datasheet
    seen = []

    def download(url, dest):
        seen.append(url)
        open(dest, "wb").write(PDF)
        return dest
    monkeypatch.setattr(datasheet, "download", download)
    url = "https://example.com/ne555.pdf"
    vp.save({"draft": draft(), "url": url}, str(tmp_path))
    assert seen == [url] and _sheet(tmp_path).read_bytes() == PDF
    assert datasheet.cached(str(tmp_path), mpn="NE555")
    assert '(property "Datasheet" "%s"' % url in _sym(tmp_path)


def test_save_with_an_upload_stores_the_file_unchanged(tmp_path):
    data = base64.b64encode(PDF).decode()
    vp.save({"draft": draft(), "name": "sheet.pdf", "data": data}, str(tmp_path))
    assert _sheet(tmp_path).read_bytes() == PDF
    assert '(property "Datasheet" ".netloom/datasheets/NE555.pdf"' in _sym(tmp_path)


def test_save_with_a_cached_ref_indexes_it_under_the_part(tmp_path):
    import datasheet
    folder = tmp_path / ".netloom" / "datasheets"
    folder.mkdir(parents=True)
    (folder / "other.pdf").write_bytes(PDF)
    vp.save({"draft": draft(), "cached": "other.pdf"}, str(tmp_path))
    assert datasheet.cached(str(tmp_path), mpn="NE555")["name"] == "NE555.pdf"
    assert _sheet(tmp_path).read_bytes() == PDF
    assert '(property "Datasheet" ".netloom/datasheets/NE555.pdf"' in _sym(tmp_path)


def test_a_failing_datasheet_source_saves_nothing(tmp_path, monkeypatch):
    import datasheet

    def refuse(url, dest):
        raise datasheet.DatasheetError("the datasheet link does not return a PDF", 415)
    monkeypatch.setattr(datasheet, "download", refuse)
    bad = [{"url": "https://example.com/x.pdf"},
           {"name": "s.pdf", "data": base64.b64encode(b"not a pdf").decode()},
           {"cached": "nothere.pdf"}]
    for src in bad:
        with pytest.raises(vp.PartGenError):
            vp.save(dict(src, draft=draft()), str(tmp_path))
    assert not os.listdir(tmp_path)


def test_a_refused_part_leaves_no_datasheet_behind(tmp_path):
    dup = draft()
    dup["pins"][1]["number"] = 1
    data = base64.b64encode(PDF).decode()
    with pytest.raises(vp.PartGenError):
        vp.save({"draft": dup, "name": "s.pdf", "data": data}, str(tmp_path))
    assert not os.listdir(tmp_path)


def paged(pages=True):
    d = draft()
    if pages:
        for n, pin in enumerate(d["pins"], 1):
            pin["page"] = n
        d["dims"] = {"sources": {"pitch_mm": {"page": 7}, "body_size_mm": {"standard_table": True}}}
    return d


@pytest.fixture
def kw_extract(monkeypatch):
    box = type("Box", (), {"calls": [], "result": None})

    def extract(part, source, progress=None, **kw):
        box.calls.append((part, source, kw))
        return box.result
    monkeypatch.setattr(part_extract, "extract", extract)
    return box


def test_start_passes_hint_and_pages_only_when_given(kw_extract):
    kw_extract.result = {"ok": True, "draft": draft(), "errors": [], "warnings": []}
    wait(vp.start({"part": "X", "url": "https://e.com/a.pdf"})["job"])
    wait(vp.start({"part": "X", "url": "https://e.com/a.pdf", "package_hint": "SOT-23-5",
                   "pages": [3, 4]})["job"])
    assert kw_extract.calls[0][2] == {}
    assert kw_extract.calls[1][2] == {"package_hint": "SOT-23-5", "pages": [3, 4]}


def test_start_refuses_bad_hint_and_pages(kw_extract):
    for extra in ({"package_hint": 5}, {"package_hint": "x" * 301}, {"pages": 3}, {"pages": []},
                  {"pages": [0]}, {"pages": ["2"]}, {"pages": [True]}, {"pages": [1] * 21}):
        with pytest.raises(vp.PartGenError) as err:
            vp.start(dict({"part": "X", "url": "https://e.com/a.pdf"}, **extra))
        assert err.value.code == 400
    assert not kw_extract.calls


def test_a_field_revision_calls_no_llm_and_keeps_pages(kw_extract, tmp_path):
    old = paged()
    pins = copy.deepcopy(old["pins"])
    pins[0]["name"] = "GND2"
    pins[0]["type"] = "power_in"
    del pins[0]["page"]
    out = wait(vp.revise({"draft": old, "revision": {"pins": pins, "package": "DIP-8"}},
                         str(tmp_path))["job"])
    assert out["status"] == "done" and not kw_extract.calls and not os.listdir(tmp_path)
    assert out["draft"]["package"] == "DIP-8" and "errors" in out and "warnings" in out
    assert "page" not in out["draft"]["pins"][0] and out["draft"]["pins"][1]["page"] == 2


def test_a_page_revision_extracts_those_pages_and_keeps_old_refs(kw_extract, tmp_path):
    old = paged()
    new = draft()
    new["pins"][2]["page"] = 9
    kw_extract.result = {"ok": True, "draft": new, "errors": [], "warnings": []}
    out = wait(vp.revise({"draft": old, "revision": {"pages": [9], "url": "https://e.com/a.pdf"}},
                         str(tmp_path))["job"])
    assert kw_extract.calls[0][2] == {"pages": [9]}
    pages = [p.get("page") for p in out["draft"]["pins"]]
    assert pages[2] == 9 and pages[0] == 1 and pages[1] == 2


def test_a_page_revision_reads_a_cached_datasheet(kw_extract, tmp_path):
    root = str(tmp_path)
    (tmp_path / ".netloom" / "datasheets").mkdir(parents=True)
    (tmp_path / ".netloom" / "datasheets" / "NE555.pdf").write_bytes(PDF)
    kw_extract.result = {"ok": True, "draft": draft(), "errors": [], "warnings": []}
    wait(vp.revise({"draft": paged(), "revision": {"pages": [2], "cached": "NE555.pdf"}},
                   root)["job"])
    assert kw_extract.calls[0][1].endswith("NE555.pdf")


def test_a_failing_revision_extraction_fails_the_job(kw_extract, tmp_path):
    kw_extract.result = {"ok": False, "error": "no pin table found"}
    out = wait(vp.revise({"draft": paged(), "revision": {"pages": [2], "url": "https://e.com/a.pdf"}},
                         str(tmp_path))["job"])
    assert out["status"] == "failed" and "pin table" in out["reason"] and "draft" not in out
    assert not os.listdir(tmp_path)


def test_revise_refusals(kw_extract, tmp_path):
    for body in ({"draft": paged(), "revision": "x"}, {"draft": 1, "revision": {}},
                 {"draft": paged(), "revision": {"pages": [2]}},
                 {"draft": paged(), "revision": {"pages": [0], "url": "https://e.com/a.pdf"}}):
        with pytest.raises(vp.PartGenError) as err:
            vp.revise(body, str(tmp_path))
        assert err.value.code == 400
    assert not kw_extract.calls


def test_preview_and_save_return_the_origins(tmp_path):
    d = paged()
    out = vp.preview({"draft": d}, str(tmp_path))
    assert out["pin_pages"]["1"] == 1 and out["dim_sources"] == {
        "pitch_mm": 7, "body_size_mm": "standard table"}
    done = vp.save({"draft": d}, str(tmp_path))
    assert done["pin_pages"] == out["pin_pages"] and done["dim_sources"] == out["dim_sources"]


def test_drafts_without_page_fields_get_the_old_answers(tmp_path):
    out = vp.preview({"draft": draft()}, str(tmp_path))
    assert "pin_pages" not in out and "dim_sources" not in out
    assert set(vp.save({"draft": draft()}, str(tmp_path))) == {"ok", "lib_id", "symbol", "footprint"}


def test_unknown_endpoint():
    with pytest.raises(vp.PartGenError) as err:
        vp.post("/api/v1/parts/gen/nope", {}, "")
    assert err.value.code == 404


# ---- bundle: one zip an outside tool can read ------------------------------ #

def _bundle(root, symbol="NE555"):
    import io
    import zipfile
    name, data = vp.bundle({"symbol": symbol}, str(root))
    return name, data, zipfile.ZipFile(io.BytesIO(data))


def _saved(root):
    vp.save({"draft": draft()}, str(root))
    return root / "local-parts"


def test_bundle_holds_symbol_footprint_and_readme(tmp_path):
    import part_archive
    _saved(tmp_path)
    name, data, zf = _bundle(tmp_path)
    assert name == "NE555-bundle.zip"
    assert sorted(zf.namelist()) == ["NE555.kicad_sym", "README.txt", "SOIC-8.kicad_mod"]
    readme = zf.read("README.txt").decode()
    for phrase in ("Import Wizard", "Fusion Electronics", "KiCad 7", "may not"):
        assert phrase in readme
    staged = part_archive.stage(str(tmp_path), "NE555-bundle.zip", data)
    assert [s["name"] for s in staged["symbols"]] == ["NE555"]
    assert [f["name"] for f in staged["footprints"]] == ["SOIC-8"]
    assert staged["warnings"] == [] and staged["models"] == []


def test_bundle_symbol_library_holds_only_the_asked_symbol(tmp_path):
    import part_archive
    local = _saved(tmp_path)
    sym = local / "parts.kicad_sym"
    sym.write_text(sym.read_text().rstrip()[:-1] + '(symbol "OTHER" (property "Reference" "U" (at 0 0 0)))\n)\n')
    assert len(part_archive.symbols_in(str(sym))) == 2
    _, _, zf = _bundle(tmp_path)
    out = tmp_path / "x.kicad_sym"
    out.write_bytes(zf.read("NE555.kicad_sym"))
    assert [n for n, _, _ in part_archive.symbols_in(str(out))] == ["NE555"]


def _with_model(root, model_path):
    local = _saved(root)
    fp = local / "parts.pretty" / "SOIC-8.kicad_mod"
    fp.write_text(fp.read_text().rstrip()[:-1] + '(model "%s" (offset (xyz 0 0 0)) '
                  '(scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))\n)\n' % model_path)
    return local


def test_bundle_carries_a_project_3d_model(tmp_path):
    import part_archive
    local = _with_model(tmp_path, "$" + "{KIPRJMOD}/local-parts/parts.3dshapes/soic.step")
    (local / "parts.3dshapes").mkdir()
    (local / "parts.3dshapes" / "soic.step").write_bytes(b"STEP-DATA")
    _, data, zf = _bundle(tmp_path)
    assert zf.read("soic.step") == b"STEP-DATA"
    staged = part_archive.stage(str(tmp_path), "b.zip", data)
    assert [m["name"] for m in staged["models"]] == ["soic.step"]


def test_bundle_without_a_model_has_no_model_entry(tmp_path):
    _saved(tmp_path)
    _, _, zf = _bundle(tmp_path)
    assert not [n for n in zf.namelist() if n.endswith((".step", ".stp", ".wrl"))]


def test_bundle_leaves_out_models_outside_the_project(tmp_path):
    import shutil
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.step").write_bytes(b"SECRET")
    proj = tmp_path / "proj"
    proj.mkdir()
    for path in (str(outside / "secret.step"), "../outside/secret.step",
                 "$" + "{KIPRJMOD}/../outside/secret.step"):
        shutil.rmtree(proj / "local-parts", ignore_errors=True)
        _with_model(proj, path)
        _, data, zf = _bundle(proj)
        assert sorted(zf.namelist()) == ["NE555.kicad_sym", "README.txt", "SOIC-8.kicad_mod"]
        assert b"SECRET" not in data


def test_bundle_errors(tmp_path):
    _saved(tmp_path)
    with pytest.raises(vp.PartGenError) as err:
        vp.bundle({"symbol": "NOPE9"}, str(tmp_path))
    assert err.value.code == 404 and "NOPE9" in str(err.value)
    for bad in ({}, {"symbol": 5}, {"symbol": ""}, {"symbol": None}):
        with pytest.raises(vp.PartGenError) as err:
            vp.bundle(bad, str(tmp_path))
        assert err.value.code == 400


def test_bundle_endpoint_sends_a_zip(tmp_path):
    import io
    import view_api_v1 as api
    _saved(tmp_path)

    class H:
        def __init__(self):
            self.headers, self.wfile, self.status = {}, io.BytesIO(), None

        def send_response(self, code):
            self.status = code

        def send_header(self, k, v):
            self.headers[k] = v

        def end_headers(self):
            pass
    h = H()
    api._send_bundle(h, vp.bundle({"symbol": "NE555"}, str(tmp_path)))
    assert h.status == 200 and h.headers["Content-Type"] == "application/zip"
    assert "NE555-bundle.zip" in h.headers["Content-Disposition"]
    assert h.wfile.getvalue()[:2] == b"PK"
