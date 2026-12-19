"""Whole-board run: one prompt, seven staged agent turns, a gate after each.

    plan -> parts -> schematic -> ERC -> board -> DRC -> outputs

Each stage is its own agent turn with a narrow tool set (`STAGES[i]["tools"]`)
and a deterministic exit test (`EXIT[stage]`: plan filled, every part chosen
and in stock, ERC without errors, ratsnest empty, DRC without errors, fab
files written). A stage that fails its test is retried once with the reason;
then the user decides. After every stage the run waits at a gate (approve /
revise / abort) in the single gate slot (`docs/design/netloom-workflow-gates.md`).

State is one file, `.netloom/workflow/run.json`, so a run survives a viewer
restart: an open gate can still be answered, and a stage that was cut off
shows as stalled and can be resumed. Stage turns apply their edits directly
(apply mode "all"); the gate is the review, and every edit stays undoable.

The single-turn agent is not changed by any of this.
"""

import glob
import json
import os
import re
import secrets
import threading
import time

RUN_FILE = "run.json"
STAGE_STEPS = 40                   # tool round trips of one stage turn (native loop)
MAX_ATTEMPTS = 2                   # automatic tries of a stage before the user decides
LCSC_RE = re.compile(r"\bC\d{3,9}\b")
PROMPT_MAX = 4000

_SCH = ("model.sch.add-label", "model.sch.add-no-connect", "model.sch.add-power",
        "model.sch.add-wire", "model.sch.cleanup-dangling", "model.sch.connect-pins",
        "model.sch.delete-items", "model.sch.delete-part", "model.sch.disconnect-pin",
        "model.sch.insert-series", "model.sch.move-items", "model.sch.rename-net",
        "model.sch.rotate-items", "model.sch.set-field", "model.sch.set-footprint",
        "model.sch.set-value", "model.sch.swap-symbol", "design.batch", "parts.edit-part")
_PCB = ("model.pcb.add-track", "model.pcb.add-via", "model.pcb.delete-items",
        "model.pcb.hide-texts", "model.pcb.move-items", "model.pcb.move-text",
        "model.pcb.move-track-endpoint", "design.batch",
        "model.pcb.place-footprints", "model.pcb.set-track-width",
        "model.pcb.add-zone", "model.pcb.set-zone-outline", "model.pcb.add-text",
        "model.pcb.add-graphic", "model.pcb.set-footprint-props",
        "model.pcb.set-footprint-model", "model.pcb.set-aux-origin")
_PLAN = ("plan.read", "plan.update")
_READ = ("model.list-items", "parts.datasheet", "doc.search", "doc.read")

