"""sch_review_llm - the second layer of the schematic review: one question per IC.

The configured in-app model gets the circuit around one IC and read-only tools
(the ask set: inspect, check, search, datasheets) and must answer with a JSON
array of findings {ref, severity, text, fix_prompt, datasheet_checked, datasheet?,
page?}. The
answer is validated strictly: anything malformed is an error of the review,
never a finding. datasheet_checked stays true only when the cited page was shown
to the model in that request (prefetched or searched hits, pages read). Nothing is written to the chat, the activity feed or the
design; a datasheet the model fetches lands in the project's datasheet cache.
"""

import json
import re

import sch_review

SEVERITIES = ("error", "warning", "note")
FIELDS = (("ref", str), ("severity", str), ("text", str), ("fix_prompt", str),
          ("datasheet_checked", bool))
MAX_STEPS = 6                 # model calls per IC
MAX_ICS = 12                  # ICs looked at in one review
PREFETCH_PHRASES = ("typical application", "input capacitor", "output capacitor",
                    "decoupling", "recommended", "layout")
PREFETCH_OPENING = 3          # pages shown by their opening when no phrase hits
PREFETCH_HITS = 12            # prefetched hits put into the first message

PROMPT = (
    "You review one IC of a KiCad schematic. Compare the circuit around it "
    "with its datasheet where you can get it (parts.datasheet, then doc.search "
    "and doc.read for single pages): supply and decoupling, required external "
    "parts and their values, pin functions, unused pins, absolute limits. You "
    "can only read; change nothing.\n"
    "Answer with a JSON array only, no prose and no code fence. One object per "
    "real problem: {\"ref\": reference of the affected part, \"severity\": "
    "\"error\" | \"warning\" | \"note\", \"text\": what is wrong (name page and "
    "table when it comes from the datasheet), \"fix_prompt\": an instruction "
    "that fixes it and names the ref, \"datasheet_checked\": true only when "
    "you read the datasheet for this finding, \"datasheet\": the part name of "
    "that datasheet, \"page\": the 1-based PDF page it is based on, one of the "
    "pages shown to you in this conversation (prefetched hits, doc.search hits "
    "or doc.read pages); without such a page datasheet_checked counts as "
    "false}. An IC without problems: [].")


class ReviewError(ValueError):
    pass


def ics(doc):
    """the ICs of a schematic document (reference prefix U, no power symbols)."""
    review = sch_review.Review(doc)
    return [s for s in review.real if sch_review.prefix(s["ref"]) == "U"][:MAX_ICS], review


def circuit_text(review, symbol):
    """the IC, its pins, their nets and what else sits on each net."""
    lines = ["IC %s: value %s, symbol %s%s" % (
        symbol["ref"], symbol.get("value") or "?", symbol.get("lib_id") or "?",
        ", footprint %s" % symbol["footprint"] if symbol.get("footprint") else "")]
    for pin in symbol["pins"]:
        nid = pin.get("net")
        if nid is None:
            where = "not connected%s" % (" (no-connect flag)" if review.has_nc(pin) else "")
        else:
            others = sorted({"%s(%s).%s" % (s["ref"], s.get("value") or "", p["number"])
                             for s, p in review.real_pins(nid) if s is not symbol})
            where = "net %s -> %s" % (review.net_name(nid), ", ".join(others[:12]) or "nothing else")
        lines.append("  pin %s %s [%s]: %s" % (pin["number"], pin.get("name") or "",
                                               pin.get("type") or "", where))
    return "\n".join(lines)


def identifier(symbol):
    """{"mpn": ...} or {"lcsc": ...} from the symbol's fields (MPN first), else {}."""
    found = {}
    for field in symbol.get("fields") or []:
        name = re.sub(r"[^a-z]", "", str(field.get("name", "")).lower())
        text = str(field.get("text") or "").strip()
        if text and text != "~":
            if name in ("mpn", "manufacturerpartnumber"):
                found.setdefault("mpn", text)
            elif name == "lcsc":
                found.setdefault("lcsc", text)
    for key in ("mpn", "lcsc"):
        if key in found:
            return {key: found[key]}
    value = str(symbol.get("value") or "").strip()   # no MPN/LCSC field: the value is the best guess
    return {"mpn": value} if value and value != "~" else {}


