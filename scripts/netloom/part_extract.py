"""Datasheet -> part data (pins + package), with the configured LLM.

    extract("NE555", "https://.../ne555.pdf", progress=print)
      -> {"ok": True, "draft": {...part data...}, "errors": [], "warnings": [...]}
      -> {"ok": False, "error": "..."}            (nothing is written anywhere)

The source is an http(s) URL of a PDF, a local PDF or a pinout image (png /
jpg). A PDF is read as text; the pages that look like the pin table and the
package drawing are sent to the LLM Netloom is configured for
(`agent_core.llm_config`, no other provider or key). An image is sent as it
is. The answer must be JSON in the `part_schema.json` format; it is repaired
where that is safe (`part_data.normalize`) and checked (`part_data.validate`).

`progress` gets one {"step", "text"} per step, in order, and a last entry
with step "done" or "failed".
"""

import base64
import json
import os
import re
import tempfile

import part_data
import part_packages

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_PAGES = 6                      # pages sent to the LLM
MAX_CHARS = 24000                  # characters of page text sent to the LLM
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
PIN_WORDS = (("pin configuration", 6), ("pin description", 6), ("pin functions", 6),
             ("pinout", 5), ("pin assignment", 5), ("terminal functions", 5),
             ("terminal description", 6), ("terminal name", 4),
             ("pin name", 3), ("pin no", 3), ("top view", 3), ("i/o", 1), ("pin", 1))
PKG_WORDS = (("package outline", 6), ("mechanical data", 6), ("package dimensions", 6),
             ("land pattern", 5), ("recommended footprint", 5), ("package information", 4),
             ("physical dimension", 6), ("outline dimension", 6), ("package outlines", 2),
             ("unit : mm", 4), ("unit: mm", 4), ("unit:mm", 4), ("units: mm", 4),
             ("dimensions", 2), ("millimeters", 2), ("soic", 2), ("tssop", 2), ("qfn", 2),
             ("dip", 1), ("pitch", 1), ("\u00b1", 1))      # a drawing is full of tolerances


class ExtractError(ValueError):
    """The source cannot be read or the LLM answer is unusable."""


def _score(text, words):
    low = text.lower()
    return sum(weight * min(low.count(word), 4) for word, weight in words)


def _hint_words(package_hint):
    """Package names in a hint ("WSOF6I 3.0x1.6mm, no pad" -> wsof6i): a page that
    names the package is where its drawing or its land pattern is."""
    return tuple((w.lower(), 3) for w in re.findall(r"[A-Za-z][A-Za-z0-9-]{3,}", package_hint or "")
                 if any(c.isdigit() for c in w))[:4]