STAGES = (
    {"id": "plan", "title": "Plan",
     "tools": _PLAN + _READ + ("design.search-parts", "view.schematic",
                               "agent.ask"),
     "goal": "Write the design plan for this board with plan.update: the functional "
             "blocks, one entry in parts for every part the board needs (role only, "
             "e.g. 'timer IC', 'USB-C connector', 'timing capacitor'), the decisions "
             "(supply voltage, board size, layer count) and the next steps. Do not "
             "choose manufacturer parts yet and do not create design files. Tag every "
             "part with the block it belongs to (block: the name of one of the "
             "blocks), and tag a role that two or more blocks need (a decoupling "
             "capacitor, a connector several blocks use) with block 'common'. Ask with "
             "agent.ask only when a choice changes parts, board size or cost.",
     "exit": "the plan names at least one block and one part"},
    {"id": "parts", "title": "Parts",
     "tools": _PLAN + _READ + ("design.search-parts", "design.search-footprints",
                               "design.import-part", "agent.ask"),
     "goal": "Choose a real part for every role in the plan. Search source jlcpcb with "
             "min_stock 1, prefer a basic part, check the key value in the datasheet "
             "where it matters, and record each choice with plan.update as "
             "chosen: {mpn, lcsc, package, stock} plus 1-2 candidates. Every part "
             "needs an LCSC number (Cxxxx) and must be in stock. Import a part with "
             "design.import-part when KiCad's libraries have no symbol for it.",
     "exit": "every part in the plan has a chosen part with an LCSC number that is in stock"},
    {"id": "schematic", "title": "Schematic",
     "tools": _PLAN + _READ + _SCH + ("design.new-files", "design.place-symbol",
                                      "design.import-part", "design.search-parts",
                                      "design.search-footprints", "run.kicad_erc",
                                      "run.render", "view.schematic", "agent.ask"),
     "goal": "Draw the schematic from the plan: create the design files if the project "
             "has none (design.new-files), place every part of the plan "
             "(design.place-symbol), set values and footprints, and connect the pins "
             "with connect-pins, add-power and labels. Mark unused pins with "
             "add-no-connect. Send steps that belong together as one design.batch "
             "call. Give every part its LCSC number from the plan as a field named "
             "LCSC (set-field). Do not touch the board yet.",
     "exit": "the schematic holds at least as many parts as the plan and every part has a footprint"},
    {"id": "erc", "title": "ERC",
     "tools": _PLAN + ("model.list-items", "run.kicad_erc", "run.render", "view.schematic",
                       "design.place-symbol") + _SCH,
     "goal": "Run run.kicad_erc (severity all) and fix every error in the schematic: "
             "unconnected pins, missing power flags or drivers, conflicting outputs. "
             "Wrong pin types of an imported part are corrected in the part itself "
             "(parts.edit-part). "
             "Run it again until no error is left. Say which warnings remain and why "
             "they are acceptable.",
     "exit": "the electrical rules check reports no error"},
    {"id": "board", "title": "Board",
     "tools": _PLAN + _PCB + ("model.list-items", "model.sch.set-footprint",
                              "design.search-footprints", "design.update-pcb",
                              "design.board-outline", "design.autoplace",
                              "design.place-group", "design.autoroute",
                              "design.ground-plane", "design.keepout", "design.clear-routing", "design.mounting-holes",
                              "design.refill-zones", "design.board-setup", "design.set-netclass",
                              "design.set-layers", "design.set-rules",
                              "design.set-diff-pairs", "design.set-stackup", "run.kicad_drc",
                              "run.render", "view.schematic", "view.pcb", "view.3d",
                              "view.current", "agent.ask"),
     "goal": "Take the schematic to a routed board: design.update-pcb, a board outline "
             "that fits the plan (design.board-outline), placement (design.autoplace, "
             "design.place-group for connectors at an edge), board rules for the fab "
             "(design.board-setup, design.set-rules), a keep-out where a datasheet asks "
             "for copper-free area such as a module antenna (design.keepout, before "
             "routing), routing of every net, ground "
             "included (design.autoroute), and only then a ground plane where the plan "
             "asks for one (design.ground-plane; its result names open connections). "
             "Finish with an empty ratsnest.",
     "exit": "the board has an outline, all parts of the schematic and no unrouted net"},
    {"id": "drc", "title": "DRC",
     "tools": _PLAN + _PCB + ("model.list-items", "run.kicad_drc", "run.render", "view.schematic",
                              "view.pcb", "view.3d", "view.current", "design.autoroute", "design.ground-plane", "design.keepout", "design.clear-routing",
                              "design.refill-zones",
                              "design.board-setup", "design.set-rules",
                              "design.set-netclass", "design.autoplace",
                              "design.set-diff-pairs", "design.set-stackup",
                              "design.place-group", "design.board-outline"),
     "goal": "Run run.kicad_drc (severity all) and fix every error on the board: "
             "clearance, courtyard overlap, tracks off pads, unconnected items. Run it "
             "again until no error and no unrouted net is left. Say which warnings "
             "remain.",
     "exit": "the design rules check reports no error and no unrouted net"},
    {"id": "outputs", "title": "Outputs",
     "tools": _PLAN + ("model.list-items", "run.export-fab", "run.fab-package", "run.export-3d",
                       "run.bom", "run.render", "view.schematic", "view.3d",
                       "design.search-parts"),
     "goal": "Produce the outputs: run.fab-package (the JLCPCB package with its audit: "
             "fix or report every part without an LCSC code and every rotation to "
             "check), run.export-fab (gerbers, drill, positions), run.bom with join "
             "true and run.export-3d (STEP) for the mechanical fit. Then list the bill "
             "of materials with the LCSC number and stock of every line.",
     "exit": "the fab package and the BOM exist and every part is in stock"},
)
STAGE_IDS = tuple(s["id"] for s in STAGES)
PARTS = STAGE_IDS.index("parts")
COMMON = "common"                  # the block of roles that several blocks need
# a worker of the fanned-out Parts stage: no agent.ask (it cannot wait for the
# user) and no plan.update (the coordinator merges what the workers propose)
PARTS_WORKER_TOOLS = ("plan.read", "plan.propose-parts") + _READ + (
    "design.search-parts", "design.search-footprints", "design.import-part")
_LOCK = threading.RLock()
_LIVE = set()                      # project dirs with a stage turn or worker running in this process
_LIVE_COUNT = {}                   # project dir -> turns running or handling their end


def _live_add(key):
    _LIVE_COUNT[key] = _LIVE_COUNT.get(key, 0) + 1
    _LIVE.add(key)


