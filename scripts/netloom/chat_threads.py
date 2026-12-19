#!/usr/bin/env python3
"""Per-thread model/effort/name/archived of a chat thread, in a small JSON sidecar.

Storage only: a thread's OWN values ("" = none, the caller applies defaults).
The sidecar lies beside the transcript but is never named *.jsonl, so
list_channels and the transcript readers never see it:
  main   -> <project>/.netloom/chat-thread.json
  thread -> <project>/.netloom/chats/<id>.thread.json
"""
import json
import os
import re
import tempfile

import common
import netloom
import settings_store

FIELDS = ("model", "effort")
NAME_MAX = 80
EXTRA_EFFORT_RE = re.compile(r"[a-z]{0,16}")


def _check_channel(channel):
    if not isinstance(channel, str) or not netloom.valid_channel_id(channel) \
            or channel != channel.strip():
        raise ValueError("invalid channel id")
    return channel


def sidecar_path(project_dir, channel):
    _check_channel(channel)
    if channel == netloom.CHAT_MAIN:
        return common.netloom_paths(project_dir)["chat_thread"]
    return os.path.join(common.netloom_paths(project_dir)["chats"], channel + ".thread.json")


def _valid(field, value):
    if not isinstance(value, str):
        return False
    if field == "model":
        return bool(settings_store.MODEL_RE.fullmatch(value))
    if settings_store.agent().get("harness") == "codex":   # Codex offers more (minimal, xhigh ...)
        return bool(EXTRA_EFFORT_RE.fullmatch(value))
    return value in ("",) + settings_store.EFFORTS


def _load(project_dir, channel):
    """the raw sidecar dict ({} when missing/unreadable); never writes."""
    path = sidecar_path(project_dir, channel)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = None
    return data if isinstance(data, dict) else {}


def read(project_dir, channel):
    """own {model, effort} of a channel; unreadable/invalid fields read as ''."""
    data = _load(project_dir, channel)
    return {f: data[f] if _valid(f, data.get(f)) else "" for f in FIELDS}


def read_meta(project_dir, channel):
    """own {name, archived}: '' / False when absent or invalid; never writes."""
    data = _load(project_dir, channel)
    name = data.get("name")
    return {"name": name.strip()[:NAME_MAX] if isinstance(name, str) else "",
            "archived": data.get("archived") is True}


def write(project_dir, channel, model=None, effort=None, name=None, archived=None):
    """set own model/effort/name/archived (None = keep, '' = clear model/effort/name);
    returns {model, effort}. A name is trimmed and cut to 80 characters.
    Raises ValueError on a bad channel id or value, writing nothing."""
    path = sidecar_path(project_dir, channel)
    patch = {"model": model, "effort": effort}
    for f, v in patch.items():
        if v is not None and not _valid(f, v):
            raise ValueError("invalid %s" % f)
    if name is not None and not isinstance(name, str):
        raise ValueError("invalid name")
    if archived is not None and not isinstance(archived, bool):
        raise ValueError("invalid archived")
    cur = read(project_dir, channel)
    cur.update({f: v for f, v in patch.items() if v is not None})
    out = dict(cur, **read_meta(project_dir, channel))
    if name is not None:
        out["name"] = name.strip()[:NAME_MAX]
    if archived is not None:
        out["archived"] = archived
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".thread-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(out, fh)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return cur
