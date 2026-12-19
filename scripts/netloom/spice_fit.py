#!/usr/bin/env python3
"""spice_fit - fit a one-diode SPICE model (Is, N, Rs) to datasheet Vf points.

Usage:
  spice_fit.py POINTS.json [--name D1N4007]

POINTS.json: {"points": [{"current_a": 1.0, "vf_v": 0.9}, ...]}  (3 to 8 points)

Model: Vf = N*Vt*ln(I/Is + 1) + I*Rs, Vt = kT/q at 27 C (ngspice default TEMP).
The fit is refused when the largest |model Vf - datasheet Vf| exceeds
MAX_ERROR_V. When ngspice is installed the emitted .model is also run through
a one-diode DC deck; without ngspice that check is skipped (with a hint).

Output: one JSON object on stdout. Exit codes: 0 fit ok | 1 model refused or
ngspice check failed | 2 bad input (error JSON on stderr).
Python use: spice_fit.fit(points, name="DFIT") returns the same dict."""
import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

MAX_ERROR_V = 0.030          # largest allowed |model Vf - datasheet Vf|
MIN_POINTS = 3
MAX_POINTS = 8
VT = 1.380649e-23 * 300.15 / 1.602176634e-19   # thermal voltage at 27 C
N_RANGE = (1.0, 2.5)
RS_MAX = 5.0
INSTALL_HINT = "ngspice not found: install ngspice (brew install ngspice) to enable the check"


class InputError(Exception):
    pass


def validate_points(points):
    if not isinstance(points, list):
        raise InputError("'points' must be a list of {current_a, vf_v} objects")
    if len(points) < MIN_POINTS:
        raise InputError("need at least %d points, got %d" % (MIN_POINTS, len(points)))
    if len(points) > MAX_POINTS:
        raise InputError("at most %d points allowed, got %d" % (MAX_POINTS, len(points)))
    out = []
    for i, p in enumerate(points, 1):
        if not isinstance(p, dict):
            raise InputError("point %d must be an object with current_a and vf_v" % i)
        vals = {}
        for key in ("current_a", "vf_v"):
            if key not in p:
                raise InputError("point %d: missing field '%s'" % (i, key))
            v = p[key]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise InputError("point %d: '%s' must be a number, got %r" % (i, key, v))
            vals[key] = float(v)
        if vals["current_a"] <= 0:
            raise InputError("point %d: current_a must be positive, got %r"
                             % (i, vals["current_a"]))
        out.append(vals)
    return out


def model_vf(current, log_is, n, rs):
    """Forward voltage at `current` for the one-diode model."""
    return n * VT * math.log1p(current * math.exp(-log_is)) + current * rs


def _cost(x, pts):
    log_is, n, rs = x
    if not (N_RANGE[0] <= n <= N_RANGE[1] and 0.0 <= rs <= RS_MAX
            and -60.0 <= log_is <= 0.0):
        return 1e9
    return sum((model_vf(p["current_a"], log_is, n, rs) - p["vf_v"]) ** 2 for p in pts)


def _log_is_for(pts, n, rs):
    """Closed-form ln(Is) (mean of per-point values) for given N and Rs."""
    vals = []
    for p in pts:
        e = (p["vf_v"] - p["current_a"] * rs) / (n * VT)
        e = min(e, 600.0)
        vals.append(math.log(p["current_a"]) - math.log(math.expm1(e)) if e > 1e-9 else -30.0)
    return sum(vals) / len(vals)


