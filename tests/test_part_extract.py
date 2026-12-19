"""Datasheet -> part data with a faked LLM (no network, no key)."""

import io
import json
import os
import re
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, ROOT)

import agent_core  # noqa: E402
import datasheet  # noqa: E402
import part_extract  # noqa: E402
import part_gen  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures", "part_extract")
REF = json.load(open(os.path.join(FIX, "ne555_reference.json")))["pins"]
ANSWER = open(os.path.join(FIX, "ne555_answer.json")).read()
PDF = os.path.join(FIX, "ne555.pdf")
KICAD_TIMER = "/Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols/Timer.kicad_sym"


class _Resp:
    def __init__(self, text):
        self.text = text

    def read(self):
        return json.dumps({"choices": [{"message": {"role": "assistant",
                                                    "content": self.text}}]}).encode()

    def close(self):
        pass


@pytest.fixture
def llm(monkeypatch, tmp_path):
    """A configured provider whose answers come from `llm.answers`."""
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", str(tmp_path / "settings.json"))
    for key in ("OPENROUTER_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    import settings_store
    settings_store.write({"base_url": "https://llm.example/v1", "key": "sk-test-12345678",
                          "model": "test-model"})
    box = type("Box", (), {"answers": [ANSWER], "sent": [], "urls": []})

    def fake(req, timeout=None):
        box.urls.append(req.full_url)
        box.sent.append(json.loads(req.data.decode("utf-8")))
        box.auth = req.get_header("Authorization")
        return _Resp(box.answers.pop(0))
    monkeypatch.setattr(agent_core, "_urlopen", fake)
    return box


def sym_pins(text):
    return sorted(({"number": int(num), "name": name, "type": typ} for typ, name, num in
                   re.findall(r'\(pin (\w+) line\s+\(at [^)]*\)\s+\(length [^)]*\)\s+'
                              r'\(name "([^"]*)"[^\n]*\n\s+\(number "(\d+)"', text)),
                  key=lambda p: p["number"])


def test_ne555_from_a_pdf_matches_the_reference(llm, tmp_path):
    log = []
    out = part_extract.extract("NE555", PDF, progress=log.append)
    assert out["ok"], out
    assert out["draft"]["pins"] == REF                  # GND / VCC repaired to power_in
    assert [row["step"] for row in log] == ["fetch", "locate", "ask", "validate",
                                           "package", "done"]
    assert "page 2 of 3" in log[1]["text"]
    sent = llm.sent[0]
    assert llm.urls == ["https://llm.example/v1/chat/completions"]
    assert sent["model"] == "test-model" and llm.auth == "Bearer sk-test-12345678"
    prompt = sent["messages"][0]["content"]
    assert "DISCH 7 O" in prompt and "Mechanical data" in prompt
    assert "KiCad electrical type" in prompt and "KiCad-style pin name" in prompt
    assert "Typical characteristics" not in prompt      # only the pages that matter
    done = part_gen.save_draft(str(tmp_path), out["draft"])
    assert sym_pins(open(done["part"]["symbol_file"]).read()) == REF
    fp = open(done["part"]["footprint_file"]).read()
    assert sorted(int(n) for n in re.findall(r'\(pad "(\d+)"', fp)) == list(range(1, 9))


def test_ne555_from_given_text(llm):
    text = open(os.path.join(FIX, "ne555_pages.txt")).read()
    out = part_extract.extract("NE555", "", text=text)
    assert out["ok"] and out["draft"]["pins"] == REF
    assert "TRIG 2 I" in llm.sent[0]["messages"][0]["content"]


@pytest.mark.skipif(not os.path.isfile(KICAD_TIMER), reason="KiCad symbol libraries not installed")
def test_generated_symbol_matches_kicads_ne555_pin_for_pin(llm, tmp_path):
    from netloomcore import library
    from netloomcore.schematic import load as sch_load
    out = part_extract.extract("NE555", PDF)
    done = part_gen.save_draft(str(tmp_path), out["draft"])
    ours = sym_pins(open(done["part"]["symbol_file"]).read())
    node = library.find_symbol("Timer:NE555D", str(tmp_path))
    assert node is not None
    theirs = sorted(({"number": int(p.number), "name": p.name, "type": p.etype}
                     for p in sch_load.load_lib_symbol(node).pins),
                    key=lambda p: p["number"])
    assert ours == theirs


def test_an_image_is_sent_as_an_image(llm, tmp_path):
    img = tmp_path / "pinout.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    log = []
    out = part_extract.extract("NE555", str(img), progress=log.append)
    assert out["ok"]
    content = llm.sent[0]["messages"][0]["content"]
    assert content[0]["type"] == "text" and content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")


@pytest.mark.parametrize("answer, said", [
    ("I could not find it, sorry.", "did not answer with JSON"),
    ("{not json}", "not valid JSON"),
    ('{"part": "NE555", "pins": [{"number": 1, "name": "A", "type": "analog"}]}',
     "pins[0].type"),
    ('{"error": "this is a diode datasheet"}', "this is a diode datasheet"),
])
def test_a_bad_answer_is_an_error_and_writes_nothing(llm, tmp_path, answer, said):
    llm.answers[:] = [answer]
    log = []
    out = part_extract.extract("NE555", PDF, progress=log.append)
    assert out["ok"] is False and said in out["error"]
    assert log[-1] == {"step": "failed", "text": out["error"]}
    assert os.listdir(tmp_path) == ["settings.json"]


def test_a_fenced_answer_is_read(llm):
    llm.answers[:] = ["Here it is:\n```json\n%s\n```" % ANSWER]
    assert part_extract.extract("NE555", PDF)["ok"]


def test_source_problems_are_plain_messages(llm, tmp_path, monkeypatch):
    def refuse(url):
        raise OSError("connection refused")
    monkeypatch.setattr(datasheet, "open_url", refuse)
    out = part_extract.extract("NE555", "https://example.com/ne555.pdf")
    assert not out["ok"] and "download failed" in out["error"]
    assert "only http(s)" in part_extract.extract("X", "ftp://example.com/x.pdf")["error"]
    assert "local address" in part_extract.extract("X", "http://127.0.0.1/x.pdf")["error"]
    note = tmp_path / "notes.txt"
    note.write_text("hello")
    assert "neither a PDF nor" in part_extract.extract("X", str(note))["error"]
    assert "file not found" in part_extract.extract("X", str(tmp_path / "nope.pdf"))["error"]
    assert "give the part a name" in part_extract.extract("", PDF)["error"]
    assert not llm.sent                                 # nothing reached the LLM


def test_a_url_is_fetched_with_the_datasheet_limits(llm, monkeypatch):
    seen = []

    class Body(io.BytesIO):
        headers = {}

    def fake_open(url):
        seen.append(url)
        return Body(open(PDF, "rb").read())
    monkeypatch.setattr(datasheet, "open_url", fake_open)
    out = part_extract.extract("NE555", "https://example.com/ne555.pdf")
    assert out["ok"] and seen == ["https://example.com/ne555.pdf"]
    assert out["draft"]["datasheet"] == "https://example.com/ne555.pdf"
    monkeypatch.setattr(datasheet, "MAX_BYTES", 100)
    assert "larger than" in part_extract.extract("NE555", "https://example.com/big.pdf")["error"]


def test_no_reader_and_no_key(llm, monkeypatch):
    import doc_tools

    def no_reader(path):
        raise doc_tools.DocError("reading PDF text needs pypdf (pip install pypdf) or "
                                 "pdftotext (poppler); neither is installed")
    monkeypatch.setattr(doc_tools, "extract", no_reader)
    assert "needs pypdf" in part_extract.extract("NE555", PDF)["error"]
    monkeypatch.setattr(agent_core, "llm_config", lambda: None)
    assert "no LLM is configured" in part_extract.extract("NE555", PDF)["error"]


def test_the_command_line_generates_from_a_datasheet(llm, tmp_path, capsys):
    proj = tmp_path / "proj"
    proj.mkdir()
    assert part_gen.main(["--project", str(proj), "--mpn", "NE555", "--datasheet", PDF,
                          "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["part"]["symbol"] == "NE555" and out["part"]["footprint"] == "SOIC-8"
    assert '(name "parts")' in (proj / "sym-lib-table").read_text()
    idx = json.loads((proj / "local-parts" / "parts-index.json").read_text())
    assert idx["NE555"]["footprints"] == ["SOIC-8"]
    llm.answers[:] = ["nope"]
    with pytest.raises(SystemExit) as stop:
        part_gen.main(["--project", str(proj), "--mpn", "OTHER", "--datasheet", PDF, "--json"])
    assert stop.value.code == 1


def _with_pages():
    data = json.loads(ANSWER)
    for pin in data["pins"]:
        pin["page"] = pin["number"] % 3 + 1
    data["dims"]["sources"] = {"pitch_mm": {"page": 3}, "body_size_mm": {"page": 3},
                               "pad_size_mm": {"standard_table": True, "page": 2}}
    return data


def test_the_prompt_asks_for_pages_and_standard_table(llm):
    part_extract.extract("NE555", PDF)
    prompt = llm.sent[0]["messages"][0]["content"]
    assert '"page"' in prompt and "standard table" in prompt and "sources" in prompt


def test_pages_of_pins_and_dimensions_are_kept(llm):
    sent = _with_pages()
    llm.answers[:] = [json.dumps(sent)]
    out = part_extract.extract("NE555", PDF)
    assert out["ok"], out
    assert [p["page"] for p in out["draft"]["pins"]] == [p["page"] for p in sent["pins"]]
    sources = out["draft"]["dims"]["sources"]
    assert sources["pitch_mm"] == {"page": 3} and sources["body_size_mm"] == {"page": 3}
    assert sources["pad_size_mm"] == {"standard_table": True}      # marked, no page


def test_a_package_hint_and_a_page_list_decide_what_is_sent(llm):
    out = part_extract.extract("NE555", PDF, package_hint="the DIP-8 variant", pages=[3, 1, 3])
    assert out["ok"], out
    prompt = llm.sent[0]["messages"][0]["content"]
    assert "the DIP-8 variant" in prompt
    assert "--- page 1 ---" in prompt and "--- page 3 ---" in prompt
    assert "--- page 2 ---" not in prompt


@pytest.mark.parametrize("pages", [[4], [0], ["x"], [True], [1.5], "2", []])
def test_bad_pages_are_refused_with_a_message(llm, pages):
    out = part_extract.extract("NE555", PDF, pages=pages)
    assert out["ok"] is False and "page" in out["error"] and llm.sent == []
    if pages == [4]:
        assert "3" in out["error"]


@pytest.mark.parametrize("answer, said", [
    ('{"part": "NE555", "package": "SOIC-8", "pins": []}', "pin table"),
    ('{"error": "no idea"}', "pin table"),
    ('{"error": "no package dimensions found in the source"}', "package data"),
    ('{"part": "NE555", "pins": [{"number": 1, "name": "A", "type": "input"}]}',
     "package data"),
    ('{"part": "NE555", "package": "Weird-9", "pins": [{"number": 1, "name": "A", '
     '"type": "input"}]}', "package data"),
])
def test_missing_pins_or_package_data_fail_honestly(llm, tmp_path, answer, said):
    llm.answers[:] = [answer]
    out = part_extract.extract("NE555", PDF)
    assert out["ok"] is False and said in out["error"]
    assert os.listdir(tmp_path) == ["settings.json"]


def test_a_known_package_name_alone_is_enough(llm):
    data = json.loads(ANSWER)
    del data["dims"]
    llm.answers[:] = [json.dumps(data)]
    assert part_extract.extract("NE555", PDF)["ok"]


def _claude_only(monkeypatch, harness="claude", logged_in=True):
    import agent_claude
    import settings_store
    monkeypatch.setattr(agent_core, "llm_config", lambda: None)
    monkeypatch.setattr(settings_store, "agent", lambda: {"harness": harness})
    monkeypatch.setattr(agent_claude, "available", lambda: True)
    monkeypatch.setattr(agent_claude, "login", lambda fresh=False: {"logged_in": logged_in})
    return agent_claude


def test_without_a_key_the_claude_sign_in_answers(llm, monkeypatch):
    """The agent runs on the Claude sign-in and no provider key is set: the
    part generator asks Claude Code, and gets the same draft."""
    with_key = part_extract.extract("NE555", PDF)
    assert with_key["ok"], with_key
    agent_claude = _claude_only(monkeypatch)
    asked = []

    def one_shot(prompt, timeout=None):
        asked.append(prompt)
        return json.dumps(with_key["draft"])
    monkeypatch.setattr(agent_claude, "one_shot", one_shot)
    said = []
    out = part_extract.extract("NE555", PDF, progress=said.append)
    assert out["ok"], out
    assert out["draft"]["pins"] == with_key["draft"]["pins"]
    assert len(asked) == 1 and "Datasheet content" in asked[0]
    assert any(s["step"] == "ask" and "Claude" in s["text"] for s in said)


def test_the_claude_sign_in_is_used_only_when_it_is_the_agent_and_signed_in(llm, monkeypatch):
    _claude_only(monkeypatch, logged_in=False)
    assert "no LLM is configured" in part_extract.extract("NE555", PDF)["error"]
    _claude_only(monkeypatch, harness="native")
    assert "no LLM is configured" in part_extract.extract("NE555", PDF)["error"]


def test_a_failed_claude_answer_is_the_reported_reason(llm, monkeypatch):
    agent_claude = _claude_only(monkeypatch)

    def one_shot(prompt, timeout=None):
        raise agent_claude.ClaudeCodeError("Claude Code gave no answer: limit reached")
    monkeypatch.setattr(agent_claude, "one_shot", one_shot)
    assert "limit reached" in part_extract.extract("NE555", PDF)["error"]


def test_one_shot_runs_claude_without_tools_and_reads_its_result(monkeypatch, tmp_path):
    import agent_claude
    import subprocess
    seen = {}

    class Done:
        stderr = ""

        def __init__(self, out):
            self.stdout = out

    def run(argv, **kw):
        seen.update(argv=argv, input=kw["input"], cwd=kw["cwd"])
        return Done(seen["out"])
    monkeypatch.setattr(agent_claude, "cli", lambda: "/bin/claude")
    monkeypatch.setattr(agent_claude, "model_setting", lambda: "")
    monkeypatch.setattr(subprocess, "run", run)
    seen["out"] = json.dumps({"type": "result", "is_error": False, "result": " hello "})
    assert agent_claude.one_shot("say hello") == "hello"
    argv = seen["argv"]
    assert argv[:2] == ["/bin/claude", "-p"] and seen["input"] == "say hello"
    assert argv[argv.index("--tools") + 1] == "" and "--strict-mcp-config" in argv
    assert "--no-session-persistence" in argv and "--model" not in argv
    seen["out"] = json.dumps({"type": "result", "is_error": True, "result": "usage limit"})
    with pytest.raises(agent_claude.ClaudeCodeError, match="usage limit"):
        agent_claude.one_shot("x")
    seen["out"] = ""
    with pytest.raises(agent_claude.ClaudeCodeError, match="no output"):
        agent_claude.one_shot("x")


def test_the_prompt_asks_for_forward_voltage_points(llm):
    part_extract.extract("NE555", PDF)
    prompt = llm.sent[0]["messages"][0]["content"]
    assert "spice" in prompt and "vf_points" in prompt and "diode" in prompt
    assert "from_curve" in prompt and "optional" in prompt
