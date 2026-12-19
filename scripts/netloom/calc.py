"""Pure-stdlib PCB engineering calculators (trace width/current, microstrip and
stripline impedance, via current).

Every calculator returns ``{ok: True, value, unit, method, inputs, note, ...}``
or ``{ok: False, error}``; ``error`` names the offending input. Lengths in the
API are mm (copper thickness and plating in um). Mil only appears internally in
the IPC current fits.

Input limits: current, widths, heights, spacing, drill, plating, copper
thickness and temperature rise must be finite and > 0 (``t_um`` of the
impedance calculators may be 0); ``er`` must be >= 1.
"""
import math

_MIL_PER_MM = 1000.0 / 25.4

# IPC-2221 (1998) fit  I = k * dT^0.44 * A^0.725  (A in mil^2, dT in K).
_IPC2221_B = 0.44
_IPC2221_C = 0.725
_IPC2221_K_EXT = 0.048
_IPC2221_K_INT = 0.024
# External-layer "IPC-2152" fit: same functional form with k recalibrated to the
# IPC-2152 external-layer curve (2 A / 10 K / 35 um -> 0.93 mm). IPC-2152 itself
# is a family of charts; this closed-form k is a calibrated approximation.
_IPC2152_K_EXT = 0.0423

_INTERNAL_NOTE = ("Inner layer: the IPC-2152 fit is not used for internal "
                  "layers; IPC-2221 (k=0.024) is reported instead.")


def _err(msg):
    return {"ok": False, "error": msg}


def _check(name, v, allow_zero=False):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return f"{name} must be a finite number"
    if v < 0 or (v == 0 and not allow_zero):
        return f"{name} must be {'>= 0' if allow_zero else '> 0'}"
    return None


def _first_error(*checks):
    """checks: (name, value[, allow_zero]) tuples; first problem wins."""
    for c in checks:
        e = _check(*c)
        if e:
            return e
    return None


def _check_er(er):
    e = _check("er", er)
    if e:
        return e
    return "er must be >= 1" if er < 1 else None


def _ok(value, unit, method, inputs, note, **extra):
    d = {"ok": True, "value": value, "unit": unit, "method": method,
         "inputs": inputs, "note": note}
    d.update(extra)
    return d


def _current_from_area(area_mil2, rise_k, k):
    return k * rise_k ** _IPC2221_B * area_mil2 ** _IPC2221_C


def _width_mm(current_a, rise_k, copper_um, k):
    area = (current_a / (k * rise_k ** _IPC2221_B)) ** (1.0 / _IPC2221_C)
    return area / (copper_um / 25.4) / _MIL_PER_MM


def trace_width(current_a, rise_k=10.0, copper_um=35.0, internal=False):
    """Minimum trace width (mm) for a current and temperature rise."""
    e = _first_error(("current_a", current_a), ("rise_k", rise_k),
                     ("copper_um", copper_um))
    if e:
        return _err(e)
    inputs = {"current_a": current_a, "rise_k": rise_k, "copper_um": copper_um,
              "internal": bool(internal)}
    w_ext2221 = _width_mm(current_a, rise_k, copper_um, _IPC2221_K_EXT)
    if internal:
        w = _width_mm(current_a, rise_k, copper_um, _IPC2221_K_INT)
        return _ok(w, "mm", "IPC-2221 internal layer (k=0.024)", inputs,
                   _INTERNAL_NOTE, ipc2221_external_mm=w_ext2221)
    w = _width_mm(current_a, rise_k, copper_um, _IPC2152_K_EXT)
    return _ok(w, "mm", "IPC-2152 external-layer fit", inputs,
               "External layer, still air; the IPC-2152 fit is an "
               "approximation (IPC-2221 external width given alongside).",
               ipc2221_external_mm=w_ext2221)


