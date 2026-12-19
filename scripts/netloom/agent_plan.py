"""The project's design plan and notes: .netloom/plan.json + .netloom/notes.md.

plan.json holds blocks / parts / decisions / next (unknown fields are kept
everywhere); notes.md is free text. Everything is validated before anything
is written, and a stored file that is broken is reported, never replaced.
"""

import copy
import json
import glob
import os
import re
import tempfile

PLAN_DIR = ".netloom"
PLAN_FILE = "plan.json"
NOTES_FILE = "notes.md"
NOTES_MAX_BYTES = 64 * 1024
LISTS = ("blocks", "parts", "decisions", "next")
EDIT_LISTS = LISTS + ("steps",)              # lists plan.update can add to / remove from
WORKFLOW_DIR = "workflow"                    # under .netloom: files of a run in progress
PARTS_GLOB = "parts-*.json"                  # one per block, written by plan.propose-parts
STEP_STATES = ("waiting", "doing", "done")   # plan["steps"]: what the agent is working through


def _paths(project_dir):
    base = os.path.join(project_dir, PLAN_DIR)
    return base, os.path.join(base, PLAN_FILE), os.path.join(base, NOTES_FILE)


def empty_plan():
    return {key: [] for key in LISTS}


def validate(plan):
    """plan dict with the four lists filled in; ValueError names the problem."""
    if not isinstance(plan, dict):
        raise ValueError("plan must be an object")
    for key in LISTS:
        if plan.get(key) is None:
            plan[key] = []
        elif not isinstance(plan[key], list):
            raise ValueError("%s must be a list" % key)
    for i, part in enumerate(plan["parts"]):
        if not isinstance(part, dict):
            raise ValueError("parts[%d] must be an object" % i)
        if "role" not in part or not isinstance(part["role"], str) or not part["role"]:
            raise ValueError("parts[%d] needs a role (non-empty string)" % i)
        if part.get("block") is not None and not isinstance(part["block"], str):
            raise ValueError("parts[%d].block must be a string" % i)
        if part.get("alternatives") is not None and not isinstance(part["alternatives"], list):
            raise ValueError("parts[%d].alternatives must be a list" % i)
        out = part.get("ruled_out")
        if out is None:
            continue
        if not isinstance(out, list):
            raise ValueError("parts[%d].ruled_out must be a list" % i)
        for j, entry in enumerate(out):
            where = "parts[%d].ruled_out[%d]" % (i, j)
            if not isinstance(entry, dict):
                raise ValueError("%s must be an object" % where)
            for field in ("mpn", "why"):
                if not isinstance(entry.get(field), str) or not entry[field]:
                    raise ValueError("%s needs %s (non-empty string)" % (where, field))
    for i, item in enumerate(plan["next"]):
        if not isinstance(item, str):
            raise ValueError("next[%d] must be a string" % i)
    steps = plan.get("steps")
    if steps is not None:
        if not isinstance(steps, list):
            raise ValueError("steps must be a list")
        for i, step in enumerate(steps):
            if not isinstance(step, dict):
                raise ValueError("steps[%d] must be an object" % i)
            if not isinstance(step.get("text"), str) or not step["text"].strip():
                raise ValueError("steps[%d] needs text (non-empty string)" % i)
            if step.get("status") not in STEP_STATES:
                raise ValueError("steps[%d].status must be one of %s"
                                 % (i, ", ".join(STEP_STATES)))
    return plan


def load_plan(project_dir):
    """the stored plan, or an empty one when no file exists (nothing is created)."""
    path = _paths(project_dir)[1]
    if not os.path.exists(path):
        return empty_plan()
    try:
        with open(path, encoding="utf-8") as fh:
            plan = json.load(fh)
    except (ValueError, OSError) as exc:
        raise ValueError("stored %s/%s is unreadable: %s" % (PLAN_DIR, PLAN_FILE, exc))
    try:
        return validate(plan)
    except ValueError as exc:
        raise ValueError("stored %s/%s is not a valid plan: %s" % (PLAN_DIR, PLAN_FILE, exc))


