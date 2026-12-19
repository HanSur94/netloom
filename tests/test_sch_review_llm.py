"""The model pass of the schematic review, the review API and dismissals."""
import hashlib
import http.client
import json
import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent_core  # noqa: E402
import sch_review  # noqa: E402
import sch_review_llm  # noqa: E402
import view_review  # noqa: E402
from test_view_api_v1 import server  # noqa: E402,F401  (fixture)

DEMO = os.path.join(ROOT, "demos", "blinker555")
GOOD = {"ref": "U1", "severity": "warning", "text": "CTRL pin 5 needs 10 nF to ground (page 7, Table 3)",
        "fix_prompt": "Add a 10 nF capacitor from U1 pin 5 to GND", "datasheet_checked": True}


@pytest.fixture
def proj(tmp_path):
    dest = str(tmp_path / "blinker555")
    shutil.copytree(DEMO, dest)
    return dest


def snapshot(folder):
    out = {}
    for base, _dirs, files in os.walk(folder):
        for name in files:
            path = os.path.join(base, name)
            with open(path, "rb") as fh:
                out[os.path.relpath(path, folder)] = hashlib.sha1(fh.read()).hexdigest()
    return out


def sch(proj):
    return os.path.join(proj, "blinker555.kicad_sch")


def answer(content):
    return lambda messages, tools: {"content": content if isinstance(content, str)
                                    else json.dumps(content)}


def test_well_formed_findings_join_the_deterministic_ones(proj):
    before = snapshot(proj)
    out = sch_review.review(sch(proj), proj, complete=answer([GOOD]), execute=serve())
    checks =[f for f in out["findings"] if f["source"] == "check"]
    llm = [f for f in out["findings"] if f["source"] == "llm"]
    assert checks == [dict(f, source="check") for f in sch_review.review_schematic(sch(proj))]
    assert len(llm) == 1 and out["errors"] == [] and out["llm"] == "ok"
    for field in ("ref", "severity", "text", "fix_prompt", "datasheet_checked", "items", "file"):
        assert field in llm[0]
    assert llm[0]["datasheet_checked"] is False     # no datasheet was read in this request
    assert snapshot(proj) == before                 # nothing written, nothing created


@pytest.mark.parametrize("content,reason", [
    ("the circuit looks fine", "not JSON"),
    ({"findings": []}, "not a JSON array"),
    ([{k: v for k, v in GOOD.items() if k != "fix_prompt"}], "no fix_prompt"),
    ([dict(GOOD, text=5)], "text must be"),
    ([dict(GOOD, datasheet_checked="yes")], "datasheet_checked must be"),
    ([dict(GOOD, severity="fatal")], "unknown severity"),
    ([dict(GOOD, ref="U99")], "not a part of this schematic"),
    ([GOOD, "x"], "not an object"),
])
def test_malformed_answers_become_errors_never_findings(proj, content, reason):
    out = sch_review.review(sch(proj), proj, complete=answer(content))
    assert all(f["source"] == "check" for f in out["findings"]) and out["findings"]
    assert [e["ref"] for e in out["errors"]] == ["U1"] and reason in out["errors"][0]["reason"]


def test_no_model_failed_model_and_switched_off(proj, monkeypatch):
    monkeypatch.setattr(agent_core, "llm_config", lambda: None)
    out = sch_review.review(sch(proj), proj)
    assert out["llm"] == "skipped" and out["errors"] == [] and out["findings"]

    def down(messages, tools):
        raise agent_core.AgentError("LLM call failed: timed out")
    out = sch_review.review(sch(proj), proj, complete=down)
    assert out["findings"] and "timed out" in out["errors"][0]["reason"]
    out = sch_review.review(sch(proj), proj, llm=False, complete=down)
    assert out["llm"] == "off" and out["errors"] == []


def without_value(proj):
    """U1 with neither MPN/LCSC nor a usable Value: nothing to prefetch a datasheet for."""
    path = sch(proj)
    text = open(path).read()
    old = '(property "Value" "NE555"'
    at = text.index(old, text.index('(property "Reference" "U1"'))
    open(path, "w").write(text[:at] + '(property "Value" "~"' + text[at + len(old):])


