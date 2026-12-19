#!/usr/bin/env python3
"""Stored simulation results: <project>/.netloom/sim-results/<id>.json.

A record is {"id", "state": running|done|failed, "created", "error"?,
"result"?}; `result` is the SimResult view_sim.run / run_schematic return.
Besides the store this module holds the numeric summary of a result, its
downsampled form and its CSV export, which the HTTP routes under
/api/v1/sim/results/ serve."""

import csv
import io
import json
import math
import os
import re
import secrets
import statistics
import time

import view_sim

ID_PATTERN = r"sr-[0-9a-f]{12}"
_ID_RE = re.compile(ID_PATTERN)
_ROUTE_RE = re.compile(r"(%s)(/downsampled|/csv|\.csv)?" % ID_PATTERN)
ROUTE_PREFIX = "/api/v1/sim/results/"
MAX_POINTS = 1000          # per trace in the downsampled form
STATES = ("running", "done", "failed")


class NotFound(Exception):
    pass


def valid_id(rid):
    return isinstance(rid, str) and _ID_RE.fullmatch(rid) is not None


def _dir(root):
    return os.path.join(root, ".netloom", "sim-results")


def _file(root, rid):
    if not valid_id(rid):
        raise NotFound(rid)
    return os.path.join(_dir(root), rid + ".json")


def _write(root, record):
    path = _file(root, record["id"])
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%s.tmp" % (path, secrets.token_hex(4))
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(record, fh)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def create(root):
    """Start a record in state running; returns its id."""
    rid = "sr-" + secrets.token_hex(6)
    _write(root, {"id": rid, "state": "running", "created": time.time()})
    return rid


def _update(root, rid, **fields):
    record = read(root, rid) or {"id": rid, "created": time.time()}
    record.pop("error", None)
    record.pop("result", None)
    record.update(fields)
    _write(root, record)


def mark_done(root, rid, result):
    _update(root, rid, state="done", result=result)


def mark_failed(root, rid, error):
    _update(root, rid, state="failed", error=str(error))


