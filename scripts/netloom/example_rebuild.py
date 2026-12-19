"""Rebuild a read example design as pending ghosts (#313).

    write_plan(project_dir, description, blocks=None, source=None) -> dict
    stage_rebuild(project_dir, file=None) -> dict

Two steps, nothing is written to the schematic by either:

1. write_plan puts the example into the plan card (plan.json, through agent_plan.update): one
   `blocks` entry per block and one `parts` entry per part (role, reference, value, library_part,
   pin_count, source = library | LCSC | to be generated | unknown, guessed, nets, example = the
   source link), and an `example` section with the source link, the connections of every net,
   the power nets and the `unread` items of the description. A part is `guessed` when the
   description marks it low confidence or guessed, or came from a raster image. Plan entries that do not belong to the example are kept.
2. stage_rebuild reads the plan card as it stands when it runs, so the user's edits (a changed
   value) and removals (a part gone from the card, with all its wiring) count, and stages
   every symbol, wire, label, power symbol and the title block comment as pending ghosts.

Layout: parts on a grid, every connected pin gets a 2.54 mm stub wire that ends in a net label,
or in the power symbol for the example's power nets. A power net without a power output pin gets
a PWR_FLAG (so ERC does not report an undriven power input).

A part without a library or LCSC match becomes a placeholder symbol of exactly the pin count,
carrying the visible text "placeholder". It lives in <project>/local-parts/placeholders.kicad_sym,
written only when the ghost is applied. When the agent has a `parts.generate` tool it is called
for each such part instead.

report(project_dir, erc, drc=None) and render_report(report) give the closing report of a
rebuild (#314): placeholders, guessed values, unread nets, the ERC result and, when a DRC result
is given (a board was rebuilt), the DRC result.
"""

import os
import re
import tempfile

SECTION = "example"                       # key of the example card inside plan.json
SCHEMA = "design_example_plan/1"
SOURCES = ("library", "LCSC", "to be generated", "unknown")
PLACEHOLDER_LIB = "placeholders"
PLACEHOLDER_FILE = "local-parts/placeholders.kicad_sym"
PLACEHOLDER_TEXT = "placeholder"
GENERATE_TOOL = "parts.generate"
STUB = 2.54
COL_STEP, ROW_STEP, PER_ROW, ORIGIN = 50.8, 38.1, 4, (50.8, 50.8)
_LCSC = re.compile(r"^C[0-9]{3,9}$")
_REF = re.compile(r"^[A-Za-z#][A-Za-z0-9_#]*$")


def _data(description):
    """the part/net lists of a design_example/1 envelope or of the bare description"""
    if not isinstance(description, dict):
        raise ValueError("description must be an object (the result of design.read-example)")
    if description.get("ok") is False:
        raise ValueError("the example could not be read: %s"
                         % (description.get("error") or {}).get("message", "unknown error"))
    data = description.get("data") if isinstance(description.get("data"), dict) else description
    if not isinstance(data.get("parts"), list) or not data["parts"]:
        raise ValueError("the description has no parts to rebuild")
    return data


def _source_of(part, project_dir):
    from netloomcore import library
    lcsc = str(part.get("lcsc") or "").strip().upper()
    if _LCSC.match(lcsc):
        return "LCSC", lcsc
    lib = str(part.get("library_part") or "").strip()
    if ":" in lib and library.find_symbol(lib, project_dir) is not None:
        return "library", ""
    pins = part.get("pin_count")
    if isinstance(pins, int) and not isinstance(pins, bool) and pins >= 1:
        return "to be generated", ""
    return "unknown", ""


def _text(value, what, limit=200):
    value = "" if value is None else str(value).strip()
    if len(value) > limit:
        raise ValueError("%s is longer than %d characters" % (what, limit))
    return value