def load_notes(project_dir):
    path = _paths(project_dir)[2]
    if not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def merge_patch(target, patch):
    """RFC 7386 JSON merge patch (returns a new value; inputs untouched)."""
    if not isinstance(patch, dict):
        return copy.deepcopy(patch)
    result = dict(target) if isinstance(target, dict) else {}
    for key, value in patch.items():
        if value is None:
            result.pop(key, None)
        else:
            result[key] = merge_patch(result.get(key), value)
    return result


def _atomic_write(directory, path, text):
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _check_notes(notes):
    if notes is not None:
        if not isinstance(notes, str):
            raise ValueError("notes must be a string")
        if len(notes.encode("utf-8")) > NOTES_MAX_BYTES:
            raise ValueError("notes are larger than 64 KiB (UTF-8); shorten them")


def _list_edits(value, name, entry):
    """{list name: [entries]} of an add / remove argument, checked."""
    if value is None or value == {}:      # some backends send {} for an unused argument
        return {}
    if not isinstance(value, dict):
        raise ValueError("%s must be an object like {\"decisions\": [...]}" % name)
    for key, entries in value.items():
        if key not in EDIT_LISTS:
            raise ValueError("%s: %s is not a list of the plan (%s)"
                             % (name, key, ", ".join(EDIT_LISTS)))
        if not isinstance(entries, list) or not entries:
            raise ValueError("%s.%s must be a non-empty list" % (name, key))
        for item in entries:
            entry(key, item)
    return value


def edit_lists(plan, patch=None, add=None, remove=None):
    """`plan` with entries taken out of its lists by position (0-based, as
    plan.read shows them) and others put at the end; the rest of each list
    stays. A list named here cannot also be replaced by the patch."""
    def index(key, i):
        if isinstance(i, bool) or not isinstance(i, int):
            raise ValueError("remove.%s takes positions (0 is the first entry)" % key)
    remove = _list_edits(remove, "remove", index)
    add = _list_edits(add, "add", lambda key, item: None)
    both = sorted((set(add) | set(remove)) & set(patch or {}))
    if both:
        raise ValueError("%s: either replace the list in the patch or use add / "
                         "remove, not both" % ", ".join(both))
    for key, positions in remove.items():
        have = plan.get(key) or []
        bad = sorted(i for i in set(positions) if not 0 <= i < len(have))
        if bad:
            raise ValueError("remove.%s: no entry %s (the list has %d)"
                             % (key, ", ".join(str(i) for i in bad), len(have)))
        plan[key] = [item for i, item in enumerate(have) if i not in set(positions)]
    for key, entries in add.items():
        plan[key] = list(plan.get(key) or []) + copy.deepcopy(entries)
    return plan


def update(project_dir, patch=None, notes=None, add=None, remove=None):
    """validate everything, then write plan.json and/or notes.md."""
    if patch is None and notes is None and add is None and remove is None:
        raise ValueError("plan.update needs a patch, add, remove and/or notes")
    if patch is not None and not isinstance(patch, dict):
        raise ValueError("patch must be an object")
    _check_notes(notes)
    plan = load_plan(project_dir)
    changed = patch is not None or add is not None or remove is not None
    if changed:
        plan = edit_lists(copy.deepcopy(plan), patch, add, remove)
        if patch is not None:
            plan = merge_patch(plan, patch)
        plan = validate(plan)
    return _store(project_dir, plan, changed, notes)


def replace(project_dir, plan, notes=None):
    """store `plan` whole (the plan card's save). A stored file that cannot be
    read does not block a valid replacement; it is kept as plan.json.broken."""
    _check_notes(notes)
    plan = validate(copy.deepcopy(plan))
    try:
        load_plan(project_dir)
    except ValueError:
        path = _paths(project_dir)[1]
        os.replace(path, path + ".broken")
    return _store(project_dir, plan, True, notes)