def _live_drop(key):
    _LIVE_COUNT[key] = _LIVE_COUNT.get(key, 1) - 1
    if _LIVE_COUNT[key] <= 0:
        _LIVE_COUNT.pop(key, None)
        _LIVE.discard(key)


class RunError(ValueError):
    def __init__(self, message, code=400):
        super().__init__(message)
        self.code = code


def _ev():
    import netloom                 # lazy: the viewer module is large
    return netloom


def _key(project_dir):
    return os.path.realpath(project_dir)


def _path(project_dir):
    return os.path.join(_ev().state_path(project_dir, "workflow"), RUN_FILE)


def load(project_dir):
    """The stored run, or None."""
    data = _ev().read_json(_path(project_dir))
    if not isinstance(data, dict) or not isinstance(data.get("stages"), list) \
            or len(data["stages"]) != len(STAGES):
        return None
    return data


def _store(project_dir, run):
    run["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    folder = os.path.dirname(_path(project_dir))
    os.makedirs(folder, exist_ok=True)
    tmp = _path(project_dir) + ".tmp-%d" % os.getpid()
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(run, fh, ensure_ascii=False, indent=1)
            fh.write("\n")
        os.replace(tmp, _path(project_dir))
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _say(project_dir, run, line):
    _ev().chat_append(project_dir, line, secrets.token_hex(4), channel=run["channel"],
                      role="agent")


def state(project_dir):
    """What the chat panel shows: None, or the run with its stages."""
    run = load(project_dir)
    if run is None:
        return None
    stalled = run["status"] == "running" and _key(project_dir) not in _LIVE
    return {"id": run["id"], "prompt": run["prompt"], "status": run["status"],
            "channel": run["channel"], "stage": run["stage"], "stalled": stalled,
            "stages": [{"id": spec["id"], "title": spec["title"], "status": st["status"],
                        "attempts": st.get("attempts", 0), "detail": st.get("detail", "")}
                       for spec, st in zip(STAGES, run["stages"])],
            "started": run.get("started"), "updated": run.get("updated")}


# ---- exit tests (deterministic; each returns (ok, detail)) -------------------- #

def lcsc_of(chosen):
    """The LCSC number of a plan's chosen entry, or ""."""
    if isinstance(chosen, dict):
        for key in ("lcsc", "supplier_pn", "code"):
            hit = LCSC_RE.search(str(chosen.get(key) or ""))
            if hit:
                return hit.group(0)
        return ""
    hit = LCSC_RE.search(str(chosen or ""))
    return hit.group(0) if hit else ""


def stock_of(code):
    """Units in stock for an LCSC number (the parts drawer's lookup, cached a day)."""
    import view_parts
    detail = view_parts.detail_lcsc(code)
    return max(int(detail.get("stock") or 0), int(detail.get("jlc_stock") or 0))


def _plan(project_dir):
    import agent_plan
    return agent_plan.load_plan(project_dir)


def _first(project_dir, ext):
    names = sorted(n for n in os.listdir(project_dir) if n.endswith(ext)
                   and not n.startswith((".", "_")))
    stem = os.path.basename(_key(project_dir))
    names.sort(key=lambda n: (os.path.splitext(n)[0] != stem, n))
    return os.path.join(project_dir, names[0]) if names else None


def exit_plan(project_dir):
    plan = _plan(project_dir)
    parts, blocks = len(plan["parts"]), len(plan["blocks"])
    if parts and blocks:
        return True, "%d block(s), %d part role(s)" % (blocks, parts)
    return False, "the plan has %d block(s) and %d part(s); it needs at least one of each" % (
        blocks, parts)


def parts_stock(project_dir):
    """(problems, checked) for the plan's chosen parts."""
    problems, checked = [], 0
    for part in _plan(project_dir)["parts"]:
        role = str(part.get("role"))[:60]
        chosen = part.get("chosen")
        if not chosen:
            problems.append("%s: no part chosen" % role)
            continue
        code = lcsc_of(chosen)
        if not code:
            problems.append("%s: the chosen part has no LCSC number" % role)
            continue
        try:
            stock = stock_of(code)
        except Exception as exc:
            problems.append("%s: stock of %s could not be read (%s)" % (role, code, str(exc)[:80]))
            continue
        checked += 1
        if stock < 1:
            problems.append("%s: %s is out of stock" % (role, code))
    return problems, checked


def exit_parts(project_dir):
    if not _plan(project_dir)["parts"]:
        return False, "the plan lists no parts"
    problems, checked = parts_stock(project_dir)
    if problems:
        return False, "; ".join(problems[:6]) + (" …" if len(problems) > 6 else "")
    return True, "%d part(s) chosen, all in stock" % checked


def _symbols(project_dir):
    """[(ref, footprint)] of the non-power symbols of the first schematic."""
    from netloomcore.schematic import document as sch_document
    path = _first(project_dir, ".kicad_sch")
    if not path:
        return None
    doc, _rev = sch_document.load_document(path)
    out = []
    for sym in doc.get("symbols") or []:
        ref = str(sym.get("ref") or "")
        if ref.startswith("#") or sym.get("power") or sym.get("unit", 1) != 1:
            continue
        fp = next((f.get("text") for f in sym.get("fields") or []
                   if f.get("name") == "Footprint"), "")
        out.append((ref, "" if fp in (None, "~") else str(fp)))
    return out


def exit_schematic(project_dir):
    symbols = _symbols(project_dir)
    if symbols is None:
        return False, "the project has no schematic"
    want = len(_plan(project_dir)["parts"])
    if len(symbols) < max(1, want):
        return False, "the schematic has %d part(s), the plan lists %d" % (len(symbols), want)
    bare = [ref for ref, fp in symbols if not fp]
    if bare:
        return False, "no footprint on: %s" % ", ".join(bare[:10])
    if any(g.get("status") == "pending" for g in _ev().read_ghosts(project_dir)):
        return False, "staged edits are still waiting for Apply or Dismiss"
    return True, "%d part(s), each with a footprint" % len(symbols)


def exit_erc(project_dir):
    import agent_core
    res = agent_core._run_check(project_dir, "run.kicad_erc", {"severity": "all"})
    report = res.get("report")
    if not res.get("ok") or not isinstance(report, dict):
        return False, "the ERC did not run (%s)" % str(res.get("error") or res.get("exit"))[:160]
    rows = report.get("violations") or []
    errors = [v for v in rows if v.get("severity") == "error"]
    if errors:
        kinds = sorted({str(v.get("type") or "error") for v in errors})
        return False, "%d ERC error(s): %s" % (len(errors), ", ".join(kinds[:6]))
    return True, "0 errors, %d warning(s)" % len(rows)


def _board_facts(project_dir):
    from netloomcore.board import document as pcb_document
    path = _first(project_dir, ".kicad_pcb")
    if not path:
        return None
    doc, _rev = pcb_document.load_document(path)
    return {"file": os.path.basename(path), "footprints": len(doc.get("footprints") or []),
            "outline": sum(1 for g in doc.get("graphics") or []
                           if g.get("layer") == "Edge.Cuts")}


def _status(project_dir):
    import agent_core
    return agent_core.board_status(project_dir)


def exit_board(project_dir):
    facts = _board_facts(project_dir)
    if facts is None:
        return False, "the project has no board"
    if not facts["outline"]:
        return False, "the board has no outline"
    symbols = _symbols(project_dir) or []
    if facts["footprints"] < len(symbols):
        return False, "the board has %d footprint(s), the schematic %d part(s)" % (
            facts["footprints"], len(symbols))
    status = _status(project_dir)
    if not status["ran"]:
        return False, "the DRC did not run (%s)" % str(status.get("reason"))[:160]
    if status["unrouted_nets"]:
        return False, "%d net(s) are not routed" % status["unrouted_nets"]
    return True, "%d footprint(s), outline drawn, ratsnest empty" % facts["footprints"]


def exit_drc(project_dir):
    if _board_facts(project_dir) is None:
        return False, "the project has no board"
    status = _status(project_dir)
    if not status["ran"]:
        return False, "the DRC did not run (%s)" % str(status.get("reason"))[:160]
    errors = sum(status["errors"].values())
    if errors or status["unrouted_nets"]:
        kinds = ", ".join(sorted(status["errors"])[:6])
        return False, "%d DRC error(s)%s, %d unrouted net(s)" % (
            errors, (" (" + kinds + ")") if kinds else "", status["unrouted_nets"])
    return True, "0 errors, 0 unrouted nets, %d warning(s)" % sum(status["warnings"].values())


def exit_outputs(project_dir):
    fab = os.path.join(project_dir, "fab")
    zips = [n for n in (os.listdir(fab) if os.path.isdir(fab) else []) if n.endswith("-fab.zip")]
    if not zips:
        return False, "no fab package was written (run.export-fab)"
    bom = os.path.join(project_dir, "bom")
    if not any(n.endswith(".csv") for n in (os.listdir(bom) if os.path.isdir(bom) else [])):
        return False, "no BOM was written (run.bom)"
    problems, checked = parts_stock(project_dir)
    if problems:
        return False, "; ".join(problems[:6])
    return True, "fab package %s, BOM written, %d part(s) in stock" % (zips[0], checked)


EXIT = {"plan": exit_plan, "parts": exit_parts, "schematic": exit_schematic,
        "erc": exit_erc, "board": exit_board, "drc": exit_drc, "outputs": exit_outputs}


def check_stage(project_dir, stage_id):
    """(ok, detail) of a stage's exit test; a test that breaks has not passed."""
    try:
        ok, detail = EXIT[stage_id](project_dir)
        return bool(ok), str(detail)
    except Exception as exc:
        return False, "the exit test could not run: %s" % (str(exc)[:200] or type(exc).__name__)


# ---- the run ------------------------------------------------------------------ #

def stage_text(run, index, note=""):
    """The message of one stage turn."""
    spec = STAGES[index]
    done = ["%s: %s" % (STAGES[i]["title"], st.get("detail") or "passed")
            for i, st in enumerate(run["stages"][:index]) if st["status"] == "approved"]
    lines = ["Board run, stage %d of %d: %s." % (index + 1, len(STAGES), spec["title"]),
             "", "What the user asked for:", run["prompt"], ""]
    if done:
        lines += ["Stages already approved by the user:"] + ["- " + d for d in done] + [""]
    lines += ["Your task in this stage:", spec["goal"], "",
              "The stage is done when %s. This is checked by the tool after your turn, "
              "so finish the work instead of describing it. You only have this stage's "
              "tools; leave the later stages alone. Edits are applied directly. End "
              "with a short summary of what you did." % spec["exit"]]
    if note:
        lines += ["", note]
    return "\n".join(lines)


def _write_gate(project_dir, run, index, question, choices):
    ev = _ev()
    gate = {"id": secrets.token_hex(4), "kind": "board_run",
            "stage": "Board run: %s" % STAGES[index]["title"],
            "question": question, "choices": choices, "run": run["id"],
            "channel": run["channel"], "ts": time.strftime("%Y-%m-%d %H:%M:%S")}
    wf = ev.state_path(project_dir, "workflow")
    os.makedirs(wf, exist_ok=True)
    tmp = os.path.join(wf, "gate.json.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(gate, fh, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, os.path.join(wf, "gate.json"))
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    run["gate"] = gate["id"]
    return gate["id"]


def _begin_stage(project_dir, run, note=""):
    """Start the turn of run["stage"]; the run is stored as running first."""
    ev = _ev()
    index = run["stage"]
    spec, st = STAGES[index], run["stages"][index]
    st["status"] = "running"
    st["attempts"] = st.get("attempts", 0) + 1
    st["detail"] = ""
    run.update(status="running", gate=None, question=None, conflicts=None, fanout=None)
    groups = _part_groups(project_dir) if index == PARTS else []
    if len(groups) > 1:
        _begin_fanout(project_dir, run, groups, note)
        return
    _store(project_dir, run)
    _say(project_dir, run, "Board run, stage %d of %d: %s%s" % (
        index + 1, len(STAGES), spec["title"],
        "" if st["attempts"] == 1 else " (attempt %d)" % st["attempts"]))
    key = _key(project_dir)
    _live_add(key)

    def done(result):
        try:
            _stage_done(project_dir, run["id"], index, result or {})
        finally:
            _live_drop(key)

    try:
        ev.start_agent_turn(project_dir, stage_text(run, index, note), secrets.token_hex(4),
                            run["channel"], [], "all",
                            stage={"tools": list(spec["tools"]), "steps": STAGE_STEPS},
                            done=done)
    except BaseException:
        _live_drop(key)
        raise


def _block_name(block):
    if isinstance(block, dict):
        block = block.get("name") or block.get("title") or block.get("block")
    return str(block).strip() if block else ""


def _part_groups(project_dir):
    """[(block, [role, ...])] for the Parts workers: the plan's blocks in order, then
    COMMON; a role without a block, or with one the plan does not list, is COMMON's.
    Blocks without roles are left out."""
    try:
        plan = _plan(project_dir)
    except ValueError:
        return []
    names = {}
    for block in plan["blocks"]:
        name = _block_name(block)
        if name and name.casefold() != COMMON:
            names.setdefault(name.casefold(), name)
    if len(names) < 2:  # a plan with at most one block keeps the single turn
        return []
    groups = {key: [] for key in names}
    groups[COMMON] = []
    for part in plan["parts"]:
        key = str(part.get("block") or "").strip().casefold()
        groups[key if key in names else COMMON].append(part["role"])
    return [(names.get(key, COMMON), roles) for key, roles in groups.items() if roles]


def worker_text(run, block, roles, number, total, note=""):
    lines = ["Board run, Parts stage, worker %d of %d." % (number, total),
             "", "What the user asked for:", run["prompt"], "",
             "block: %s" % block, "Research only the parts of this block. Its roles:"]
    lines += ["- " + role for role in roles]
    lines += ["", "For each role search for a real part (source jlcpcb, min_stock 1, a "
              "basic part if possible, check the key value in the datasheet where it "
              "matters). Every chosen part needs an LCSC number (Cxxxx) and must be in "
              "stock. Record the result of ALL roles with ONE call of plan.propose-parts "
              "(block \"%s\"; per role: role, chosen, alternatives, note). You cannot ask "
              "the user: when a role needs the user's decision, leave it without a chosen "
              "part and say in its note what to decide. Other workers research the other "
              "blocks at the same time; do not touch their roles. End with a short "
              "summary." % block]
    if note:
        lines += ["", note]
    return "\n".join(lines)


def _begin_fanout(project_dir, run, groups, note):
    """Start one worker turn per group on <run channel>-<n>; the run is stored first."""
    import agent_plan
    ev = _ev()
    index = run["stage"]
    pattern = os.path.join(ev.state_path(project_dir, "workflow"), agent_plan.PARTS_GLOB)
    for path in glob.glob(pattern):
        try:
            os.unlink(path)            # leftovers of a crashed run must not leak into the merge
        except OSError:
            pass
    fan_id = secrets.token_hex(4)
    workers = [{"channel": "%s-%d" % (run["channel"], n), "block": block, "done": False}
               for n, (block, _roles) in enumerate(groups, 1)]
    run["fanout"] = {"id": fan_id, "workers": workers}
    _store(project_dir, run)
    attempts = run["stages"][index]["attempts"]
    _say(project_dir, run, "Board run, stage %d of %d: %s%s, %d workers (%s)" % (
        index + 1, len(STAGES), STAGES[index]["title"],
        "" if attempts == 1 else " (attempt %d)" % attempts, len(groups),
        ", ".join(block for block, _roles in groups)))
    key = _key(project_dir)
    for n, (block, roles) in enumerate(groups, 1):
        channel = workers[n - 1]["channel"]

        def done(result, channel=channel):
            try:
                _worker_done(project_dir, run["id"], fan_id, channel, result or {})
            finally:
                _live_drop(key)
        _live_add(key)
        try:
            ev.start_agent_turn(project_dir, worker_text(run, block, roles, n, len(groups), note),
                                secrets.token_hex(4), channel, [], "all",
                                stage={"tools": list(PARTS_WORKER_TOOLS), "steps": STAGE_STEPS},
                                done=done)
        except BaseException:
            _live_drop(key)
            raise


def worker_channels(project_dir, channel):
    """The channels of the Parts workers of the run on `channel` (for stop)."""
    run = load(project_dir)
    if run is None or run["channel"] != channel or not run.get("fanout"):
        return []
    return [w["channel"] for w in run["fanout"]["workers"]]


def _worker_done(project_dir, run_id, fan_id, channel, result):
    """A worker ended (done, failed, stopped, or waiting, which counts as done)."""
    with _LOCK:
        run = load(project_dir)
        fan = run and run.get("fanout")
        if not fan or run["id"] != run_id or fan["id"] != fan_id or run["status"] != "running":
            return                              # aborted or replaced meanwhile
        for worker in fan["workers"]:
            if worker["channel"] == channel:
                worker["done"] = True
        fan["stopped"] = bool(fan.get("stopped") or result.get("stopped"))
        if all(w["done"] for w in fan["workers"]):
            _fan_finish(project_dir, run)       # exactly once: the lock orders the last two
        else:
            _store(project_dir, run)


def _fan_finish(project_dir, run):
    """All workers ended: merge their files, ask about conflicts, then the exit test."""
    import agent_plan
    fan, run["fanout"] = run["fanout"], None
    if fan.get("stopped"):
        _stopped(project_dir, run, PARTS)
        return
    failure = None
    try:
        merged = agent_plan.merge_parts(project_dir)
    except ValueError as exc:
        merged, failure = {"conflicts": []}, "the workers' files could not be merged: %s" % exc
    if merged["conflicts"]:
        run["conflicts"] = merged["conflicts"]
        _ask_conflict(project_dir, run)
        return
    _judge(project_dir, run, PARTS, {}, failure)


def _ask_conflict(project_dir, run):
    conflict = run["conflicts"][0]
    run["status"] = "waiting"
    _write_gate(project_dir, run, run["stage"],
                "The workers chose different parts for the role \"%s\": %s. Which one "
                "should the plan use? The other stays as an alternative."
                % (conflict["role"], " or ".join(conflict["mpns"])),
                list(conflict["mpns"]) + ["abort"])
    _store(project_dir, run)


def _stage_done(project_dir, run_id, index, result):
    """A stage turn ended: question, stop, or the exit test and what follows."""
    with _LOCK:
        run = load(project_dir)
        if run is None or run["id"] != run_id or run["stage"] != index \
                or run["status"] != "running":
            return                              # aborted or replaced meanwhile
        spec, st = STAGES[index], run["stages"][index]
        if result.get("status") == "waiting" and result.get("gate_id"):
            st["attempts"] -= 1                 # a question is not a failed try
            run.update(status="waiting", question=str(result["gate_id"]))
            _store(project_dir, run)
            return
        if result.get("stopped"):
            _stopped(project_dir, run, index)
            return
        _judge(project_dir, run, index, result)


def _stopped(project_dir, run, index):
    run["stages"][index].update(status="failed", detail="stopped by you")
    run["status"] = "waiting"
    _write_gate(project_dir, run, index,
                "Stage %d of %d, %s, was stopped. Run it again?"
                % (index + 1, len(STAGES), STAGES[index]["title"]), ["retry", "abort"])
    _store(project_dir, run)


def _judge(project_dir, run, index, result, failure=None):
    """The stage's turn(s) ended: the exit test, then the gate, a retry or a failure
    gate. `failure` stands in for the exit test when something before it failed."""
    spec, st = STAGES[index], run["stages"][index]
    ok, detail = (False, failure) if failure else check_stage(project_dir, spec["id"])
    st["detail"] = detail
    if ok:
        st["status"] = "passed"
        run["status"] = "waiting"
        last = index == len(STAGES) - 1
        _say(project_dir, run, "Exit test passed: %s." % detail)
        _write_gate(project_dir, run, index,
                    "Stage %d of %d, %s, passed its test: %s.\n\n%s"
                    % (index + 1, len(STAGES), spec["title"], detail,
                       "Approve to finish the run." if last else
                       "Approve to go on with %s, or revise with a comment."
                       % STAGES[index + 1]["title"]),
                    ["approve", "revise", "abort"])
        _store(project_dir, run)
        return
    _say(project_dir, run, "Exit test not passed: %s." % detail)
    if st["attempts"] < MAX_ATTEMPTS and not (result.get("ok") is False
                                              and "LLM call failed" in str(result.get("reason"))):
        _begin_stage(project_dir, run,
                     "The stage was tried before and its test did not pass: %s. "
                     "Fix exactly that." % detail)
        return
    st["status"] = "failed"
    run["status"] = "waiting"
    _write_gate(project_dir, run, index,
                "Stage %d of %d, %s, did not pass its test after %d attempt(s): %s.\n\n"
                "Retry (add a comment to steer it), or abort the run."
                % (index + 1, len(STAGES), spec["title"], st["attempts"], detail),
                ["retry", "abort"])
    _store(project_dir, run)


def plan_steps_text(project_dir):
    """The stored plan's steps as a bullet list ("" when there are none or the plan is unreadable)."""
    try:
        steps = _plan(project_dir).get("steps") or []
    except (ValueError, OSError):
        return ""
    return "\n".join("- %s" % s["text"] for s in steps)


def _from_plan(project_dir, run):
    """Reuse the stored plan: a complete one approves the Plan stage and the run
    begins at Parts; otherwise it begins at Plan and the note says why."""
    try:
        ok, detail = exit_plan(project_dir)
    except (ValueError, OSError) as exc:
        ok, detail = False, "the stored plan could not be read: %s" % str(exc)[:200]
    if ok:
        run["stages"][0].update(status="approved", detail="Plan: %s" % detail)
        run["stage"] = 1
        _say(project_dir, run, "Plan stage skipped: the stored plan is complete (%s)." % detail)
        return ""
    steps = plan_steps_text(project_dir)
    _say(project_dir, run, "The stored plan was incomplete (%s); the run begins at the "
         "Plan stage." % detail)
    return ("The run was started from a stored plan, but the plan was incomplete: %s. "
            "Complete it in this stage (blocks and part roles)." % detail
            + (("\n\nSteps of the stored plan:\n" + steps) if steps else ""))


def start(project_dir, prompt, channel=None, from_plan=False):
    """Begin a run; a run that is still open must be aborted first."""
    ev = _ev()
    prompt = str(prompt or "").strip()
    if not prompt:
        raise RunError("describe the board to build")
    if len(prompt) > PROMPT_MAX:
        raise RunError("the description is over %d characters" % PROMPT_MAX, 413)
    channel = channel or ev.CHAT_MAIN
    with _LOCK:
        old = load(project_dir)
        if old and old["status"] in ("running", "waiting"):
            raise RunError("a board run is already open in this project; finish or "
                           "abort it first", 409)
        run = {"id": secrets.token_hex(4), "prompt": prompt, "channel": channel,
               "status": "running", "stage": 0, "gate": None, "question": None,
               "stages": [{"status": "pending", "attempts": 0, "detail": ""} for _ in STAGES],
               "started": time.strftime("%Y-%m-%d %H:%M:%S")}
        _say(project_dir, run, "Board run started: %s. You approve each stage."
             % " → ".join(s["title"] for s in STAGES))
        note = _from_plan(project_dir, run) if from_plan else ""
        _begin_stage(project_dir, run, note)
    return state(project_dir)


def is_gate(gate):
    return isinstance(gate, dict) and gate.get("kind") == "board_run"


def on_answer(project_dir, gate, choice, comment=""):
    """The user answered a stage gate (answer.json is already written)."""
    with _LOCK:
        run = load(project_dir)
        if run is None or run.get("gate") != str(gate.get("id")) or run["status"] != "waiting":
            return
        index = run["stage"]
        st = run["stages"][index]
        _say(project_dir, run, "You chose: %s%s" % (choice, (" — " + comment) if comment else ""))
        if choice == "abort":
            run.update(status="aborted", gate=None)
            _store(project_dir, run)
            _say(project_dir, run, "Board run aborted at stage %d of %d. What was built "
                 "so far stays in the project." % (index + 1, len(STAGES)))
            return
        if run.get("conflicts"):                 # the owner picked one part number of a role
            import agent_plan
            conflict = run["conflicts"].pop(0)
            agent_plan.resolve_conflict(project_dir, conflict["role"], choice)
            if run["conflicts"]:
                _ask_conflict(project_dir, run)
            else:
                run.update(status="running", gate=None, conflicts=None)
                _judge(project_dir, run, index, {})
            return
        if choice == "approve" and st["status"] == "passed":
            st["status"] = "approved"
            if index == len(STAGES) - 1:
                run.update(status="done", gate=None)
                _store(project_dir, run)
                _say(project_dir, run, "Board run finished: all %d stages passed and "
                     "were approved." % len(STAGES))
                return
            run["stage"] = index + 1
            _begin_stage(project_dir, run)
            return
        # revise or retry: the same stage again, steered by the comment
        st["attempts"] = 0
        _begin_stage(project_dir, run,
                     ("The user asks for this change: %s" % comment) if comment else
                     "The user asked you to do this stage again.")


def pending_question(project_dir, gate_id):
    """True when this agent.ask question was asked by the open run's stage turn."""
    run = load(project_dir)
    return bool(run and run["status"] == "waiting" and run.get("question") == str(gate_id))


def on_question_answer(project_dir, answer_text):
    """The user answered a stage turn's agent.ask: the stage goes on with it."""
    with _LOCK:
        run = load(project_dir)
        if run is None or run["status"] != "waiting" or not run.get("question"):
            return
        _begin_stage(project_dir, run, "You asked the user a question in this stage. "
                                       "Their answer: %s" % answer_text)


def resume(project_dir):
    """Run a stalled stage again (the viewer was restarted in the middle of it)."""
    with _LOCK:
        run = load(project_dir)
        if run is None or run["status"] != "running":
            raise RunError("there is no stalled board run", 409)
        if _key(project_dir) in _LIVE:
            raise RunError("the stage is still running", 409)
        run["stages"][run["stage"]]["attempts"] = 0
        _begin_stage(project_dir, run, "This stage was interrupted before; check what "
                                       "is already there and finish it.")
    return state(project_dir)


def abort(project_dir):
    ev = _ev()
    with _LOCK:
        run = load(project_dir)
        if run is None or run["status"] not in ("running", "waiting"):
            raise RunError("there is no open board run", 409)
        run.update(status="aborted")
        gate_id, run["gate"] = run.get("gate"), None
        _store(project_dir, run)
        gate_path = os.path.join(ev.state_path(project_dir, "workflow"), "gate.json")
        gate = ev.read_json(gate_path)
        if gate_id and isinstance(gate, dict) and str(gate.get("id")) == gate_id:
            try:
                os.remove(gate_path)
            except OSError:
                pass
        _say(project_dir, run, "Board run aborted. What was built so far stays in the project.")
    ev.agent_turn_stop(project_dir, run["channel"])
    return state(project_dir)