def write_plan(project_dir, description, blocks=None, source=None):
    """Write the example's plan card through plan.update; no ghost, schematic untouched."""
    import agent_plan
    data = _data(description)
    link = _text(source or description.get("source"), "source")
    if not link:
        raise ValueError("the example has no source link: pass source")
    power = [str(p.get("net")) for p in data.get("power_symbols") or []
             if isinstance(p, dict) and p.get("net")]
    nets = []
    for net in data.get("nets") or []:
        if isinstance(net, dict) and net.get("name"):
            nets.append({"name": _text(net["name"], "net name", 100), "connections": [
                {"reference": str(c["reference"]), "pin": str(c["pin"])}
                for c in net.get("connections") or []
                if isinstance(c, dict) and c.get("reference") and c.get("pin") is not None]})
    by_part = {}
    for net in nets:
        for conn in net["connections"]:
            by_part.setdefault(conn["reference"], [])
            if net["name"] not in by_part[conn["reference"]]:
                by_part[conn["reference"]].append(net["name"])
    unread = [_unread_text(u) for u in data.get("unread") or []]
    from_image = description.get("kind") == "image" or description.get("confidence") == "low"
    parts, seen = [], set()
    for i, raw in enumerate(data["parts"]):
        if not isinstance(raw, dict):
            raise ValueError("parts[%d] must be an object" % i)
        ref = _text(raw.get("reference"), "reference", 32)
        if not _REF.match(ref) or ref in seen:
            raise ValueError("parts[%d]: reference %r is empty, invalid or used twice" % (i, ref))
        seen.add(ref)
        kind, lcsc = _source_of(raw, project_dir)
        value = _text(raw.get("value"), "value")
        entry = {"role": ("%s %s" % (ref, value)).strip(), "reference": ref, "value": value,
                 "library_part": _text(raw.get("library_part"), "library_part"),
                 "pin_count": raw.get("pin_count") if isinstance(raw.get("pin_count"), int)
                 and not isinstance(raw.get("pin_count"), bool) else None,
                 "source": kind, "guessed": from_image or _is_guessed(raw), "nets": by_part.get(ref, []), "example": link}
        if lcsc:
            entry["lcsc"] = lcsc
        parts.append(entry)
    groups = blocks if isinstance(blocks, list) and blocks else [
        {"name": "Example circuit", "references": [p["reference"] for p in parts]}]
    placed, out_blocks = set(), []
    for i, block in enumerate(groups):
        if not isinstance(block, dict) or not str(block.get("name") or "").strip():
            raise ValueError("blocks[%d] needs a name" % i)
        refs = [r for r in (block.get("references") or []) if r in seen and r not in placed]
        placed.update(refs)
        out_blocks.append({"name": _text(block["name"], "block name", 100),
                           "references": refs, "example": link})
    rest = [p["reference"] for p in parts if p["reference"] not in placed]
    if rest:
        out_blocks.append({"name": "Other parts", "references": rest, "example": link})
    for part in parts:
        part["block"] = next(b["name"] for b in out_blocks if part["reference"] in b["references"])
    stored = agent_plan.load_plan(project_dir)
    patch = {"blocks": [b for b in stored["blocks"] if not _of_example(b)] + out_blocks,
             "parts": [p for p in stored["parts"] if not _of_example(p)] + parts,
             SECTION: {"schema": SCHEMA, "source": link, "nets": nets, "power_nets": power,
                       "unread": unread}}
    plan, _notes = agent_plan.update(project_dir, patch)
    return {"ok": True, "source": link, "blocks": out_blocks, "parts": parts,
            "plan": plan, "staged": False,
            "note": "plan card written; the user can edit or remove parts in it. "
                    "Nothing is staged: design.rebuild-example stages the rebuild from the card"}


def _is_guessed(raw):
    return raw.get("guessed") is True or str(raw.get("confidence") or "").lower() in (
        "low", "guessed")


def _unread_text(item):
    """one unread item of the description as a short line of text"""
    if isinstance(item, dict):
        named = next((item[k] for k in ("name", "net", "reference", "description", "text", "note")
                      if item.get(k)), "")
        if named:
            item = named
        else:
            # the readers' pdf_schematic/1 shape: {kind, x, y, confidence, reason}
            where = ("at (%s, %s)" % (item["x"], item["y"])
                     if item.get("x") is not None and item.get("y") is not None else "")
            item = " ".join(s for s in (str(item.get("kind") or ""), where,
                                        "- %s" % item["reason"] if item.get("reason") else "") if s)
    return _text(item, "unread item", 300) or "unread item"


