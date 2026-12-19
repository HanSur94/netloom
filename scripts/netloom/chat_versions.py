"""Rewind, resend and versions of a chat thread's messages.

The transcript stays append-only: no row is removed or changed. What is not
part of the active conversation any more is recorded beside it, per thread, in
.netloom/chat-versions/<channel>.json:

  superseded  ids of user messages whose turn was rewound
  groups      version group id -> the message ids of its versions, in order
  of          message id -> its version group
  tail        message id -> the turns that followed it when it was rewound
              (its branch: switching back to that version re-applies them too)

A turn is a user message and every row up to the next user message. The design
follows through edit_session.rewind / reapply (turn-tagged ledger entries).
"""

import json
import os
import tempfile

import edit_session

STATE_DIR = os.path.join(".netloom", "chat-versions")
CHOICES = ("keep", "include")


class VersionError(ValueError):
    pass


class Conflict(Exception):
    """other edits were made after the turns to rewind: the user decides."""

    def __init__(self, edits):
        super().__init__("other edits were made after this message")
        self.edits = edits


def _path(root, channel):
    return os.path.join(root, STATE_DIR, channel + ".json")


def load(root, channel):
    try:
        with open(_path(root, channel), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {"superseded": list(data.get("superseded") or []),
            "groups": dict(data.get("groups") or {}), "of": dict(data.get("of") or {}),
            "tail": dict(data.get("tail") or {})}


def _save(root, channel, state):
    folder = os.path.join(root, STATE_DIR)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False)
        os.replace(tmp, _path(root, channel))
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def turn_of_rows(rows):
    """for every row the id of the user message whose turn it belongs to (or None)."""
    out, current = [], None
    for row in rows:
        if row.get("role") == "user":
            current = row.get("id")
        out.append(current)
    return out


def annotate(rows, state):
    """rows with status / version fields added (copies; plain rows stay as they are).

    A row of a rewound turn gets status "superseded". A user message of a
    version group gets version, versions, group and active."""
    gone = set(state["superseded"])
    out = []
    for row, turn in zip(rows, turn_of_rows(rows)):
        row = dict(row)
        if turn in gone:
            row["status"] = "superseded"
        if row.get("role") == "user":
            group = state["of"].get(row.get("id"))
            versions = state["groups"].get(group) or []
            if len(versions) > 1 or row.get("id") in gone:
                row.update(group=group or row.get("id"),
                           version=(versions.index(row["id"]) + 1) if row.get("id") in versions else 1,
                           versions=max(len(versions), 1), active=row.get("id") not in gone)
        out.append(row)
    return out


def active_rows(rows, state):
    """the rows of the active conversation (what the agent gets as history)."""
    gone = set(state["superseded"])
    return [row for row, turn in zip(rows, turn_of_rows(rows)) if turn not in gone]


def _user_ids(rows, state, start=None):
    """ids of the active user messages, from `start` on (in transcript order)."""
    gone = set(state["superseded"])
    ids = [r.get("id") for r in rows if r.get("role") == "user" and r.get("id") not in gone]
    if start is None:
        return ids
    return ids[ids.index(start):] if start in ids else []


def _rewind_design(root, channel, turns, interleaved):
    if interleaved is not None and interleaved not in CHOICES:
        raise VersionError("interleaved must be keep or include")
    try:
        return edit_session.rewind(root, channel, turns, interleaved=interleaved)
    except edit_session.InterleavedError as exc:
        raise Conflict(exc.entries)
    except (edit_session.BarrierError, edit_session.RewindError) as exc:
        raise VersionError(str(exc))


def _drop_ghosts(root, channel, turns, ev):
    """pending edits of turns that left the conversation can no longer be applied."""
    for ghost in ev.read_ghosts(root):
        if ghost.get("channel") == channel and ghost.get("msg") in turns:
            ev.ghost_resolve(root, ghost["id"], "dismiss")


def rewind(root, channel, rows, message, interleaved, ev):
    """take the design back to before `message` and supersede it and what followed.
    Returns {"id", "text", "rewound", "turns"}; Conflict / VersionError change nothing."""
    with edit_session.project_lock(root):
        state = load(root, channel)
        row = next((r for r in rows if r.get("id") == message and r.get("role") == "user"), None)
        if row is None:
            raise VersionError("not a message of yours in this thread")
        turns = _user_ids(rows, state, message)
        if not turns:
            raise VersionError("this message was already rewound")
        done = _rewind_design(root, channel, turns, interleaved)
        state["superseded"] += turns
        state["tail"][message] = turns[1:]
        group = state["of"].setdefault(message, message)
        state["groups"].setdefault(group, [message])
        _save(root, channel, state)
        _drop_ghosts(root, channel, set(turns), ev)
        return {"id": message, "text": row.get("text") or "", "rewound": done["rewound"],
                "turns": turns}


def resend_fields(root, channel, resend_of, new_id):
    """register `new_id` as the next version of the rewound `resend_of`;
    returns the fields of the new user row ({group, version})."""
    with edit_session.project_lock(root):
        state = load(root, channel)
        group = state["of"].get(resend_of)
        versions = state["groups"].get(group)
        if not versions or resend_of not in state["superseded"]:
            raise VersionError("resend_of must be a rewound message of this thread")
        if any(v not in state["superseded"] for v in versions):
            raise VersionError("this message already has an active version")
        versions.append(new_id)
        state["of"][new_id] = group
        _save(root, channel, state)
        return {"group": group, "version": len(versions)}


def switch(root, channel, rows, message, version, interleaved, ev):
    """make version `version` (1-based) of `message`'s group the active one:
    rewind the active branch, re-apply the recorded edits of the chosen one."""
    with edit_session.project_lock(root):
        state = load(root, channel)
        versions = state["groups"].get(state["of"].get(message)) or []
        if isinstance(version, bool) or not isinstance(version, int) \
                or not 1 <= version <= len(versions):
            raise VersionError("no such version of this message")
        target = versions[version - 1]
        active = next((v for v in versions if v not in state["superseded"]), None)
        if target == active:
            return {"id": target, "version": version, "switched": False}
        leaving = _user_ids(rows, state, active) if active else []
        if leaving:
            _rewind_design(root, channel, leaving, interleaved)
        branch = [target] + [t for t in state["tail"].get(target) or []]
        try:
            edit_session.reapply(root, channel, branch)
        except Exception as exc:
            if leaving:                           # all or nothing: back to the branch we left
                edit_session.reapply(root, channel, leaving)
            raise VersionError(str(exc))
        if leaving:
            state["superseded"] += leaving
            state["tail"][active] = leaving[1:]
        state["superseded"] = [t for t in state["superseded"] if t not in branch]
        _save(root, channel, state)
        _drop_ghosts(root, channel, set(leaving), ev)
        return {"id": target, "version": version, "switched": True}