def _store(project_dir, plan, write_plan, notes):
    base, plan_path, notes_path = _paths(project_dir)
    os.makedirs(base, exist_ok=True)
    if write_plan:
        _atomic_write(base, plan_path, json.dumps(plan, indent=2, ensure_ascii=False) + "\n")
    if notes is not None:
        _atomic_write(base, notes_path, notes)
    return plan, load_notes(project_dir)


# ---- parts proposed per block, merged into the plan ------------------------ #

def _workflow_dir(project_dir):
    return os.path.join(project_dir, PLAN_DIR, WORKFLOW_DIR)


def _key(mpn):
    """what two spellings of one part number share: a string or its mpn / lcsc / name."""
    if isinstance(mpn, dict):
        mpn = mpn.get("mpn") or mpn.get("lcsc") or mpn.get("name")
    return "" if mpn is None else str(mpn).strip().casefold()


def _role_key(role):
    return role.strip().casefold()


def _label(mpn):
    return mpn.strip() if isinstance(mpn, str) else (
        str(mpn.get("mpn") or mpn.get("lcsc") or mpn.get("name") or mpn))


def propose_parts(project_dir, block, parts):
    """write the parts one worker found for `block` to .netloom/workflow/
    parts-<block>.json; plan.json is not touched. A role without a chosen part
    is an open question, kept with its note. A second call for a block replaces
    the first."""
    if not isinstance(block, str) or not block.strip():
        raise ValueError("plan.propose-parts needs a block (non-empty string)")
    if not isinstance(parts, list) or not parts:
        raise ValueError("plan.propose-parts needs parts: a non-empty list of "
                         "{role, chosen, alternatives, note}")
    clean = []
    for i, part in enumerate(parts):
        where = "parts[%d]" % i
        if not isinstance(part, dict):
            raise ValueError("%s must be an object" % where)
        if not isinstance(part.get("role"), str) or not part["role"].strip():
            raise ValueError("%s needs a role (non-empty string)" % where)
        alts = part.get("alternatives")
        if alts is not None and not isinstance(alts, list):
            raise ValueError("%s.alternatives must be a list" % where)
        if part.get("note") is not None and not isinstance(part["note"], str):
            raise ValueError("%s.note must be a string" % where)
        entry = {"role": part["role"].strip(), "alternatives": list(alts or [])}
        if _key(part.get("chosen")):
            entry["chosen"] = part["chosen"]
        if part.get("note"):
            entry["note"] = part["note"]
        clean.append(entry)
    block = block.strip()
    directory = _workflow_dir(project_dir)
    os.makedirs(directory, exist_ok=True)
    name = "parts-%s.json" % (re.sub(r"[^\w.-]+", "-", block).strip(".-") or "block")
    _atomic_write(directory, os.path.join(directory, name),
                  json.dumps({"block": block, "parts": clean}, indent=2,
                             ensure_ascii=False) + "\n")
    return {"block": block, "file": "%s/%s/%s" % (PLAN_DIR, WORKFLOW_DIR, name),
            "parts": len(clean)}


def _read_parts_files(project_dir):
    proposals = []
    for path in sorted(glob.glob(os.path.join(_workflow_dir(project_dir), PARTS_GLOB))):
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict) or not isinstance(data.get("parts"), list):
                raise ValueError("needs a parts list")
            for part in data["parts"]:
                if not isinstance(part, dict) or not isinstance(part.get("role"), str) \
                        or not part["role"].strip():
                    raise ValueError("every part needs a role")
        except (ValueError, OSError) as exc:
            raise ValueError("%s is unreadable: %s" % (os.path.basename(path), exc))
        proposals.append((path, data))
    return proposals