def _of_example(entry):
    return isinstance(entry, dict) and "example" in entry


def card(project_dir):
    """(source link, kept parts, nets, power nets) of the example card as stored now"""
    import agent_plan
    plan = agent_plan.load_plan(project_dir)
    section = plan.get(SECTION)
    if not isinstance(section, dict) or not section.get("source"):
        raise ValueError("no plan card for an example: run design.rebuild-plan first "
                         "(nothing was staged)")
    parts = [p for p in plan["parts"] if _of_example(p) and p.get("reference")]
    if not parts:
        raise ValueError("the plan card has no parts left to rebuild (nothing was staged)")
    return section["source"], parts, section.get("nets") or [], section.get("power_nets") or []


# ---- placeholder symbols ----------------------------------------------------------------- #

def placeholder_name(pins):
    return "PLACEHOLDER_%dP" % pins


def placeholder_symbol(pins):
    """kicad_sym text of a box with `pins` passive pins and the text "placeholder"."""
    name = placeholder_name(pins)
    left = (pins + 1) // 2
    right = pins - left
    half_h = max(left, right, 2) * 1.27 + 1.27
    half_w = 7.62
    out = ['\t(symbol "%s"\n\t\t(in_bom yes)\n\t\t(on_board yes)' % name]
    for key, val, y, hide in (("Reference", "U", half_h + 2.54, False),
                              ("Value", PLACEHOLDER_TEXT, -half_h - 2.54, False),
                              ("Footprint", "", 0, True), ("Datasheet", "", 0, True)):
        out.append('\t\t(property "%s" "%s" (at 0 %s 0) (effects (font (size 1.27 1.27))%s))'
                   % (key, val, y, " (hide yes)" if hide else ""))
    out += ['\t\t(symbol "%s_0_1"' % name,
            "\t\t\t(rectangle (start %s %s) (end %s %s) (stroke (width 0.254) (type default)) "
            "(fill (type background)))" % (-half_w, -half_h, half_w, half_h),
            '\t\t\t(text "%s" (at 0 0 0) (effects (font (size 1.27 1.27))))' % PLACEHOLDER_TEXT,
            "\t\t)", '\t\t(symbol "%s_1_1"' % name]
    number = 1
    for side, x, ang in ((left, -half_w - 2.54, 0), (right, half_w + 2.54, 180)):
        for k in range(side):
            y = half_h - 2.54 - k * 2.54
            out.append('\t\t\t(pin passive line (at %s %s %d) (length 2.54) '
                       '(name "%d" (effects (font (size 1.27 1.27)))) '
                       '(number "%d" (effects (font (size 1.27 1.27)))))'
                       % (x, y, ang, number, number))
            number += 1
    out += ["\t\t)", "\t)"]
    return "\n".join(out) + "\n"


def write_placeholder(project_dir, pins):
    """Make sure local-parts/placeholders.kicad_sym has the symbol and sym-lib-table lists the
    library; returns the lib_id. Files stay inside the project."""
    path = os.path.join(project_dir, PLACEHOLDER_FILE)
    name = placeholder_name(pins)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    text = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    if '(symbol "%s"' % name not in text:
        block = placeholder_symbol(pins)
        if text.rstrip().endswith(")"):
            text = text.rstrip()[:-1].rstrip() + "\n" + block + ")\n"
        else:
            text = '(kicad_symbol_lib (version 20211014) (generator "example_rebuild")\n' \
                   + block + ")\n"
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    table = os.path.join(project_dir, "sym-lib-table")
    body = ""
    if os.path.exists(table):
        with open(table, encoding="utf-8") as fh:
            body = fh.read()
    if '(name "%s")' % PLACEHOLDER_LIB not in body:
        body = body.rstrip() if body.strip() else "(sym_lib_table\n\t(version 7)\n)"
        line = ('\t(lib (name "%s")(type "KiCad")(uri "${KIPRJMOD}/%s")(options "")'
                '(descr "example rebuild placeholders"))\n' % (PLACEHOLDER_LIB, PLACEHOLDER_FILE))
        with open(table, "w", encoding="utf-8") as fh:
            fh.write(body[:-1].rstrip() + "\n" + line + ")\n")
    return "%s:%s" % (PLACEHOLDER_LIB, name)