def test_only_read_only_tools_one_request_per_ic_and_datasheet_flag(proj):
    without_value(proj)
    seen, executed = [], []
    replies = [{"content": "", "tool_calls": [
        {"id": "1", "function": {"name": "model_sch_delete-items", "arguments": "{\"ids\": []}"}},
        {"id": "2", "function": {"name": "doc_read", "arguments": "{\"file\": \"NE555\", \"pages\": [7]}"}}]},
        {"content": json.dumps([dict(GOOD, datasheet="NE555", page=7)])}]

    def complete(messages, tools):
        seen.append((messages[1]["content"], {t["function"]["name"] for t in tools}))
        return replies.pop(0)

    def execute(project_dir, name, arguments, read_only=False):
        executed.append((name, read_only))
        if name == "doc.read":
            return {"ok": True, "returned": [7], "text": [{"page": 7, "text": "Table 3"}]}
        return agent_core.execute_tool(project_dir, name, arguments, read_only=read_only)

    out = sch_review.review(sch(proj), proj, complete=complete, execute=execute)
    offered = seen[0][1]
    assert offered == {n.replace(".", "_") for n in agent_core.ASK_TOOLS}
    assert not any(n.startswith(("model_sch_", "model_pcb_", "design_place", "design_import",
                                 "design_new", "run_export")) and n != "model_list-items"
                   for n in offered)
    # a tool outside the offered set is passed on as sent and refused by the dispatcher
    assert executed == [("model_sch_delete-items", True), ("doc.read", True)]
    assert len({text for text, _ in seen}) == 1 and seen[0][0].startswith("IC U1")
    llm = [f for f in out["findings"] if f["source"] == "llm"]
    assert llm[0]["datasheet_checked"] is True       # a page was read in this request


def test_a_write_tool_is_refused_in_the_pass(proj):
    out = agent_core.execute_tool(proj, "model.sch.delete-items", {"ids": []}, read_only=True)
    assert not out["ok"] and "read-only" in out["error"]


# ---- datasheet page citations ---------------------------------------------- #

PDF = os.path.join(ROOT, "tests", "fixtures", "part_extract", "ne555.pdf")
PHRASES = ["typical application", "input capacitor", "output capacitor",
           "decoupling", "recommended", "layout"]


def serve(pages=None, datasheet=None, log=None):
    """a fake execute: parts.datasheet / doc.search / doc.read over `pages`."""
    import doc_tools
    if pages is None:
        import tempfile
        copy = os.path.join(tempfile.mkdtemp(), "ne555.pdf")   # the text cache lands beside the PDF
        shutil.copy(PDF, copy)
        pages = doc_tools.document(copy)["pages"]

    def execute(project_dir, name, arguments, read_only=False):
        if log is not None:
            log.append((name, dict(arguments)))
        if name == "parts.datasheet":
            if isinstance(datasheet, Exception):
                raise datasheet
            return datasheet or {"ok": True, "mpn": "NE555", "lcsc": None, "file": "NE555.pdf",
                                 "pages": len(pages), "outline": []}
        if name == "doc.search":
            hits, _ = doc_tools.search_pages(pages, arguments["query"])
            return {"ok": True, "file": "NE555.pdf", "pages": len(pages), "hits": hits}
        if name == "doc.read":
            return {"ok": True, "returned": arguments["pages"],
                    "text": [{"page": n, "text": pages[n - 1]} for n in arguments["pages"]]}
        return {"ok": False, "error": "not served"}
    return execute


def searching(finding, first=None):
    """a fake model: doc_search CONT, then answer with `finding`; keeps the first message."""
    replies = [{"content": "", "tool_calls": [
        {"id": "1", "function": {"name": "doc_search",
                                 "arguments": "{\"file\": \"NE555.pdf\", \"query\": \"CONT\"}"}}]},
        {"content": json.dumps([finding])}]

    def complete(messages, tools):
        if first is not None and not first:
            first.append(messages[1]["content"])
        return replies.pop(0)
    return complete


def llm_of(out):
    return [f for f in out["findings"] if f["source"] == "llm"]


def test_a_cited_page_the_model_was_shown_keeps_the_flag(proj):
    out = sch_review.review(sch(proj), proj, complete=searching(dict(GOOD, datasheet="NE555", page=2)),
                            execute=serve())
    found = llm_of(out)[0]
    assert out["errors"] == []
    assert (found["ref"], found["datasheet"], found["page"], found["datasheet_checked"]) == \
        ("U1", "NE555", 2, True)


def test_a_page_nobody_showed_drops_the_flag_and_the_page(proj):
    without_value(proj)
    out = sch_review.review(sch(proj), proj, complete=searching(dict(GOOD, datasheet="NE555", page=3)),
                            execute=serve())
    found = llm_of(out)[0]
    assert found["datasheet_checked"] is False and found["page"] is None


@pytest.mark.parametrize("extra", [{}, {"page": None}])
def test_a_checked_finding_without_a_page_is_not_checked(proj, extra):
    out = sch_review.review(sch(proj), proj, complete=searching(dict(GOOD, datasheet="NE555", **extra)),
                            execute=serve())
    assert llm_of(out)[0]["datasheet_checked"] is False and llm_of(out)[0]["page"] is None