def prefetch(project_dir, symbol, execute):
    """(text, pages): the fixed searches over the datasheet of an IC with an MPN or
    LCSC field. Any failure just means no prefetch: ("", set())."""
    ident = identifier(symbol)
    if not ident:
        return "", set()
    try:
        got = execute(project_dir, "parts.datasheet", ident, read_only=True)
        if not isinstance(got, dict) or got.get("ok") is False:
            return "", set()
        got = dict(got, file=got.get("file") or got.get("name") or "")
        if not got["file"]:
            return "", set()
        lines, pages = [], set()
        for phrase in PREFETCH_PHRASES:
            result = execute(project_dir, "doc.search", {"file": got["file"], "query": phrase},
                             read_only=True)
            if not isinstance(result, dict) or result.get("ok") is False:
                continue
            for hit in result.get("hits") or []:
                snippet = " ".join(str(hit.get("snippet") or "").split())[:200] \
                    if isinstance(hit, dict) else ""
                if snippet and len(lines) < PREFETCH_HITS \
                        and isinstance(hit.get("page"), int) and not isinstance(hit["page"], bool):
                    lines.append('  "%s" page %d: %s' % (phrase, hit["page"], snippet))
                    pages.add(hit["page"])
    except Exception:
        return "", set()
    name = got.get("mpn") or got["file"]
    if not lines:   # none of the fixed phrases occurs: show the opening of the first pages instead
        count = got["pages"] if isinstance(got.get("pages"), int) and got["pages"] > 0 else PREFETCH_OPENING
        wanted = list(range(1, min(count, PREFETCH_OPENING) + 1))
        try:
            read = execute(project_dir, "doc.read", {"file": got["file"], "pages": wanted}, read_only=True)
        except Exception:
            read = None
        opening = []
        for entry in (read.get("text") or []) if isinstance(read, dict) and read.get("ok") else []:
            if isinstance(entry, dict) and isinstance(entry.get("page"), int) \
                    and not isinstance(entry["page"], bool):
                body = " ".join(str(entry.get("text") or "").split())[:200]
                if body:     # a page without extractable text shows the model nothing
                    opening.append("  page %d: %s" % (entry["page"], body))
                    pages.add(entry["page"])
        if not opening:
            return "", set()
        return ("Datasheet %s (file %s%s): the prefetched searches found no hits; the opening of "
                "its first pages (page numbers are PDF pages):\n%s\nUse doc.search or doc.read "
                "for more." % (name, got["file"], (", %d pages" % got["pages"])
                               if isinstance(got.get("pages"), int) else "",
                               "\n".join(opening))), pages
    return "Datasheet %s (file %s), prefetched hits (page numbers are PDF pages):\n%s" % (
        name, got["file"], "\n".join(lines)), pages