def read(root, rid):
    """The stored record, or None when there is none."""
    try:
        with open(_file(root, rid), encoding="utf-8") as fh:
            record = json.load(fh)
    except (NotFound, OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


# ---- summary ---------------------------------------------------------------- #

def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _period(xs, values):
    """Period of a repeating wave: the median gap between rising crossings of
    the mid level, when at least two gaps exist and they agree."""
    pts = [(x, v) for x, v in zip(xs, values) if _num(x) and _num(v)]
    if len(pts) < 4:
        return None
    lo, hi = min(v for _, v in pts), max(v for _, v in pts)
    if hi - lo <= 1e-12 * max(1.0, abs(hi), abs(lo)):
        return None
    mid = (lo + hi) / 2.0
    cross = []
    for (x0, v0), (x1, v1) in zip(pts, pts[1:]):
        if v0 < mid <= v1:
            cross.append(x0 + (mid - v0) / (v1 - v0) * (x1 - x0))
    gaps = [b - a for a, b in zip(cross, cross[1:])]
    if len(gaps) < 2:
        return None
    med = statistics.median(gaps)
    if med <= 0 or any(abs(g - med) > 0.1 * med for g in gaps):
        return None
    return med


def summarize(result):
    """One entry per trace (or per op value): name, unit, min, max, mean over
    the finite values and period (None unless a transient trace repeats)."""
    out = []
    xs = (result.get("x") or {}).get("values") or []
    tran = result.get("analysis") == "tran"
    for t in result.get("traces") or []:
        vals = [v for v in (t.get("values") or []) if _num(v)]
        out.append({"name": t.get("name", ""), "unit": t.get("unit") or "",
                    "min": min(vals) if vals else None,
                    "max": max(vals) if vals else None,
                    "mean": sum(vals) / len(vals) if vals else None,
                    "period": _period(xs, t.get("values") or []) if tran else None})
    for name, v in (result.get("op") or {}).items():
        v = v if _num(v) else None
        out.append({"name": name, "unit": view_sim._unit(name),
                    "min": v, "max": v, "mean": v, "period": None})
    return out


# ---- downsampling ----------------------------------------------------------- #

def _keep_indices(traces, n, cap):
    """Indices to keep: ends and global extremes first, then the most
    prominent local peaks, then evenly spaced fill-up."""
    keep = {0, n - 1}
    peaks = []
    for t in traces:
        v = t.get("values") or []
        if len(v) != n:
            continue
        idx = [i for i in range(n) if _num(v[i])]
        if not idx:
            continue
        keep.add(min(idx, key=lambda i: v[i]))
        keep.add(max(idx, key=lambda i: v[i]))
        span = (max(v[i] for i in idx) - min(v[i] for i in idx)) or 1.0
        for i in range(1, n - 1):
            a, b, c = v[i - 1], v[i], v[i + 1]
            if _num(a) and _num(b) and _num(c) and (b - a) * (c - b) <= 0 and (b != a or b != c):
                peaks.append((max(abs(b - a), abs(b - c)) / span, i))
    room = cap - len(keep)
    if room < 0:
        return sorted(keep)[:cap]
    for _, i in sorted(peaks, reverse=True):
        if room <= 0:
            break
        if i not in keep:
            keep.add(i)
            room -= 1
    if room > 0:
        step = (n - 1) / float(room + 1)
        for k in range(1, 2 * n):
            if room <= 0:
                break
            i = int(round(k * step)) % n
            if i not in keep:
                keep.add(i)
                room -= 1
    return sorted(keep)


def downsample(result, cap=MAX_POINTS):
    """The same SimResult with at most `cap` points per trace; x stays aligned."""
    x = result.get("x")
    traces = result.get("traces") or []
    if not x or len(x.get("values") or []) <= cap:
        return result
    n = len(x["values"])
    keep = _keep_indices(traces, n, cap)

    def pick(seq):
        return [seq[i] for i in keep] if isinstance(seq, list) and len(seq) == n else seq
    out = dict(result)
    out["x"] = dict(x, values=pick(x["values"]))
    out["traces"] = [{k: pick(v) for k, v in t.items()} for t in traces]
    return out


# ---- csv -------------------------------------------------------------------- #

def _head(name, unit):
    return "%s (%s)" % (name, unit) if unit else name


def _cell(v):
    return "" if v is None else repr(v) if isinstance(v, float) else v


def to_csv(result):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    x = result.get("x")
    traces = result.get("traces") or []
    if x and x.get("values") is not None:
        w.writerow([_head(x.get("name") or "x", x.get("unit"))] +
                   [_head(t.get("name", ""), t.get("unit")) for t in traces])
        for i, xv in enumerate(x["values"]):
            row = [_cell(xv)]
            for t in traces:
                vals = t.get("values") or []
                row.append(_cell(vals[i]) if i < len(vals) else "")
            w.writerow(row)
    else:
        op = result.get("op") or {}
        w.writerow([_head(k, view_sim._unit(k)) for k in op])
        w.writerow([_cell(v) for v in op.values()])
    return buf.getvalue()


# ---- http ------------------------------------------------------------------- #

def serve(root, path):
    """Route a GET under /api/v1/sim/results/. Returns ("json", dict) or
    ("csv", text); raises NotFound for anything that is not a stored result."""
    m = _ROUTE_RE.fullmatch(path[len(ROUTE_PREFIX):]) if path.startswith(ROUTE_PREFIX) else None
    record = read(root, m.group(1)) if m else None
    if record is None:
        raise NotFound(path)
    kind = m.group(2)
    result = record.get("result")
    if kind in (".csv", "/csv"):
        if not isinstance(result, dict):
            raise NotFound(path)
        return "csv", to_csv(result)
    if kind == "/downsampled" and isinstance(result, dict):
        record = dict(record, result=downsample(result))
    return "json", dict(record, ok=True)