def test_datasheet_and_page_are_optional_but_typed(proj):
    out = sch_review.review(sch(proj), proj, complete=answer([GOOD]))
    assert out["errors"] == [] and llm_of(out)[0]["page"] is None and llm_of(out)[0]["datasheet"] == ""
    for bad, reason in (({"datasheet": 5}, "datasheet must be"), ({"page": "2"}, "page must be"),
                        ({"page": 2.5}, "page must be"), ({"page": True}, "page must be")):
        out = sch_review.review(sch(proj), proj, complete=answer([dict(GOOD, **bad)]))
        assert [e["ref"] for e in out["errors"]] == ["U1"] and reason in out["errors"][0]["reason"]


def with_mpn(proj, field="MPN", value="NE555"):
    path = sch(proj)
    with open(path) as fh:
        text = fh.read()
    marker = '(property "Footprint"'
    at = text.index(marker, text.index('(property "Reference" "U1"'))
    text = text[:at] + '(property "%s" "%s" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))\n    ' % (
        field, value) + text[at:]
    with open(path, "w") as fh:
        fh.write(text)


def test_prefetch_puts_the_hits_with_pages_in_the_first_message(proj):
    with_mpn(proj)
    pages = ["intro", "x", "Use a decoupling capacitor of 100 nF near VCC.", "the end"]
    log, first = [], []
    out = sch_review.review(sch(proj), proj, complete=searching(dict(GOOD, datasheet="NE555", page=3), first),
                            execute=serve(pages, log=log))
    assert "page 3" in first[0] and "decoupling capacitor of 100 nF" in first[0]
    assert [n for n, _ in log[:7]] == ["parts.datasheet"] + ["doc.search"] * 6
    assert [a["query"] for n, a in log[1:7]] == PHRASES
    assert llm_of(out)[0]["datasheet_checked"] is True       # page 3 came from the prefetch


def test_without_mpn_or_lcsc_the_value_is_looked_up_as_mpn(proj):
    # the demo U1 has only Value NE555: the datasheet must still be fetched and shown
    log, first = [], []
    out = sch_review.review(sch(proj), proj, complete=searching(dict(GOOD, datasheet="NE555", page=2), first),
                            execute=serve(log=log))
    assert log[0] == ("parts.datasheet", {"mpn": "NE555"})
    assert "page 2" in first[0] and "Datasheet NE555" in first[0]
    assert llm_of(out)[0]["datasheet_checked"] is True


def test_no_prefetch_when_value_is_empty(proj):
    without_value(proj)
    log = []
    sch_review.review(sch(proj), proj, complete=answer([]), execute=serve(log=log))
    assert log == []


def test_pages_without_extractable_text_are_not_shown_and_not_checked(proj):
    with_mpn(proj)
    first = []
    replies = [{"content": json.dumps([dict(GOOD, datasheet="NE555", page=1)])}]

    def complete(messages, tools):
        first.append(messages[1]["content"])
        return replies.pop(0)
    out = sch_review.review(sch(proj), proj, complete=complete, execute=serve(pages=["", "", ""]))
    assert out["errors"] == []
    assert "page 1:" not in first[0] and "Datasheet" not in first[0]
    assert llm_of(out)[0]["datasheet_checked"] is False and llm_of(out)[0]["page"] is None


def test_a_page_the_model_read_itself_without_text_is_not_checked(proj):
    with_mpn(proj)
    replies = [{"content": "", "tool_calls": [
        {"id": "1", "function": {"name": "doc_read",
                                 "arguments": "{\"file\": \"NE555.pdf\", \"pages\": [2]}"}}]},
        {"content": json.dumps([dict(GOOD, datasheet="NE555", page=2)])}]
    out = sch_review.review(sch(proj), proj, complete=lambda m, t: replies.pop(0),
                            execute=serve(pages=["", "", ""]))
    assert out["errors"] == []
    assert llm_of(out)[0]["datasheet_checked"] is False and llm_of(out)[0]["page"] is None


def test_lcsc_is_the_fallback_identifier(proj):
    with_mpn(proj, "LCSC", "C7593")
    log = []
    sch_review.review(sch(proj), proj, complete=answer([]), execute=serve(log=log))
    assert log[0] == ("parts.datasheet", {"lcsc": "C7593"})


@pytest.mark.parametrize("failure", [
    {"ok": False, "error": "no datasheet found"}, RuntimeError("network down")])
def test_a_failing_datasheet_fetch_never_breaks_the_review(proj, failure):
    with_mpn(proj)
    out = sch_review.review(sch(proj), proj, complete=searching(dict(GOOD, datasheet="NE555", page=2)),
                            execute=serve(datasheet=failure))
    assert out["errors"] == [] and len(llm_of(out)) == 1
    # doc_search itself still works in the fake, so page 2 was shown by the model: only the prefetch failed
    assert llm_of(out)[0]["datasheet_checked"] is True
    out = sch_review.review(sch(proj), proj, complete=answer([dict(GOOD, datasheet="NE555", page=2)]),
                            execute=serve(datasheet=failure))
    assert out["errors"] == [] and llm_of(out)[0]["datasheet_checked"] is False