def _nelder_mead(f, x0, step, iters=1500):
    n = len(x0)
    simplex = [list(x0)]
    for i in range(n):
        x = list(x0)
        x[i] += step[i]
        simplex.append(x)
    vals = [f(x) for x in simplex]
    for _ in range(iters):
        order = sorted(range(n + 1), key=lambda k: vals[k])
        simplex = [simplex[k] for k in order]
        vals = [vals[k] for k in order]
        if abs(vals[-1] - vals[0]) < 1e-18:
            break
        cen = [sum(s[j] for s in simplex[:-1]) / n for j in range(n)]

        def pt(t):
            return [cen[j] + t * (simplex[-1][j] - cen[j]) for j in range(n)]
        xr = pt(-1.0)
        fr = f(xr)
        if fr < vals[0]:
            xe = pt(-2.0)
            fe = f(xe)
            simplex[-1], vals[-1] = (xe, fe) if fe < fr else (xr, fr)
        elif fr < vals[-2]:
            simplex[-1], vals[-1] = xr, fr
        else:
            xc = pt(-0.5) if fr < vals[-1] else pt(0.5)
            fc = f(xc)
            if fc < min(fr, vals[-1]):
                simplex[-1], vals[-1] = xc, fc
            else:
                for k in range(1, n + 1):
                    simplex[k] = [simplex[0][j] + 0.5 * (simplex[k][j] - simplex[0][j])
                                  for j in range(n)]
                    vals[k] = f(simplex[k])
    best = min(range(n + 1), key=lambda k: vals[k])
    return simplex[best], vals[best]


def _estimate_rs(pts):
    """Rs from the highest-current points: slope dV/dI of the top two points
    minus the diode's own dynamic resistance N*Vt/I (N=1 here), clamped."""
    top = sorted(pts, key=lambda p: p["current_a"])[-3:]
    slopes = []
    for a, b in zip(top, top[1:]):
        di = b["current_a"] - a["current_a"]
        if di > 0:
            imid = 0.5 * (a["current_a"] + b["current_a"])
            slopes.append((b["vf_v"] - a["vf_v"]) / di - VT / imid)
    if not slopes:
        return 0.0
    # the highest-current pair is the one least dominated by the diode term
    return min(max(slopes[-1], 0.0), RS_MAX)


def _grid_seed(pts):
    """Rs estimate from the top points, then N swept over N_RANGE with the
    closed-form Is for each N; returns the best (cost, [log_is, n, rs])."""
    rs0 = _estimate_rs(pts)
    steps = 30
    best = None
    for k in range(steps + 1):
        n0 = N_RANGE[0] + (N_RANGE[1] - N_RANGE[0]) * k / steps
        x0 = [min(max(_log_is_for(pts, n0, rs0), -60.0), 0.0), n0, rs0]
        c = _cost(x0, pts)
        if best is None or c < best[0]:
            best = (c, x0)
    return best


def _fit_params(pts):
    cost = lambda v: _cost(v, pts)  # noqa: E731
    seeds = [_grid_seed(pts)[1]]
    # extra multi-start safety net
    for n0 in (1.0, 2.0):
        for rs0 in (0.1, 0.5):
            seeds.append([_log_is_for(pts, n0, rs0), n0, rs0])
    best = None
    for x0 in seeds:
        x, c = _nelder_mead(cost, x0, [1.0, 0.1, 0.05])
        if best is None or c < best[1]:
            best = (x, c)
    return best[0]


def find_ngspice():
    """Path of ngspice, or None when it is not installed (never exits)."""
    cand = os.environ.get("NETLOOM_NGSPICE") or shutil.which("ngspice")
    return cand or None


def model_line(name, is_a, n, rs):
    return ".model %s D(Is=%.6g N=%.6g Rs=%.6g)" % (name, is_a, n, rs)


