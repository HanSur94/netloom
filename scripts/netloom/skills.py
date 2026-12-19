"""Agent skills: Markdown files with a small frontmatter block.

    ---
    name: erc
    description: Run the electrical rules check and report
    arguments: sheet, strict
    tools: run.kicad_erc, design.comments
    ---
    The procedure, in Markdown.

A skill is <dir>/<name>.md or <dir>/<name>/SKILL.md. Sources, later ones
replacing earlier ones of the same name: the built-in folder, every folder of
the per-user setting extra_skill_folders, <project>/.netloom/skills/.
The frontmatter is read by a minimal `key: value` reader (no YAML); list
values are comma-separated on one line.
"""

import os
import re

import settings_store

BUILTIN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skills")
PROJECT_SUBDIR = os.path.join(".netloom", "skills")
MODES = ("ask", "agent", "hermes")
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
LIST_KEYS = ("arguments", "tools")


def parse(text):
    """(meta dict, body). meta is {} without a frontmatter block."""
    lines = text.lstrip("﻿").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    meta = {}
    for i, line in enumerate(lines[1:], 1):
        if line.strip() == "---":
            return meta, "\n".join(lines[i + 1:]).lstrip("\n")
        key, sep, value = line.partition(":")
        if sep and key.strip():
            key, value = key.strip().lower(), value.strip()
            meta[key] = ([v.strip() for v in value.split(",") if v.strip()]
                         if key in LIST_KEYS else value)
    return {}, text                          # never closed: not a frontmatter


def offered_tools(mode=None, harness=None):
    """The tool names a mode / harness offers, from agent_core's definitions.

    Ask mode is ASK_TOOLS; agent mode and the claude / codex / native /
    deepagents harnesses serve the full schema list; hermes runs no
    in-process tools and an unknown harness serves none."""
    import agent_core
    full = {t["function"]["name"] for t in agent_core.tool_schemas()}
    offered = full
    if mode == "ask":
        offered = full & set(agent_core.ASK_TOOLS)
    elif mode == "hermes":
        offered = set()
    if harness is not None and harness not in settings_store.HARNESSES:
        offered = set()
    return offered


def _candidates(folder):
    """(name, file) for <dir>/<name>.md and <dir>/<name>/SKILL.md."""
    try:
        entries = sorted(os.listdir(folder))
    except OSError:
        return
    for entry in entries:
        full = os.path.join(folder, entry)
        if os.path.isdir(full):
            full = os.path.join(full, "SKILL.md")
            if os.path.isfile(full):
                yield entry, full
        elif entry.lower().endswith(".md") and os.path.isfile(full):
            yield entry[:-3], full


def _load(name, path, source):
    row = {"name": name, "description": "", "source": source, "arguments": [],
           "tools": [], "path": path, "problem": ""}
    try:
        with open(path, encoding="utf-8") as fh:
            meta, _body = parse(fh.read())
    except (OSError, UnicodeDecodeError) as exc:
        row["problem"] = "the skill file cannot be read (%s)" % exc.__class__.__name__
        return row
    if not meta:
        row["problem"] = "the skill file has no frontmatter block"
        return row
    row.update(arguments=meta.get("arguments", []), tools=meta.get("tools", []),
               description=meta.get("description", ""))
    given = meta.get("name", "")
    if not given:
        row["problem"] = "the frontmatter has no name"
    elif not NAME_RE.fullmatch(given):
        row["problem"] = "the name %r is not lowercase letters, digits and hyphens" % given
    else:
        row["name"] = given
    if not row["problem"] and not row["description"]:
        row["problem"] = "the frontmatter has no description"
    return row


def _source_folders(root):
    folders = [("builtin", BUILTIN_DIR)]
    folders += [("extra", f) for f in settings_store.public()["extra_skill_folders"]]
    if root:
        folders.append(("project", os.path.join(root, PROJECT_SUBDIR)))
    return folders


def _availability(row, mode, harness):
    if row["problem"]:
        return row["problem"]
    if not row["tools"]:
        return ""
    if harness is not None and harness not in settings_store.HARNESSES:
        return "unknown harness %s offers no tools" % harness
    # without a mode the widest set (agent mode) decides: if any mode offers
    # all the tools, agent mode does
    offered = offered_tools(mode or "agent", harness)
    missing = [t for t in row["tools"] if t not in offered]
    if not missing:
        return ""
    where = "%s mode" % mode if mode else "harness %s" % harness
    return "needs %s, which %s does not offer" % (", ".join(missing), where)


def _found(root, mode):
    """name -> loaded row, later sources replacing earlier ones."""
    if mode is not None and mode not in MODES:
        raise ValueError("mode must be one of: %s" % ", ".join(MODES))
    found = {}
    for source, folder in _source_folders(root):
        for name, path in _candidates(folder):
            if not NAME_RE.fullmatch(name):
                continue
            row = _load(name, path, source)
            found[row["name"]] = row
    return found


def list_skills(root, mode=None, harness=None):
    """Every skill as {name, description, source, available, reason, arguments, tools}."""
    found = _found(root, mode)
    out = []
    for name in sorted(found):
        row = found[name]
        reason = _availability(row, mode, harness)
        out.append({"name": name, "description": row["description"],
                    "source": row["source"], "available": not reason,
                    "reason": reason, "arguments": row["arguments"],
                    "tools": row["tools"]})
    return out


def resolve(root, name, text, mode=None, harness=None):
    """(instructions, reason) for using one skill in a turn.

    The instructions are the skill's body with `text` as its argument:
    $ARGUMENTS is replaced, or an "Arguments:" line is appended when the body
    has no placeholder. reason is "" on success; otherwise instructions are ""
    and reason says why the skill cannot be used."""
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        return "", "invalid skill name %r" % (name,)
    try:
        row = _found(root, mode).get(name)
    except ValueError as exc:
        return "", str(exc)
    if row is None:
        return "", "unknown skill %s" % name
    reason = _availability(row, mode, harness)
    if reason:
        return "", "skill %s is not available: %s" % (name, reason)
    try:
        with open(row["path"], encoding="utf-8") as fh:
            body = parse(fh.read())[1].strip()
    except (OSError, UnicodeDecodeError) as exc:
        return "", "skill %s cannot be read (%s)" % (name, exc.__class__.__name__)
    if "$ARGUMENTS" in body:
        return body.replace("$ARGUMENTS", text), ""
    return "%s\n\nArguments: %s" % (body, text), ""
