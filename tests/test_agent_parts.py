"""parts.generate / parts.generate-revise: the agent builds a part from a datasheet
(offline: extraction stubbed, the network shut)."""

import copy
import json
import os
import re
import shutil
import socket
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core as ac  # noqa: E402
import edit_session  # noqa: E402
import part_extract  # noqa: E402
import view_partgen  # noqa: E402

PINS = json.load(open(os.path.join(ROOT, "tests", "fixtures", "part_extract",
                                   "ne555_reference.json")))["pins"]


def _rig(tmp_path, monkeypatch, result=None):
    """A project copy with a PDF attachment of thread `main`, extraction stubbed,
    and the network shut: whatever the tools do has to stay in-process."""
    proj = tmp_path / "proj"
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), str(proj))
    folder = proj / ".netloom" / "attachments" / "main"
    folder.mkdir(parents=True)
    (folder / "ne555.pdf").write_bytes(b"%PDF-1.4 stub")
    box = type("Box", (), {"calls": []})
    box.proj = str(proj)
    box.draft = {"part": "NE555", "package": "SOIC-8", "pins": copy.deepcopy(PINS)}
    box.result = result or {"ok": True, "draft": box.draft, "errors": [],
                            "warnings": ["check pin 5"]}

    def extract(part, source, progress=None, **kw):
        box.calls.append((part, source, kw))
        return copy.deepcopy(box.result)
    monkeypatch.setattr(part_extract, "extract", extract)

    def no_net(*a, **k):
        raise AssertionError("network used")
    monkeypatch.setattr(socket.socket, "connect", no_net)
    return box


def _call(box, args, mode=None, thread="main", name="parts.generate"):
    with edit_session.turn_context(thread, "t1"):
        return ac.execute_tool(box.proj, name, args,
                               **({"apply_mode": mode} if mode else {}))


def _local_parts(box):
    out = []
    for base, _dirs, files in os.walk(os.path.join(box.proj, "local-parts")):
        out += [os.path.join(base, f) for f in files]
    return sorted(out)


def test_tools_are_listed_and_allowed():
    by = {t["function"]["name"]: t["function"]["parameters"] for t in ac.tool_schemas()}
    gen, rev = by["parts.generate"], by["parts.generate-revise"]
    assert {"part", "source", "package_hint", "pages", "save"} <= set(gen["properties"])
    assert gen["required"] == ["part", "source"]
    assert {"draft", "revision", "save"} <= set(rev["properties"])
    assert rev["required"] == ["draft", "revision"]
    for name in ("parts.generate", "parts.generate-revise"):
        assert name in ac.EXTRA_TOOLS and name not in ac.ASK_TOOLS


def test_generate_from_an_attachment_offline(tmp_path, monkeypatch):
    box = _rig(tmp_path, monkeypatch)
    for pin in box.draft["pins"]:  # the datasheet pages the extraction found the pins on
        pin["page"] = 3 if int(pin["number"]) <= 4 else 4
    out = _call(box, {"part": "NE555", "source": "ne555.pdf", "pages": [3],
                      "package_hint": "SOIC-8"})
    assert out["ok"] is True, out
    assert out["part"] == "NE555" and out["package"] == "SOIC-8"
    assert out["pin_count"] == 8 == len(out["pins"])
    assert out["errors"] == [] and isinstance(out["warnings"], list)
    assert out["saved"] is False and out["draft_ref"]
    assert box.calls[0][2] == {"package_hint": "SOIC-8", "pages": [3]}
    assert out["pin_pages"] == {str(n): 3 if n <= 4 else 4 for n in range(1, 9)}
    assert out["pages"] == [3, 4]
    # the draft_ref is the extraction job id (12 hex chars) that holds this draft
    assert isinstance(out["draft_ref"], str)
    assert re.fullmatch(r"[0-9a-f]{12}", out["draft_ref"])
    assert view_partgen.status(out["draft_ref"])["draft"]["part"] == "NE555"
    assert not _local_parts(box)


def test_refused_extraction_is_a_tool_error_and_changes_nothing(tmp_path, monkeypatch):
    box = _rig(tmp_path, monkeypatch, {"ok": False, "error": "the datasheet gives no pin table"})
    before = _local_parts(box)
    out = _call(box, {"part": "NE555", "source": "ne555.pdf", "save": True}, "all")
    assert out["ok"] is False and "no pin table" in out["error"]
    assert _local_parts(box) == before
    bad = _call(box, {"part": "NE555", "source": "nope.pdf"})
    assert bad["ok"] is False and "nope.pdf" in bad["error"]