def check_with_ngspice(path, line, pts, name):
    """Run each datasheet current through a one-diode deck; compare Vf."""
    deck = ["* spice_fit one-diode DC check"]
    for i, p in enumerate(pts, 1):
        deck.append("I%d 0 n%d DC %.9g" % (i, i, p["current_a"]))
        deck.append("D%d n%d 0 %s" % (i, i, name))
        deck.append("Rleak%d n%d 0 1e12" % (i, i))
    deck += [line, ".dc I1 %.9g %.9g 1" % (pts[0]["current_a"], pts[0]["current_a"]),
             ".print dc " + " ".join("v(n%d)" % i for i in range(1, len(pts) + 1)),
             ".end"]
    with tempfile.TemporaryDirectory(prefix="netloom-spicefit-") as d:
        cir, log = os.path.join(d, "fit.cir"), os.path.join(d, "fit.log")
        with open(cir, "w") as f:
            f.write("\n".join(deck) + "\n")
        try:
            proc = subprocess.run([path, "-b", "-o", log, cir], capture_output=True,
                                  text=True, timeout=60)
            text = open(log).read() if os.path.exists(log) else ""
        except (OSError, subprocess.TimeoutExpired) as e:
            return {"status": "failed", "message": "ngspice did not run: %s" % e}
    rows = [l.split() for l in text.splitlines() if re.match(r"^\d+\s", l)]
    # ngspice wraps wide .print tables into several blocks; join their columns
    try:
        volts = [float(v) for row in rows for v in row[2:]]
    except ValueError:
        volts = []
    if proc.returncode != 0 or len(volts) != len(pts):
        return {"status": "failed", "message": "could not read ngspice output"}
    errs = [abs(v - p["vf_v"]) for v, p in zip(volts, pts)]
    status = "passed" if max(errs) <= MAX_ERROR_V else "failed"
    return {"status": status, "max_error_v": max(errs), "ngspice_vf_v": volts}


def fit(points, name="DFIT", check_ngspice=True):
    """Fit Is/N/Rs to datasheet points; returns the result dict (see module doc).

    Raises InputError on bad points."""
    pts = validate_points(points)
    log_is, n, rs = _fit_params(pts)
    is_a = math.exp(log_is)
    rows = []
    for p in sorted(pts, key=lambda q: q["current_a"]):
        vm = model_vf(p["current_a"], log_is, n, rs)
        rows.append({"current_a": p["current_a"], "vf_datasheet_v": p["vf_v"],
                     "vf_model_v": vm, "error_v": vm - p["vf_v"]})
    worst = max(rows, key=lambda r: abs(r["error_v"]))
    max_err = abs(worst["error_v"])
    refused = max_err > MAX_ERROR_V
    line = model_line(name, is_a, n, rs)
    res = {"name": name, "Is": is_a, "N": n, "Rs": rs, "model": line,
           "points": rows, "max_error_v": max_err, "max_error_limit_v": MAX_ERROR_V,
           "worst_point": worst, "refused": refused}
    if refused:
        res["message"] = ("model refused: max error %.1f mV at %g A exceeds %.0f mV; "
                          "check the datasheet points" % (max_err * 1e3, worst["current_a"],
                                                           MAX_ERROR_V * 1e3))
        res["ngspice_check"] = {"status": "skipped", "message": "model refused"}
    elif not check_ngspice:
        res["ngspice_check"] = {"status": "skipped", "message": "check not requested"}
    else:
        path = find_ngspice()
        if path is None:
            res["ngspice_check"] = {"status": "skipped", "message": INSTALL_HINT}
        else:
            res["ngspice_check"] = check_with_ngspice(path, line, pts, name)
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description="Fit a one-diode SPICE model to datasheet Vf points")
    ap.add_argument("points", help="JSON file with a 'points' list")
    ap.add_argument("--name", default="DFIT", help="model name (default DFIT)")
    a = ap.parse_args(argv)
    common.set_json(True)
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", a.name):
        common.error("usage", "--name must be a SPICE identifier, got %r" % a.name)
    try:
        with open(a.points) as f:
            data = json.load(f)
    except OSError as e:
        common.error("file_not_found", "cannot read %s: %s" % (a.points, e.strerror or e))
    except ValueError as e:
        common.error("parse_error", "invalid JSON in %s: %s" % (a.points, e))
    if not isinstance(data, dict) or "points" not in data:
        common.error("usage", "input JSON must be an object with a 'points' list")
    try:
        res = fit(data["points"], a.name)
    except InputError as e:
        common.error("usage", str(e))
    print(json.dumps(res, indent=2))
    failed = res["refused"] or res["ngspice_check"]["status"] == "failed"
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