def trace_current(width_mm, rise_k=10.0, copper_um=35.0, internal=False):
    """Maximum current (A) of a trace for a temperature rise."""
    e = _first_error(("width_mm", width_mm), ("rise_k", rise_k),
                     ("copper_um", copper_um))
    if e:
        return _err(e)
    inputs = {"width_mm": width_mm, "rise_k": rise_k, "copper_um": copper_um,
              "internal": bool(internal)}
    area = width_mm * _MIL_PER_MM * (copper_um / 25.4)
    ext2221 = _current_from_area(area, rise_k, _IPC2221_K_EXT)
    if internal:
        i = _current_from_area(area, rise_k, _IPC2221_K_INT)
        return _ok(i, "A", "IPC-2221 internal layer (k=0.024)", inputs,
                   _INTERNAL_NOTE, ipc2221_external_a=ext2221)
    i = _current_from_area(area, rise_k, _IPC2152_K_EXT)
    return _ok(i, "A", "IPC-2152 external-layer fit", inputs,
               "External layer, still air; approximation.",
               ipc2221_external_a=ext2221)


# --- Microstrip: Hammerstad & Jensen (1980) with thickness correction. ------
# Ported from scikit-rf (skrf/media/mline.py), which is distributed under:
#
#   BSD 3-Clause License
#   Copyright (c) 2009-2023, scikit-rf Developers (see scikit-rf AUTHORS)
#   All rights reserved.
#   Redistribution and use in source and binary forms, with or without
#   modification, are permitted provided that the following conditions are met:
#   1. Redistributions of source code must retain the above copyright notice,
#      this list of conditions and the following disclaimer.
#   2. Redistributions in binary form must reproduce the above copyright
#      notice, this list of conditions and the following disclaimer in the
#      documentation and/or other materials provided with the distribution.
#   3. Neither the name of the copyright holder nor the names of its
#      contributors may be used to endorse or promote products derived from
#      this software without specific prior written permission.
#   THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
#   AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
#   IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
#   ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
#   LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
#   CONSEQUENTIAL DAMAGES ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE.
_ETA0 = 376.730313668


def _hj_z01(u):
    f = 6.0 + (2 * math.pi - 6.0) * math.exp(-((30.666 / u) ** 0.7528))
    return _ETA0 / (2 * math.pi) * math.log(f / u + math.sqrt(1 + (2.0 / u) ** 2))


def _hj_eeff(u, er):
    a = (1 + math.log((u ** 4 + (u / 52.0) ** 2) / (u ** 4 + 0.432)) / 49.0
         + math.log(1 + (u / 18.1) ** 3) / 18.7)
    b = 0.564 * ((er - 0.9) / (er + 3.0)) ** 0.053
    return (er + 1) / 2 + (er - 1) / 2 * (1 + 10.0 / u) ** (-a * b)


def _microstrip(w, h, t, er):
    """Return (z0, eeff) for w, h, t in the same unit (static, no dispersion)."""
    u = w / h
    if t > 0:
        big_t = t / h
        coth2 = 1.0 / math.tanh(math.sqrt(6.517 * u)) ** 2
        du1 = big_t / math.pi * math.log(1 + 4 * math.e / (big_t * coth2))
        du = du1 * (1 + 1 / math.cosh(math.sqrt(er - 1))) / 2
        u1, ur = u + du1, u + du
    else:
        u1 = ur = u
    e_ur = _hj_eeff(ur, er)
    # Z0 uses the thickness-corrected width only; the (z1/zr)^2 factor
    # applies to the reported effective permittivity (Hammerstad & Jensen).
    return (_hj_z01(ur) / math.sqrt(e_ur),
            e_ur * (_hj_z01(u1) / _hj_z01(ur)) ** 2)


def microstrip_z0(width_mm, height_mm, er, t_um=35.0):
    """Characteristic impedance (ohm) of a surface microstrip."""
    e = (_first_error(("width_mm", width_mm), ("height_mm", height_mm))
         or _check_er(er) or _first_error(("t_um", t_um, True)))
    if e:
        return _err(e)
    z0, eeff = _microstrip(width_mm, height_mm, t_um / 1000.0, er)
    return _ok(z0, "ohm",
               "Hammerstad-Jensen microstrip (ported from scikit-rf MLine)",
               {"width_mm": width_mm, "height_mm": height_mm, "er": er,
                "t_um": t_um},
               "Static (low-frequency) value; no dispersion or loss.",
               er_eff=eeff)