def pick_pages(pages, package_hint=None):
    """1-based numbers of the pages most likely to hold pins and package, in order."""
    pkg_words = PKG_WORDS + _hint_words(package_hint)
    scored = [(i + 1, _score(t, PIN_WORDS), _score(t, pkg_words)) for i, t in enumerate(pages)]
    pins = [n for n, p, _k in sorted(scored, key=lambda r: -r[1])[:MAX_PAGES // 2] if p > 0]
    pkgs = [n for n, _p, k in sorted(scored, key=lambda r: -r[2])[:MAX_PAGES // 2] if k > 0]
    picked = sorted(set(pins + pkgs))
    return picked or list(range(1, min(len(pages), MAX_PAGES) + 1))


def page_text(pages, numbers):
    out, left = [], MAX_CHARS
    for n in numbers:
        text = pages[n - 1].strip()[:left]
        if not text:
            continue
        out.append("--- page %d ---\n%s" % (n, text))
        left -= len(text)
        if left <= 0:
            break
    return "\n\n".join(out)


PROMPT = """Extract the pin table and the package of the part "%(part)s" from the datasheet content below.

Answer with one JSON object and nothing else, in this form:
{"part": "%(part)s", "description": "...", "manufacturer": "...", "package": "SOIC-8",
 "pins": [{"number": 1, "name": "GND", "type": "power_in", "page": 3}, ...],
 "dims": {"layout": "dual", "pad_count": 8, "pitch_mm": 1.27, "pad_size_mm": [1.95, 0.6],
          "body_size_mm": [3.9, 4.9], "row_span_mm": 4.95, "smd": true,
          "sources": {"pitch_mm": {"page": 12}, "body_size_mm": {"page": 12},
                      "pad_size_mm": {"standard_table": true}}}}

Rules:
- One entry per pin of ONE package variant (prefer the SOIC / smallest common SMD variant; else the first one shown). "number" is the pin number as an integer.
- "name" is a short KiCad-style pin name: the datasheet's own abbreviation, upper case, no spaces (for example GND, VCC, TRIG, OUT, THRES); an active-low name is written with KiCad's overbar, ~{RST}.
- "type" is a KiCad electrical type: input, output, bidirectional, tri_state, passive, power_in, power_out, open_collector, open_emitter, no_connect, unspecified. Supply and ground pins are power_in.
- "package" is the JEDEC-style name with the pin count (SOIC-8, TSSOP-14, DIP-8, QFN-32, SOT-23-5 ...).
- "dims" in millimetres. layout: "dual" (two rows), "quad" (four sides) or "single" (one row). pad_size_mm is [length away from the body, width along the row]; body_size_mm is [across the rows, along the rows]; row_span_mm is the centre-to-centre distance of opposite pad rows. Add "exposed_pad_mm": [w, h] when there is one. Leave "dims" out when the datasheet does not give the numbers.
- A pin whose electrical type the datasheet does not state, so that you had to guess it from the name or the description, carries "guess": true. Leave "guess" out when the type is stated.
- Every pin carries "page": the page number (as in the "--- page N ---" markers) where the datasheet shows that pin.
- "dims.sources" says for every dimension you give (layout, pad_count, pitch_mm, pad_size_mm, body_size_mm, row_span_mm, exposed_pad_mm, smd) where it comes from: {"page": N} for the page that shows the value, or {"standard_table": true} (the standard table, no page) when you did not read it from the datasheet because it is a standard package value.
- "spice" is an optional block; leave it out when the part is not a diode or the datasheet shows no forward-voltage data. For a diode give "spice": {"vf_points": [{"if_a": 0.1, "vf_v": 0.74, "page": 3, "from_curve": true}, ...]}: 3 to 8 forward-voltage points (if_a is the forward current in amperes, vf_v the forward voltage in volts, page the datasheet page that shows it). Prefer values stated in a table (from_curve false); points you read off a curve (graph) are marked "from_curve": true.
- Never invent a pin. If the content does not show the pin table, answer {"error": "why"}.
"""


def _json_of(text):
    """The JSON object in an LLM answer (bare, or inside a code fence)."""
    text = str(text or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    elif not text.startswith("{"):
        first, last = text.find("{"), text.rfind("}")
        if first < 0 or last <= first:
            raise ExtractError("the model did not answer with JSON")
        text = text[first:last + 1]
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ExtractError("the model's answer is not valid JSON (%s)" % str(exc)[:80])
    if not isinstance(data, dict):
        raise ExtractError("the model's answer is not a JSON object")
    return data


def _read_source(source, steps):
    """("pdf", page texts) | ("image", mime, bytes) | ("text", text)."""
    source = str(source or "").strip()
    if not source:
        raise ExtractError("give a datasheet URL, a PDF or a pinout image")
    tmp = None
    try:
        if re.match(r"^[a-z][a-z0-9+.-]*://", source, re.I):
            import datasheet
            steps("fetch", "fetching %s" % source[:120])
            fd, tmp = tempfile.mkstemp(prefix="netloom-part-", suffix=".pdf")
            os.close(fd)
            os.unlink(tmp)
            try:
                datasheet.download(source, tmp)     # http(s) only, size limit, timeout
            except datasheet.DatasheetError as exc:
                raise ExtractError(str(exc))
            path = tmp
        else:
            path = os.path.expanduser(source)
            if not os.path.isfile(path):
                raise ExtractError("file not found: %s" % source)
            steps("fetch", "reading %s" % os.path.basename(path))
        ext = os.path.splitext(path)[1].lower()
        with open(path, "rb") as fh:
            head = fh.read(8)
        if head.startswith(b"%PDF-"):
            import doc_tools
            try:
                pages, _outline = doc_tools.extract(path)
            except doc_tools.DocError as exc:
                raise ExtractError(str(exc))
            if not any(p.strip() for p in pages):
                raise ExtractError(doc_tools.NO_TEXT)
            return ("pdf", pages)
        if ext in IMAGE_TYPES and (head.startswith(b"\x89PNG") or head.startswith(b"\xff\xd8")):
            if os.path.getsize(path) > MAX_IMAGE_BYTES:
                raise ExtractError("the image is larger than %d MB" % (MAX_IMAGE_BYTES >> 20))
            with open(path, "rb") as fh:
                return ("image", IMAGE_TYPES[ext], fh.read())
        raise ExtractError("%s is neither a PDF nor a PNG/JPEG image"
                           % os.path.basename(path))
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)


def _check_pages(pages, count):
    """Sorted unique 1-based page numbers of a PDF with `count` pages, or ExtractError."""
    if not isinstance(pages, (list, tuple)) or not pages:
        raise ExtractError("the page list must hold at least one page number")
    for n in pages:
        if not isinstance(n, int) or isinstance(n, bool) or n < 1:
            raise ExtractError("page %r is not a page number (1 or more)" % (n,))
        if n > count:
            raise ExtractError("page %d is outside the datasheet, which has %d page%s"
                               % (n, count, "" if count == 1 else "s"))
    return sorted(set(pages))


def backend():
    """Who answers: ("api", model) with a configured provider and key, else
    ("claude", "Claude") when the agent runs on the Claude sign-in and it is
    signed in, else None."""
    import agent_core
    cfg = agent_core.llm_config()
    if cfg is not None:
        return ("api", cfg[2])
    import settings_store
    if settings_store.agent().get("harness") == "claude":
        import agent_claude
        if agent_claude.available() and agent_claude.login()["logged_in"]:
            return ("claude", "Claude")
    return None


def extract(part, source, progress=None, text=None, package_hint=None, pages=None):
    """See the module text. `text` skips reading a source (already-read pages).

    `package_hint` is free text about the wanted package; `pages` the 1-based
    pages to send instead of searching them (a PDF source only)."""
    import agent_core

    def steps(step, said):
        if progress is not None:
            try:
                progress({"step": step, "text": said})
            except Exception:
                pass                       # a progress sink never breaks the job

    def failed(reason):
        steps("failed", reason)
        return {"ok": False, "error": reason}

    part = str(part or "").strip()
    if not part:
        return failed("give the part a name")
    try:
        model = backend()
        if model is None:
            raise ExtractError("no LLM is configured: set a provider and key in the "
                               "settings (the part generator uses the same one as the agent)")
        got = ("text", text) if text is not None else _read_source(source, steps)
        prompt = PROMPT % {"part": part.replace('"', "'")}
        hint = " ".join(str(package_hint or "").split())[:300]
        if hint:
            prompt += '\nThe user wants this package / variant: "%s"\n' % hint.replace('"', "'")
        if got[0] == "image" and model[0] == "claude":
            raise ExtractError("a pinout image cannot be read through the Claude sign-in: "
                               "give the datasheet as a PDF, a link or text")
        if got[0] == "image":
            steps("locate", "the pinout image is sent as it is")
            content = [{"type": "text", "text": prompt},
                       {"type": "image_url", "image_url": {
                           "url": "data:%s;base64,%s"
                                  % (got[1], base64.b64encode(got[2]).decode("ascii"))}}]
        else:
            if got[0] == "pdf":
                numbers = (_check_pages(pages, len(got[1])) if pages is not None
                           else pick_pages(got[1], package_hint))
                steps("locate", "%s: page%s %s of %d" % (
                      "the given pages" if pages is not None
                      else "pin table and package drawing",
                      "" if len(numbers) == 1 else "s",
                      ", ".join(map(str, numbers)), len(got[1])))
                body = page_text(got[1], numbers)
            else:
                steps("locate", "using the given datasheet text")
                body = str(got[1])[:MAX_CHARS]
            content = prompt + "\nDatasheet content:\n" + body
        steps("ask", "asking %s for the pin table and package" % model[1])
        if model[0] == "claude":
            import agent_claude
            try:
                answer = agent_claude.one_shot(content)
            except agent_claude.ClaudeCodeError as exc:
                raise ExtractError(str(exc)[:300])
        else:
            try:
                message = agent_core.chat_complete([{"role": "user", "content": content}], [])
            except agent_core.AgentError as exc:
                raise ExtractError(str(exc)[:300])
            answer = message.get("content")
        data = _json_of(answer)
        if set(data) == {"error"} or (data.get("error") and "pins" not in data):
            why = str(data["error"])[:200]
            lowered = why.lower()
            what = ("package data" if re.search(r"package|dimension|footprint|outline", lowered)
                    and "pin" not in lowered else "pin table")
            raise ExtractError("the model found no %s: %s" % (what, why))
        steps("validate", "checking the answer")
        data.setdefault("part", part)
        if not str(data.get("part") or "").strip():
            data["part"] = part
        if isinstance(source, str) and re.match(r"^https?://", source.strip(), re.I):
            data.setdefault("datasheet", source.strip()[:300])
        for key in ("description", "manufacturer", "package", "datasheet"):
            if data.get(key) is None:
                data.pop(key, None)
        if data.get("dims") is None:
            data.pop("dims", None)
        draft = part_data.normalize(data)
        if not isinstance(draft.get("pins"), list) or not draft["pins"]:
            raise ExtractError("the model found no pin table in the datasheet content")
        report = part_data.validate(draft)
        schema_errors = [e for e in report["errors"] if not e.startswith("package ")
                         and not e.startswith("dims is missing")
                         and not e.startswith("duplicate pin")]
        if schema_errors:
            raise ExtractError("the model's answer does not fit the part format: "
                               + "; ".join(schema_errors[:4]))
        if not part_packages.canonical(draft.get("package")) and not draft.get("dims"):
            raise ExtractError("the model found no package data: no package from the "
                               "package table and no dimensions")
        name = part_packages.canonical(draft.get("package"))
        steps("package", "package %s: %s" % (
            draft.get("package") or "(none named)",
            "standard footprint values" if name else
            "not in the package table, using the datasheet's dimensions"))
    except ExtractError as exc:
        return failed(str(exc))
    except Exception as exc:               # never a traceback into a job or the CLI
        return failed("extraction failed: %s" % str(exc)[:200])
    steps("done", "%d pin(s), package %s" % (len(draft["pins"]), draft.get("package") or "?"))
    return {"ok": True, "draft": draft, "errors": report["errors"],
            "warnings": report["warnings"]}