@pytest.mark.parametrize("mode", [None, "review"])
def test_review_mode_never_saves(tmp_path, monkeypatch, mode):
    box = _rig(tmp_path, monkeypatch)
    out = _call(box, {"part": "NE555", "source": "ne555.pdf", "save": True}, mode)
    assert out["ok"] is True and out["saved"] is False
    assert "owner" in out["note"] and "lib_id" not in out
    assert not _local_parts(box)


def test_errors_block_saving_in_every_mode(tmp_path, monkeypatch):
    box = _rig(tmp_path, monkeypatch)
    # a preview-generation error that validation does not report
    real = view_partgen.preview

    def broken(body, root):
        out = real(body, root)
        out["errors"] = out["errors"] + ["preview failed: boom"]
        return out
    monkeypatch.setattr(view_partgen, "preview", broken)
    for mode in ("review", "small", "all"):
        out = _call(box, {"part": "NE555", "source": "ne555.pdf", "save": True}, mode)
        assert out["ok"] is True and out["saved"] is False
        assert "preview failed: boom" in out["errors"] and not _local_parts(box)
    # validation errors of the draft itself
    monkeypatch.setattr(view_partgen, "preview", real)
    box.result = {"ok": True, "draft": dict(box.draft, pins=[dict(p, number=1) for p in box.draft["pins"]]),
                  "errors": [], "warnings": []}
    for mode in ("small", "all"):
        out = _call(box, {"part": "NE555", "source": "ne555.pdf", "save": True}, mode)
        assert out["saved"] is False and out["errors"] and not _local_parts(box)


def test_save_in_small_mode_then_place_the_symbol(tmp_path, monkeypatch):
    from netloomcore import library
    from netloomcore.schematic import document as sd
    box = _rig(tmp_path, monkeypatch)
    out = _call(box, {"part": "NE555", "source": "ne555.pdf", "save": True}, "small")
    assert out["ok"] is True and out["saved"] is True, out
    assert out["lib_id"].startswith("parts:") and out["footprint"].startswith("parts:")
    assert "saved" in out["note"] and _local_parts(box)
    if library.system_dir() is None:
        pytest.skip("KiCad symbol libraries not installed")
    placed = ac.execute_tool(box.proj, "design.place-symbol",
                             {"lib_id": out["lib_id"], "at": [150, 100],
                              "footprint": out["footprint"]}, apply_mode="small")
    assert placed["ok"] is True, placed
    doc, _ = sd.load_document(os.path.join(box.proj, "rc_led.kicad_sch"))
    assert any(s["ref"] == placed["reference"] for s in doc["symbols"])


def test_cached_datasheet_and_revise(tmp_path, monkeypatch):
    box = _rig(tmp_path, monkeypatch)
    sheets = os.path.join(box.proj, ".netloom", "datasheets")
    os.makedirs(sheets)
    with open(os.path.join(sheets, "ne555.pdf"), "wb") as fh:
        fh.write(b"%PDF-1.4 cached")
    out = _call(box, {"part": "NE555", "source": "ne555.pdf"}, thread=None)
    assert out["ok"] is True, out
    assert box.calls[0][1].endswith(os.path.join("datasheets", "ne555.pdf"))
    # revise by reference: a field correction, no extraction
    pins = [dict(p, name="GND2") if p["number"] == 1 else p for p in out["draft"]["pins"]]
    rev = _call(box, {"draft": out["draft_ref"], "revision": {"pins": pins}},
                name="parts.generate-revise")
    assert rev["ok"] is True, rev
    assert any(p["name"] == "GND2" for p in rev["pins"])
    assert rev["draft_ref"] and rev["pin_count"] == 8 and len(box.calls) == 1
    # revise inline with a fresh extraction of other pages
    again = _call(box, {"draft": rev["draft"],
                        "revision": {"pages": [4], "source": "ne555.pdf"}},
                  name="parts.generate-revise", thread=None)
    assert again["ok"] is True, again
    assert box.calls[1][2] == {"pages": [4]}
    bad = _call(box, {"draft": "0123456789ab", "revision": {}}, name="parts.generate-revise")
    assert bad["ok"] is False


def test_revise_saves_only_in_apply_modes(tmp_path, monkeypatch):
    box = _rig(tmp_path, monkeypatch)
    first = _call(box, {"part": "NE555", "source": "ne555.pdf"})
    args = {"draft": first["draft_ref"], "revision": {"package": "SOIC-8"}, "save": True}
    assert _call(box, args, "review", name="parts.generate-revise")["saved"] is False
    assert not _local_parts(box)
    out = _call(box, args, "all", name="parts.generate-revise")
    assert out["saved"] is True and out["lib_id"].startswith("parts:")