# ---- the rebuild ------------------------------------------------------------------------ #

def _tool_exists(ac, name):
    return name in ac.EXTRA_TOOLS or name in ac.READONLY_TOOLS or any(
        t.get("function", {}).get("name") == name for t in ac.tool_schemas())


def _direction(origin, pin):
    dx, dy = pin[0] - origin[0], pin[1] - origin[1]
    if abs(dx) >= abs(dy):
        return (1 if dx >= 0 else -1), 0
    return 0, (1 if dy >= 0 else -1)


def _resolve(ac, project_dir, part, notes):
    """-> {"lib_id", "footprint", "placeholder": pins or None} for one kept part"""
    from netloomcore import library
    out = {"lib_id": "", "footprint": "", "placeholder": None}
    if part.get("source") == "LCSC" and part.get("lcsc"):
        res = ac.execute_tool(project_dir, "design.import-part", {"lcsc": part["lcsc"]})
        if res.get("ok") and res.get("lib_id"):
            return dict(out, lib_id=res["lib_id"], footprint=res.get("footprint") or "")
        notes.append("%s: LCSC import failed (%s)" % (part["reference"], res.get("error")))
    lib = str(part.get("library_part") or "")
    if part.get("source") == "library" and ":" in lib \
            and library.find_symbol(lib, project_dir) is not None:
        return dict(out, lib_id=lib)
    pins = part.get("pin_count")
    if not isinstance(pins, int) or isinstance(pins, bool) or pins < 1:
        raise ValueError("%s has no library or LCSC match and no pin count: set pin_count in the "
                         "plan card or remove the part (nothing was staged)" % part["reference"])
    if _tool_exists(ac, GENERATE_TOOL):
        res = ac.execute_tool(project_dir, GENERATE_TOOL, {
            "reference": part["reference"], "value": part.get("value") or "",
            "pin_count": pins, "lcsc": part.get("lcsc") or ""})
        if res.get("ok") and res.get("lib_id"):
            return dict(out, lib_id=res["lib_id"], footprint=res.get("footprint") or "")
        notes.append("%s: parts.generate failed (%s)" % (part["reference"], res.get("error")))
    return dict(out, placeholder=pins)


