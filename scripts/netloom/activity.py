"""Live agent activity feed: what the in-app agent is doing right now.

Producers: `netloom._agent_worker` (via `agent_core.run_agent(on_activity=)`).
Consumer: the SSE loop in `view_api_v1.stream_events` (`event: activity`).

This module imports nothing from netloom, so both sides can share it without
a cycle. It keeps the newest row plus a signature the SSE loop compares.
"""

import itertools
import threading
import time

_LOCK = threading.Lock()
_ROW = None
_SEQ = itertools.count(1)
_VER = 0


def publish(row):
    """Record one activity row {tool, label, at?, ids?} and bump the version."""
    global _ROW, _VER
    if not isinstance(row, dict):
        return
    entry = dict(row)
    entry.setdefault("ts", time.time())
    entry["seq"] = next(_SEQ)
    with _LOCK:
        _ROW = entry
        _VER += 1


_TURN = {"active": False, "ts": 0.0, "n": 0}   # viewer-chat turns that apply edits themselves
_TURN_LOCAL = threading.local()               # whether this thread's turn counted


def begin_turn(mode):
    """A chat turn in `mode` has started; only `all` writes without a click."""
    if mode == "all":
        with _LOCK:
            _TURN["n"] += 1
            _TURN.update(active=True, ts=time.time())
        _TURN_LOCAL.counted = True


def end_turn():
    if getattr(_TURN_LOCAL, "counted", False):
        _TURN_LOCAL.counted = False
        with _LOCK:
            _TURN["n"] = max(_TURN["n"] - 1, 0)
            _TURN.update(active=_TURN["n"] > 0, ts=time.time())


def latest():
    with _LOCK:
        return dict(_ROW) if _ROW else None


def signature():
    with _LOCK:
        return (_VER, (_ROW or {}).get("seq"))


def clear_row(tool=None, channel=None):
    """Idle marker: keeps the row's fields but flags it (the strip hides).
    With `channel`, only a row of that chat thread is cleared: the live row of
    a turn in another thread stays."""
    global _ROW, _VER
    with _LOCK:
        if _ROW is None:
            return
        if tool is not None and _ROW.get("tool") not in (None, tool):
            return
        if channel is not None and _ROW.get("channel") not in (None, channel):
            return
        _ROW = dict(_ROW, idle=True, seq=next(_SEQ), ts=time.time())
        _VER += 1