def merge_parts(project_dir):
    """combine the parts-*.json files into plan.json (every role once, with
    block, chosen and alternatives) and delete them. Returns {"plan", "conflicts"}:
    a role two files chose different part numbers for is stored without a chosen
    part, both numbers among its alternatives, and listed as
    {"role", "mpns"} until resolve_conflict picks one. Same part number twice
    (case and surrounding spaces ignored) is no conflict. Nothing is written when
    a file is unreadable."""
    proposals = _read_parts_files(project_dir)
    plan = load_plan(project_dir)
    if not proposals:
        return {"plan": plan, "conflicts": []}
    merged, picks = {}, {}
    for part in plan["parts"]:
        merged.setdefault(_role_key(part["role"]), copy.deepcopy(part))
    for _path, data in proposals:
        block = data.get("block") if isinstance(data.get("block"), str) else ""
        for part in data["parts"]:
            key = _role_key(part["role"])
            entry = merged.setdefault(key, {"role": part["role"].strip()})
            if block and not (key in picks and entry.get("block")):
                entry["block"] = block
            seen = picks.setdefault(key, {"chosen": [], "alts": list(entry.get("alternatives") or [])})
            if _key(part.get("chosen")):
                seen["chosen"].append(part["chosen"])
            seen["alts"].extend(part.get("alternatives") or [])
            if part.get("note") and part["note"] not in (entry.get("note") or ""):
                entry["note"] = "; ".join(filter(None, [entry.get("note"), part["note"]]))
    conflicts = []
    for key, seen in picks.items():
        entry = merged[key]
        distinct = {}
        for mpn in seen["chosen"]:
            distinct.setdefault(_key(mpn), mpn)
        if distinct:
            entry.pop("chosen", None)
        if len(distinct) == 1:
            entry["chosen"] = next(iter(distinct.values()))
        elif distinct:
            conflicts.append({"role": entry["role"], "mpns": [_label(m) for m in distinct.values()]})
        elif entry.get("chosen"):
            distinct[_key(entry["chosen"])] = entry["chosen"]
        alts = {}
        pool = seen["alts"] + (list(distinct.values()) if len(distinct) > 1 else [])
        for mpn in pool:
            alts.setdefault(_key(mpn), mpn)
        if entry.get("chosen"):
            alts.pop(_key(entry["chosen"]), None)
        entry["alternatives"] = list(alts.values())
    plan["parts"] = [merged[k] for k in _ordered(plan["parts"], merged)]
    plan = validate(plan)
    _store(project_dir, plan, True, None)
    for path, _data in proposals:
        os.unlink(path)
    return {"plan": plan, "conflicts": conflicts}


def _ordered(existing, merged):
    """the stored roles first, in their order, then the new ones as found."""
    first = [_role_key(p["role"]) for p in existing]
    return list(dict.fromkeys(first + list(merged)))


def resolve_conflict(project_dir, role, mpn):
    """choose `mpn` for `role`; a number the role had as chosen or alternative
    keeps its spelling, the others stay (or become) alternatives. Returns the plan."""
    plan = load_plan(project_dir)
    key = _role_key(role) if isinstance(role, str) else ""
    part = next((p for p in plan["parts"] if _role_key(p["role"]) == key), None)
    if part is None:
        raise ValueError("the plan has no part with role %r" % role)
    if not _key(mpn):
        raise ValueError("resolving %r needs the part number to choose" % role)
    options = ([part["chosen"]] if part.get("chosen") else []) + list(part.get("alternatives") or [])
    chosen = next((o for o in options if _key(o) == _key(mpn)), mpn)
    others = {}
    for o in options:
        if _key(o) != _key(chosen):
            others.setdefault(_key(o), o)
    part["chosen"] = chosen
    part["alternatives"] = list(others.values())
    _store(project_dir, validate(plan), True, None)
    return plan


# ---- the plan in the system prompt ---------------------------------------- #

SUMMARY_CAP = 1800          # characters of plan text in a system prompt
RULES = ("Use the chosen part of a role instead of searching for one again "
         "and never re-propose a ruled-out part.")