def stripline_z0(width_mm, spacing_mm, er, t_um=35.0):
    """Characteristic impedance (ohm) of a centred stripline.

    ``spacing_mm`` is the distance b between the two ground planes.
    """
    e = (_first_error(("width_mm", width_mm), ("spacing_mm", spacing_mm))
         or _check_er(er) or _first_error(("t_um", t_um, True)))
    if e:
        return _err(e)
    b, w, t = spacing_mm, width_mm, t_um / 1000.0
    if t >= b:
        return _err("t_um must be smaller than spacing_mm")
    x = t / b
    if x > 0:
        m = 2.0 / (1 + 2 * x / (3 * (1 - x)))
        dw = (b - t) * x /(math.pi * (1 - x)) * (
            1 - 0.5 * math.log((x / (2 - x)) ** 2
                               + (0.0796 * x / (w / b + 1.1 * x)) ** m))
    else:
        dw = 0.0
    we = w + dw
    q = 8.0 * (b - t) / (math.pi * we)
    z0 = 30.0 / math.sqrt(er) * math.log(
        1 + 4.0 * (b - t) / (math.pi * we) * (q + math.sqrt(q * q + 6.27)))
    return _ok(z0, "ohm",
               "Wheeler (1978) stripline with finite-thickness width correction",
               {"width_mm": width_mm, "spacing_mm": spacing_mm, "er": er,
                "t_um": t_um},
               "Centred stripline; approximation.")


def via_current(drill_mm, plating_um=25.0, rise_k=10.0):
    """Approximate current (A) of a plated via barrel for a temperature rise."""
    e = _first_error(("drill_mm", drill_mm), ("plating_um", plating_um),
                     ("rise_k", rise_k))
    if e:
        return _err(e)
    t = plating_um / 1000.0
    area_mm2 = math.pi * ((drill_mm + 2 * t) ** 2 - drill_mm ** 2) / 4.0
    i = _current_from_area(area_mm2 * _MIL_PER_MM ** 2, rise_k, _IPC2152_K_EXT)
    return _ok(i, "A",
               "barrel cross-section treated as an IPC-2152 external trace",
               {"drill_mm": drill_mm, "plating_um": plating_um,
                "rise_k": rise_k},
               "Approximation: the barrel annulus pi((d+2t)^2-d^2)/4 is "
               "treated as a trace cross-section; real vias cool differently.",
               area_mm2=area_mm2)


# ---- one entry point for the agent tools and POST /api/v1/calc ------------- #

# kind -> (function, its inputs). The first input is the one that has no
# default; ``internal`` is a flag, every other input a number.
_KINDS = {
    "trace-width": (trace_width, ("current_a", "rise_k", "copper_um", "internal")),
    "trace-current": (trace_current, ("width_mm", "rise_k", "copper_um", "internal")),
    "via-current": (via_current, ("drill_mm", "plating_um", "rise_k")),
}
# impedance type -> (function, inputs); the first three have no default
_IMPEDANCE_TYPES = {
    "microstrip": (microstrip_z0, ("width_mm", "height_mm", "er", "t_um")),
    "stripline": (stripline_z0, ("width_mm", "spacing_mm", "er", "t_um")),
}
KINDS = tuple(_KINDS) + ("impedance",)


def run(kind, inputs=None):
    """The calculator ``kind`` on ``inputs`` (a dict of the function's
    parameters; impedance also takes ``type``: microstrip or stripline).

    Returns the calculator dict, or ``{ok: False, error}`` for an unknown kind
    or type, a missing input or a bad value; it never raises.
    """
    inputs = {} if inputs is None else inputs
    if not isinstance(inputs, dict):
        return _err("inputs must be an object")
    if kind == "impedance":
        typ = inputs.get("type")
        if typ not in _IMPEDANCE_TYPES:
            return _err("type must be 'microstrip' or 'stripline'")
        fn, names = _IMPEDANCE_TYPES[typ]
        n_required = 3
    elif isinstance(kind, str) and kind in _KINDS:
        fn, names = _KINDS[kind]
        n_required = 1
    else:
        return _err("kind must be one of: %s" % ", ".join(KINDS))
    for name in names[:n_required]:
        if inputs.get(name) is None:
            return _err("%s is required" % name)
    return fn(**{n: inputs[n] for n in names if inputs.get(n) is not None})
