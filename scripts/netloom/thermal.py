"""Thermal screening estimate: Tj = Ta + P x thetaJA for every part of a board.

Pure calculation (no ngspice, no kicad-cli). The package thetaJA defaults and
the screening approach follow kicad-happy's analyze_thermal.py, used under its
MIT licence:

    MIT License

    Copyright (c) kicad-happy contributors

    Permission is hereby granted, free of charge, to any person obtaining a
    copy of this software and associated documentation files (the
    "Software"), to deal in the Software without restriction, including
    without limitation the rights to use, copy, modify, merge, publish,
    distribute, sublicense, and/or sell copies of the Software, and to
    permit persons to whom the Software is furnished to do so, subject to
    the following conditions:

    The above copyright notice and this permission notice shall be included
    in all copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS
    OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
    MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
    IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY
    CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT,
    TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE
    SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

Input parts: dicts with ``ref``, ``footprint`` and optional ``power_w`` and
``theta_ja`` (entered values). ``parts_from_board`` reads them from a
.kicad_pcb.

Operating point (recorded, e.g. tests/fixtures/thermal/ldo_op.json)::

    {"op": {"v(vin)": 5.0, ...},               # vector name -> value, informational
     "parts": {
       "U1": {"regulator": {"vin": 5.0, "vout": 3.3, "iout": 0.3, "iq": 0.001}},
       "R1": {"pins": {"1": {"v": 3.3, "i": 0.3}, "2": {"v": 0.0, "i": -0.3}}}}}

Power of a regulator is (Vin - Vout) x Iout + Vin x Iq; of any other part the
sum of V x I over its pins (I positive into the part). Power source order:
operating point, then entered ``power_w``, then none.

Each result row is a plain dict: ref, footprint, ta_c, ta_source, power_w,
power_source, theta_ja, theta_ja_source, package, tj_c, tj_max_c,
tj_max_label, severity, note, reason.
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import kicad_sexpr as ks  # noqa: E402

DEFAULT_AMBIENT_C = 25.0
TJ_MAX_C = 125.0
TJ_MAX_LABEL = "typical limit, check the datasheet"
WARN_ABOVE_C = 85.0
NOTE = "screening estimate: θJA is measured on a JEDEC test board"

# (footprint-name substring, package name, thetaJA in °C/W). First match wins,
# so longer / more specific names come before their prefixes. Typical
# datasheet values on a JEDEC test board.
PACKAGE_THETA_JA = [
    ("SOT-223", "SOT-223", 60.0),
    ("SOT-89", "SOT-89", 100.0),
    ("SOT-23-5", "SOT-23-5", 200.0),
    ("SOT-23-6", "SOT-23-6", 200.0),
    ("SOT-23", "SOT-23", 250.0),
    ("SOT-363", "SOT-363", 300.0),
    ("TO-263", "TO-263", 40.0),
    ("D2PAK", "D2PAK", 40.0),
    ("TO-252", "TO-252", 50.0),
    ("DPAK", "DPAK", 50.0),
    ("TO-220", "TO-220", 50.0),
    ("SOIC-8", "SOIC-8", 120.0),
    ("SOIC", "SOIC", 120.0),
    ("TSSOP", "TSSOP", 100.0),
    ("MSOP", "MSOP", 150.0),
    ("QFN", "QFN", 35.0),
    ("DFN", "DFN", 50.0),
    ("LQFP", "LQFP", 60.0),
    ("TQFP", "TQFP", 60.0),
    ("BGA", "BGA", 40.0),
    ("2512", "2512", 60.0),
    ("2010", "2010", 80.0),
    ("1812", "1812", 90.0),
    ("1206", "1206", 100.0),
    ("0805", "0805", 150.0),
    ("0603", "0603", 200.0),
    ("0402", "0402", 250.0),
]


def lookup_package(footprint):
    """(package name, thetaJA) for the first table entry contained in the
    footprint name (case-insensitive), or None."""
    low = (footprint or "").lower()
    for needle, name, theta in PACKAGE_THETA_JA:
        if needle.lower() in low:
            return name, theta
    return None


def parts_from_board(pcb_path):
    """[{"ref", "footprint", "value"}] for every footprint of a .kicad_pcb."""
    with open(pcb_path, encoding="utf-8") as fh:
        root = ks.parse(fh.read())
    parts = []
    for fp in ks.children(root, "footprint"):
        props = {}
        for p in ks.children(fp, "property"):
            if len(p) >= 3:
                props[str(p[1])] = str(p[2])
        ref = props.get("Reference")
        if not ref:
            continue
        parts.append({"ref": ref, "footprint": str(fp[1]) if len(fp) > 1 else "",
                      "value": props.get("Value", "")})
    return parts


def board_positions(pcb_path):
    """{ref: {"x", "y"}} (mm, the footprint's (at x y)) for a .kicad_pcb."""
    with open(pcb_path, encoding="utf-8") as fh:
        root = ks.parse(fh.read())
    out = {}
    for fp in ks.children(root, "footprint"):
        ref = next((str(p[2]) for p in ks.children(fp, "property")
                    if len(p) >= 3 and str(p[1]) == "Reference"), None)
        at = ks.children(fp, "at")
        if ref and at and len(at[0]) >= 3:
            out[ref] = {"x": float(str(at[0][1])), "y": float(str(at[0][2]))}
    return out


def _op_power(entry):
    """Power in W from one operating-point part entry, or None."""
    if not isinstance(entry, dict):
        return None
    reg = entry.get("regulator")
    if isinstance(reg, dict):
        vin, vout = float(reg["vin"]), float(reg["vout"])
        iout, iq = float(reg["iout"]), float(reg.get("iq", 0.0))
        return (vin - vout) * iout + vin * iq
    pins = entry.get("pins")
    if isinstance(pins, dict) and pins:
        return sum(float(p["v"]) * float(p["i"]) for p in pins.values())
    return None


def _severity(tj):
    if tj is None:
        return "info"
    if tj >= TJ_MAX_C:
        return "error"
    if tj > WARN_ABOVE_C:
        return "warning"
    return "info"


def estimate(parts, op=None, ambient_c=None):
    """One row per part; see the module docstring for the row fields."""
    ta = DEFAULT_AMBIENT_C if ambient_c is None else float(ambient_c)
    ta_source = "default" if ambient_c is None else "entered"
    op_parts = (op or {}).get("parts") or {}
    rows = []
    for part in parts:
        ref = part.get("ref", "")
        footprint = part.get("footprint", "")
        row = {"ref": ref, "footprint": footprint, "ta_c": ta,
               "ta_source": ta_source, "power_w": None, "power_source": None,
               "theta_ja": None, "theta_ja_source": None, "package": None,
               "tj_c": None, "tj_max_c": TJ_MAX_C, "tj_max_label": TJ_MAX_LABEL,
               "severity": "info", "note": NOTE, "reason": None}

        power = _op_power(op_parts.get(ref))
        if power is not None:
            row["power_w"], row["power_source"] = power, "operating point"
        elif part.get("power_w") is not None:
            row["power_w"], row["power_source"] = float(part["power_w"]), "entered"

        if part.get("theta_ja") is not None:
            row["theta_ja"], row["theta_ja_source"] = float(part["theta_ja"]), "entered"
        else:
            hit = lookup_package(footprint)
            if hit:
                row["package"], row["theta_ja"] = hit
                row["theta_ja_source"] = "package default"

        if row["power_w"] is None:
            row["reason"] = "no power value"
        elif row["theta_ja"] is None:
            row["reason"] = "no θJA: footprint matches no known package"
        if row["reason"] is None:
            row["tj_c"] = round(ta + row["power_w"] * row["theta_ja"], 1)
            row["severity"] = _severity(row["tj_c"])
        rows.append(row)
    return rows