RECORD = (" Record every new choice, rejection and decision with plan.update.")
STEPS = (" The user follows your work in the plan's steps and cannot edit the "
         "plan: for a request that takes more than one action, first write its "
         "steps with plan.update (steps: a list of {text, status}, status "
         "waiting, doing or done, short plain texts in the user's language), "
         "set one step to doing as you start it and to done as you finish it, "
         "and replace the list when a new request starts.")


CUT = "…"       # ends a text the summary shortened
_CUT_HERE = "\ue000"   # private mark of a cut inside summary(); a "…" the user wrote is not one


def _text(value, limit=160):
    if isinstance(value, dict):
        value = value.get("name") or value.get("title") or value.get("text") \
            or json.dumps(value, ensure_ascii=False)
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[:limit - 1] + _CUT_HERE


def _mpn(value):
    """a chosen / candidate entry as one name: a string, or its mpn / lcsc."""
    if isinstance(value, dict):
        return _text(value.get("mpn") or value.get("lcsc") or value.get("name") or value, 60)
    return _text(value, 60)


def summary(plan, cap=SUMMARY_CAP):
    """compact text of a plan, most important first: chosen parts and next
    steps always, then ruled-out parts, decisions and blocks while they fit.
    A shortened summary says so and names plan.read."""
    must, more = [], []
    for part in plan.get("parts") or []:
        if part.get("chosen"):
            must.append("- %s: %s (chosen)" % (_text(part["role"], 60), _mpn(part["chosen"])))
    for step in plan.get("steps") or []:
        must.append("- step (%s): %s" % (step.get("status"), _text(step.get("text"))))
    for step in plan.get("next") or []:
        must.append("- next: %s" % _text(step))
    for part in plan.get("parts") or []:
        for out in part.get("ruled_out") or []:
            more.append("- %s: not %s (%s)" % (_text(part["role"], 60), _mpn(out["mpn"]),
                                               _text(out["why"], 100)))
        if not part.get("chosen"):
            names = ", ".join(_mpn(c) for c in part.get("candidates") or [])
            more.append("- %s: open%s" % (_text(part["role"], 60),
                                          (", candidates " + names) if names else ""))
    for item in plan.get("decisions") or []:
        more.append("- decided: %s" % _text(item))
    for item in plan.get("blocks") or []:
        more.append("- block: %s" % _text(item))
    note = "- (shortened: call plan.read for the full plan)"
    cut_note = ("- (a text ending in %s is shortened here: plan.read has it in full; "
                "never write a shortened text back into the plan)" % CUT)
    lines, used, cut = [], 0, False
    for i, line in enumerate(must + more):
        if used + len(line) + 1 > cap - len(note) - 1:
            # chosen parts and next steps are kept as far as the cap allows at all
            cut = True
            if i >= len(must):
                break
            continue
        lines.append(line)
        used += len(line) + 1
    def marked():
        return any(_CUT_HERE in line for line in lines)
    # room for the second note only when a text really was cut: drop from the end
    while lines and marked() and (sum(len(l) + 1 for l in lines) + len(cut_note) + 1
                                  + (len(note) + 1 if cut else 0)) > cap:
        lines.pop()
        cut = True
    if cut:
        lines.append(note)
    if marked():
        lines.append(cut_note)
    return "\n".join(lines).replace(_CUT_HERE, CUT)


def prompt_block(project_dir, read_only=False):
    """the plan paragraph of a system prompt; never raises. A read-only (ask)
    turn is not told to write the plan."""
    try:
        plan = load_plan(project_dir)
    except (ValueError, OSError) as exc:
        return ("Design plan: the stored plan cannot be read (%s). Tell the user; "
                "do not overwrite it." % str(exc)[:160])
    text = summary(plan)
    if not text:
        return "Design plan: none yet." + ("" if read_only else (
            " Record blocks, part choices (with the parts you ruled out and "
            "why) and decisions with plan.update as you make them." + STEPS))
    return "Design plan (.netloom/plan.json):\n%s\n%s%s" % (
        text, RULES, "" if read_only else RECORD + STEPS)