def test_prefetch_tolerates_a_datasheet_result_without_ok_flag(proj):
    with_mpn(proj)
    first = []
    sch_review.review(sch(proj), proj, complete=searching(dict(GOOD, datasheet="NE555", page=3), first),
                      execute=serve(["a", "b", "decoupling here"],
                                    datasheet={"name": "ne555.pdf", "mpn": "NE555"}))
    assert "page 3" in first[0]


# ---- API and dismissals ---------------------------------------------------- #

def post(srv, path, body):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=60)
    conn.request("POST", path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    resp = conn.getresponse()
    data = json.loads(resp.read())
    conn.close()
    return resp.status, data


@pytest.fixture
def demo_server(server):  # noqa: F811
    shutil.copy(os.path.join(DEMO, "blinker555.kicad_sch"), os.path.join(server.proj, "b555.kicad_sch"))
    return server


def test_review_endpoint_is_read_only_and_validates_the_path(demo_server):
    srv = demo_server
    before = snapshot(srv.proj)
    status, out = post(srv, "/api/v1/sch/review", {"file": "b555.kicad_sch", "llm": False})
    assert status == 200 and out["file"] == "b555.kicad_sch" and out["llm"] == "off"
    assert out["findings"] and all(len(f["id"]) == 12 and not f["dismissed"] for f in out["findings"])
    assert len({f["id"] for f in out["findings"]}) == len(out["findings"])
    assert snapshot(srv.proj) == before and not os.path.exists(os.path.join(srv.proj, ".netloom"))
    assert post(srv, "/api/v1/sch/review", {"file": "../x.kicad_sch"})[0] == 400
    assert post(srv, "/api/v1/sch/review", {"file": "nope.kicad_sch"})[0] == 404
    with open(os.path.join(srv.proj, "bad.kicad_sch"), "w") as fh:
        fh.write("(kicad_sch (broken")
    assert post(srv, "/api/v1/sch/review", {"file": "bad.kicad_sch", "llm": False})[0] == 422


def test_model_errors_still_answer_200_with_the_checks(demo_server, monkeypatch):
    def down(messages, tools):
        raise agent_core.AgentError("LLM call failed: boom")
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "m"))
    monkeypatch.setattr(agent_core, "chat_complete", down)
    status, out = post(demo_server, "/api/v1/sch/review", {"file": "b555.kicad_sch"})
    assert status == 200 and out["findings"] and "boom" in out["errors"][0]["reason"]


def test_dismiss_survives_reruns_and_can_be_restored(demo_server):
    srv = demo_server
    body = {"file": "b555.kicad_sch", "llm": False}
    first = post(srv, "/api/v1/sch/review", body)[1]["findings"][0]
    key = {k: first[k] for k in ("ref", "severity", "text")}
    status, out = post(srv, "/api/v1/sch/review/dismiss", {"finding": key})
    assert status == 200 and out == {"ok": True, "id": first["id"], "dismissed": True}
    again = post(srv, "/api/v1/sch/review", body)[1]
    assert [f["dismissed"] for f in again["findings"] if f["id"] == first["id"]] == [True]
    assert again["dismissed"] == 1
    assert view_review.finding_id(dict(key, text=key["text"] + "!")) != first["id"]
    post(srv, "/api/v1/sch/review/dismiss", {"finding": key, "restore": True})
    assert post(srv, "/api/v1/sch/review", body)[1]["dismissed"] == 0
    assert post(srv, "/api/v1/sch/review/dismiss", {"finding": {"ref": "U1"}})[0] == 400
    for junk in ("", "{not json", "[]"):
        with open(os.path.join(srv.proj, ".netloom", "review.json"), "w") as fh:
            fh.write(junk)
        assert post(srv, "/api/v1/sch/review", body)[1]["dismissed"] == 0


def test_first_message_shows_page_openings_when_no_prefetch_phrase_hits(proj):
    with_mpn(proj)
    first = []
    # the real ne555.pdf has none of the six phrases; the model cites page 2 without searching
    replies = [{"content": json.dumps([dict(GOOD, datasheet="NE555", page=2)])}]

    def complete(messages, tools):
        first.append(messages[1]["content"])
        return replies.pop(0)
    out = sch_review.review(sch(proj), proj, complete=complete, execute=serve())
    assert "NE555.pdf" in first[0] and "no hits" in first[0]
    assert "page 2: NE555 Precision Timer" in first[0] and "Pin Configuration" in first[0]
    assert llm_of(out)[0]["datasheet_checked"] is True and llm_of(out)[0]["page"] == 2