def parse(answer, refs, shown=frozenset()):
    """validated findings of one model answer; ReviewError names the problem."""
    text = str(answer or "").strip()
    fence = re.fullmatch(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
    if fence:
        text = fence.group(1)
    try:
        data = json.loads(text)
    except ValueError:
        raise ReviewError("the answer is not JSON")
    if not isinstance(data, list):
        raise ReviewError("the answer is not a JSON array")
    out = []
    for i, item in enumerate(data):
        if not isinstance(item, dict):
            raise ReviewError("finding %d is not an object" % i)
        for field, kind in FIELDS:
            if field not in item:
                raise ReviewError("finding %d has no %s" % (i, field))
            if not isinstance(item[field], kind) or (kind is str and not item[field].strip()):
                raise ReviewError("finding %d: %s must be a %s" % (
                    i, field, "true/false" if kind is bool else "non-empty string"))
        if not isinstance(item.get("datasheet", ""), str):
            raise ReviewError("finding %d: datasheet must be a string" % i)
        page = item.get("page")
        if page is not None and (isinstance(page, bool) or not isinstance(page, int)):
            raise ReviewError("finding %d: page must be a whole number or null" % i)
        if item["severity"] not in SEVERITIES:
            raise ReviewError("finding %d: unknown severity %r" % (i, item["severity"]))
        if item["ref"] not in refs:
            raise ReviewError("finding %d: %s is not a part of this schematic" % (i, item["ref"]))
        checked = bool(item["datasheet_checked"] and page in shown)
        out.append({"ref": item["ref"], "severity": item["severity"],
                    "text": " ".join(item["text"].split())[:600],
                    "fix_prompt": item["fix_prompt"].strip()[:600],
                    # true only when the cited page was shown in this request
                    "datasheet_checked": checked,
                    "datasheet": item.get("datasheet", "").strip()[:80],
                    "page": page if checked else None})
    return out


def shown_pages(name, result):
    """the PDF pages a successful doc.search / doc.read result put in front of the model."""
    if not isinstance(result, dict) or not result.get("ok"):
        return set()
    if name == "doc.search":
        found = [h.get("page") for h in result.get("hits") or []
                 if isinstance(h, dict) and str(h.get("snippet") or "").strip()]
    elif name == "doc.read":
        found = [e.get("page") for e in result.get("text") or []
                 if isinstance(e, dict) and str(e.get("text") or "").strip()]
    else:
        return set()
    return {n for n in found if isinstance(n, int) and not isinstance(n, bool)}


def ask_ic(project_dir, text, complete, execute, tools, shown=()):
    """one IC: model <-> read-only tools until it answers -> (answer, shown pages)."""
    import agent_core
    names = {t["function"]["name"].replace(".", "_"): t["function"]["name"]
             for t in agent_core.tool_schemas(ask=True)}
    messages = [{"role": "system", "content": PROMPT}, {"role": "user", "content": text}]
    shown = set(shown)
    for _step in range(MAX_STEPS):
        message = complete(messages, tools)
        calls = agent_core._normalize_tool_calls(message)
        if not calls:
            return message.get("content"), shown
        messages.append({"role": "assistant", "content": str(message.get("content") or ""),
                         "tool_calls": calls})
        for call in calls:
            name = names.get(call["function"]["name"], call["function"]["name"])
            try:
                arguments = json.loads(call["function"]["arguments"] or "{}")
            except ValueError:
                arguments = {}
            result = execute(project_dir, name, arguments, read_only=True)
            shown |= shown_pages(name, result)
            messages.append({"role": "tool", "tool_call_id": call["id"],
                             "content": agent_core.result_text(result)})
    raise ReviewError("no answer within %d steps" % MAX_STEPS)


def review(doc, project_dir, complete=None, execute=None):
    """(findings, errors, status) of the model pass over every IC of `doc`.

    status: "ok" | "skipped" (no model configured). Never raises.
    """
    import agent_core
    if complete is None:
        if agent_core.llm_config() is None:
            return [], [], "skipped"
        complete = agent_core.chat_complete
    execute = execute or agent_core.execute_tool
    tools = agent_core.tool_schemas(ask=True)
    for tool in tools:
        tool["function"]["name"] = tool["function"]["name"].replace(".", "_")
    findings, errors = [], []
    try:
        parts, helper = ics(doc)
    except Exception as exc:
        return [], [{"ref": "", "reason": "cannot read the schematic: %s" % str(exc)[:160]}], "ok"
    refs = set(helper.by_ref)
    uuids = {s["ref"]: s["uuid"] for s in helper.real}
    for symbol in parts:
        try:
            text = circuit_text(helper, symbol)
            hits, pages = prefetch(project_dir, symbol, execute)
            answer, shown = ask_ic(project_dir, text + ("\n" + hits if hits else ""),
                                   complete, execute, tools, pages)
            for found in parse(answer, refs, shown):
                found.update(check="llm", source="llm", file=helper.file,
                             items=[uuids[found["ref"]]], net=None)
                findings.append(found)
        except ReviewError as exc:
            errors.append({"ref": symbol["ref"], "reason": str(exc)})
        except Exception as exc:               # model down, timeout, tool bug
            errors.append({"ref": symbol["ref"], "reason": "model call failed: %s"
                           % str(exc)[:200]})
    return findings, errors, "ok"