def _layout(parts):
    return {p["reference"]: [ORIGIN[0] + (i % PER_ROW) * COL_STEP,
                             ORIGIN[1] + (i // PER_ROW) * ROW_STEP] for i, p in enumerate(parts)}


def _place_command(part, res, at):
    cmd = {"op": "place-symbol", "at": at}
    if _REF.match(part["reference"]) and re.search(r"\d$", part["reference"]):
        cmd["reference"] = part["reference"]
    if part.get("value"):
        cmd["value"] = part["value"]
    if res["footprint"]:
        cmd["footprint"] = res["footprint"]
    if res["placeholder"]:
        cmd.update(lib_id="%s:%s" % (PLACEHOLDER_LIB, placeholder_name(res["placeholder"])),
                   placeholder=res["placeholder"])
    else:
        cmd["lib_id"] = res["lib_id"]
    return cmd


def _pins_of(ac, project_dir, file, cmds):
    """Place the commands on a throwaway copy and read every symbol's pins (position, type)."""
    import view_commands
    holder = os.path.join(project_dir, ".netloom")
    os.makedirs(holder, exist_ok=True)
    sand = tempfile.mkdtemp(prefix=ac.SANDBOX_PREFIX, dir=holder)
    try:
        ac._copy_skeleton(project_dir, sand)
        for cmd in cmds:
            if cmd.get("placeholder"):
                write_placeholder(sand, cmd["placeholder"])
        view_commands.apply("sch", os.path.join(sand, file), sand,
                            [{k: v for k, v in c.items() if k != "placeholder"} for c in cmds])
        syms, _nets = ac._sch_symbols(os.path.join(sand, file))
    finally:
        ac._drop_sandbox(sand)
    return {s["reference"]: s["pins"] for s in syms}


def stage_rebuild(project_dir, file=None):
    """Stage the plan card's example as pending ghosts (the schematic is not written)."""
    import agent_core as ac
    import netloom as ev
    link, parts, nets, power_nets = card(project_dir)
    file = ac._resolve_file(project_dir, "sch", file)
    notes = []
    resolved = {p["reference"]: _resolve(ac, project_dir, p, notes) for p in parts}
    at = _layout(parts)
    cmds = [_place_command(p, resolved[p["reference"]], at[p["reference"]]) for p in parts]
    pins = _pins_of(ac, project_dir, file, cmds)
    # wiring of the kept parts only
    wires, labels, powers, flags = [], [], [], []
    from netloomcore import library
    for net in nets:
        name = str(net.get("name") or "")
        conns = [c for c in net.get("connections") or [] if c.get("reference") in at]
        is_power = name in power_nets and library.find_symbol("power:" + name, project_dir)
        ends, has_out = [], False
        for conn in conns:
            pin = next((p for p in pins.get(conn["reference"], [])
                        if p["number"] == str(conn["pin"]) or p["name"] == str(conn["pin"])), None)
            if pin is None:
                raise ValueError("%s has no pin %s (nothing was staged)"
                                 % (conn["reference"], conn["pin"]))
            has_out = has_out or pin["type"] in ("power_out", "output")
            dx, dy = _direction(at[conn["reference"]], pin["at"])
            end = [round(pin["at"][0] + dx * STUB, 4), round(pin["at"][1] + dy * STUB, 4)]
            wires.append([list(pin["at"]), end])
            ends.append(end)
            (powers if is_power else labels).append((name, end))
        if is_power and ends and not has_out:
            flags.append(ends[0])
    total = len(cmds) + len(wires) + len(labels) + len(powers) + len(flags) + 1
    if total + len(ev.read_ghosts(project_dir)) > ev.GHOST_CAP:
        raise ValueError("the rebuild needs %d ghosts, over the queue's %d: remove parts from the "
                         "plan card or apply the pending ones first (nothing was staged)"
                         % (total, ev.GHOST_CAP))
    ghosts = []

    def keep(result):
        if not result.get("ok") or not result.get("pending"):
            raise ValueError("staging failed: %s" % (result.get("error") or result))
        ghosts.append(result["pending"])
        return result

    for part, cmd in zip(parts, cmds):
        if cmd.get("placeholder"):
            args = {k: v for k, v in cmd.items() if k != "op"}
            keep(ac._stage_write(project_dir, "sch", file, "place-placeholder", args,
                                 {"added": [{"kind": "symbol", "lib_id": cmd["lib_id"],
                                             "at": cmd["at"], "reference": part["reference"],
                                             "placeholder": True}], "changed": [], "removed": []},
                                 "place placeholder for %s" % part["reference"]))
        else:
            args = {k: v for k, v in cmd.items() if k != "op"}
            keep(ac._stage_write(project_dir, "sch", file, "place-symbol", dict(args),
                                 {"added": [{"kind": "symbol", "lib_id": cmd["lib_id"],
                                             "at": cmd["at"], "reference": part["reference"]}],
                                  "changed": [], "removed": []},
                                 "place %s" % cmd["lib_id"]))
    for points in wires:
        keep(ac._edit(project_dir, "sch", "add-wire", {"points": points, "file": file}))
    for name, end in labels:
        keep(ac._edit(project_dir, "sch", "add-label", {"text": name, "at": end, "file": file}))
    for name, end in powers:
        keep(ac._edit(project_dir, "sch", "add-power", {"name": name, "at": end, "file": file}))
    for end in flags:
        keep(ac._edit(project_dir, "sch", "add-power", {"name": "PWR_FLAG", "at": end,
                                                       "file": file}))
    keep(ac.stage_title_comment(project_dir, "Example: %s" % link, file=file))
    return {"ok": True, "file": file, "applied": False, "ghosts": ghosts, "source": link,
            "symbols": len(cmds), "wires": len(wires), "labels": len(labels),
            "power_symbols": len(powers) + len(flags),
            "placeholders": [p["reference"] for p, c in zip(parts, cmds) if c.get("placeholder")],
            "notes": notes,
            "note": "staged as pending ghosts, the schematic is unchanged: agent.ghosts apply "
                    "(all, in list order) writes them, dismiss drops them"}


# ---- the closing report (#314) ----------------------------------------------------------- #

HEADINGS = {"placeholders": "Placeholders", "guessed": "Guessed values", "unread": "Unread nets",
            "erc": "ERC result", "drc": "DRC result"}
EXAMPLES = 3                              # violations named in an ERC/DRC summary


def _check_summary(result):
    """-> {"ran", "passed"?, "violations"?, "examples"?, "text"} of one ERC/DRC result"""
    if not isinstance(result, dict):
        return {"ran": False, "text": "not run"}
    found = result.get("violations")
    if found is None and isinstance(result.get("report"), dict):
        found = result["report"].get("violations")
    if result.get("ok") is False or not isinstance(found, list):
        why = result.get("error")
        if isinstance(why, dict):
            why = why.get("message")
        return {"ran": False, "text": "not run (%s)" % str(why or "no result")[:200]}
    if not found:
        return {"ran": True, "passed": True, "violations": 0, "examples": [], "text": "passed"}
    names = []
    for v in found:
        v = v if isinstance(v, dict) else {"description": v}
        label = str(v.get("description") or v.get("type") or "violation").strip()
        if v.get("severity"):
            label = "%s: %s" % (v["severity"], label)
        names.append(label[:160])
    shown = names[:EXAMPLES]
    more = len(found) - len(shown)
    text = "%d violation%s, e.g. %s%s" % (len(found), "" if len(found) == 1 else "s",
                                         "; ".join(shown), " (+%d more)" % more if more else "")
    return {"ran": True, "passed": False, "violations": len(found), "examples": shown,
            "text": text}


def report(project_dir, erc, drc=None):
    """The closing report of a rebuild from the plan card and the check results.

    erc / drc are the results of run.kicad_erc / run.kicad_drc (None = not run). The DRC section
    exists only when `drc` is given. Raises ValueError when there is no example plan card."""
    import agent_plan
    link, parts, _nets, _power = card(project_dir)
    section = agent_plan.load_plan(project_dir).get(SECTION) or {}
    out = {"source": link,
           "placeholders": [{"reference": p["reference"], "value": p.get("value") or ""}
                            for p in parts if p.get("source") not in ("library", "LCSC")],
           "guessed": [{"reference": p["reference"], "value": p.get("value") or ""}
                       for p in parts if p.get("guessed")],
           "unread": [str(u) for u in section.get("unread") or []],
           "erc": _check_summary(erc)}
    if drc is not None:
        out["drc"] = _check_summary(drc)
    return out


def render_report(rep):
    """the report as chat text: one fixed heading per section, 'none' for an empty one"""
    def lines(items):
        return ["- %s" % i for i in items] or ["none"]
    blocks = [("placeholders", lines(
                  ("%s %s" % (p["reference"], p["value"])).strip() for p in rep["placeholders"])),
              ("guessed", lines("%s = %s" % (g["reference"], g["value"] or "(no value)")
                                for g in rep["guessed"])),
              ("unread", lines(rep["unread"])), ("erc", [rep["erc"]["text"]])]
    if "drc" in rep:
        blocks.append(("drc", [rep["drc"]["text"]]))
    return "\n\n".join("%s:\n%s" % (HEADINGS[k], "\n".join(v)) for k, v in blocks)
