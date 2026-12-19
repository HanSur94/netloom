"""Common JEDEC package names -> footprint generator values.

`resolve("SOIC-8")` returns the dims dict `part_gen.gen_footprint` takes
(mm): layout "dual" | "quad", pad_count, pitch, pad_w / pad_h (pad_w runs
away from the body), span (centre to centre of opposite pad rows), body_w /
body_h, smd, and "ep" [w, h] for an exposed pad. An unknown name returns
None; the footprint is then built from the dimensions in the part data.

The numbers are nominal land patterns in the IPC-7351 style, written down
here per family; they are not copied from a library.
"""

import re

# family -> pitch, pad (w, h), row span, body width, body length = (n/2-1)*pitch + extra
DUAL = {
    "SOIC": {"pitch": 1.27, "pad": (1.95, 0.6), "span": 4.95, "body_w": 3.9, "extra": 1.09,
             "smd": True},
    "TSSOP": {"pitch": 0.65, "pad": (1.475, 0.4), "span": 5.725, "body_w": 4.4, "extra": 1.1,
              "smd": True},
    "DIP": {"pitch": 2.54, "pad": (1.6, 1.6), "span": 7.62, "body_w": 6.35, "extra": 1.65,
            "smd": False, "drill": 0.8},
}
# pad count -> body, pitch, pad (w, h), span, exposed pad
QFN = {
    16: (3.0, 0.5, (0.8, 0.25), 2.9, 1.7),
    20: (4.0, 0.5, (0.8, 0.25), 3.9, 2.6),
    24: (4.0, 0.5, (0.8, 0.25), 3.9, 2.6),
    28: (5.0, 0.5, (0.875, 0.25), 4.875, 3.25),
    32: (5.0, 0.5, (0.875, 0.25), 4.875, 3.45),
    40: (6.0, 0.5, (0.875, 0.25), 5.875, 4.6),
    48: (7.0, 0.5, (0.875, 0.25), 6.875, 5.6),
    64: (9.0, 0.5, (0.875, 0.25), 8.875, 7.15),
}
# LQFP/TQFP pad count -> body, pitch, pad (w, h), span; no exposed pad
QFP = {
    32: (7.0, 0.8, (1.475, 0.55), 8.325),
    44: (10.0, 0.8, (1.475, 0.55), 11.3),
    48: (7.0, 0.5, (1.475, 0.3), 8.325),
    64: (10.0, 0.5, (1.475, 0.3), 11.375),
    100: (14.0, 0.5, (1.475, 0.3), 15.375),
}
# SOT name -> sides [left, right], tab pad (w, h) or None, pitch, pad (w, h), span, body (w, h)
SOT = {
    "SOT-23-3": ([2, 1], None, 0.95, (1.0, 0.6), 1.875, (1.3, 2.9)),
    "SOT-23-5": ([3, 2], None, 0.95, (1.0, 0.6), 2.2, (1.6, 2.9)),
    "SOT-23-6": ([3, 3], None, 0.95, (1.0, 0.6), 2.2, (1.6, 2.9)),
    "SOT-223": ([3, 0], (3.4, 3.0), 2.3, (2.0, 1.5), 6.3, (3.5, 6.5)),
}
ALIASES = {"SO": "SOIC", "SOP": "SOIC", "SOIC": "SOIC", "SOICN": "SOIC",
           "TSSOP": "TSSOP", "DIP": "DIP", "PDIP": "DIP", "CDIP": "DIP",
           "QFN": "QFN", "VQFN": "QFN", "WQFN": "QFN", "DFN": None,
           "LQFP": "LQFP", "TQFP": "TQFP", "SOT": "SOT"}
NAME_RE = re.compile(r"^([A-Z]+)[\s_-]*(\d{1,3})(?:[\s_-]*(.*))?$")


def parse(name):
    """("SOIC", 8, has_ep) of a package name, or None."""
    m = NAME_RE.match(str(name or "").strip().upper().replace("–", "-"))
    if not m:
        return None
    family = ALIASES.get(m.group(1))
    if not family:
        return None
    rest = m.group(3) or ""
    if family == "SOT":     # the number is part of the name: SOT-23-<pins>, SOT-223
        pins = re.match(r"\d+", rest)
        base = int(m.group(2))
        if base == 223:    # only SOT-223 / SOT-223-3 (3 pins + tab); -5/-6/-8 are other parts
            return ("SOT-223", 4, False) if re.fullmatch(r"3?", rest) else None
        return ("SOT-23", int(pins.group()), False) if base == 23 and pins else None
    return family, int(m.group(2)), "1EP" in rest or re.search(r"(^|[\s_-])EP", rest) is not None


def canonical(name):
    """"SOIC-8", "QFN-32-EP", "SOT-23-5" ... or None when the name is not in the table."""
    hit = parse(name)
    if not hit or resolve(name) is None:
        return None
    family, count, _ep = hit
    if family == "SOT-223":
        return family
    if family == "SOT-23":
        return "SOT-23-%d" % count
    return "%s-%d%s" % (family, count, "-EP" if family == "QFN" else "")


def resolve(name):
    hit = parse(name)
    if not hit:
        return None
    family, count, _ep = hit
    if family in ("SOT-23", "SOT-223"):
        row = SOT.get("SOT-223" if family == "SOT-223" else "SOT-23-%d" % count)
        if not row:
            return None
        sides, tab, pitch, pad, span, body = row
        return {"layout": "sot", "pad_count": sides[0] + sides[1] + (1 if tab else 0),
                "sides": list(sides), "tab": list(tab) if tab else None, "pitch": pitch,
                "pad_w": pad[0], "pad_h": pad[1], "span": span,
                "body_w": body[0], "body_h": body[1], "smd": True, "ep": None}
    if family in ("LQFP", "TQFP"):
        row = QFP.get(count)
        if not row or _ep:      # the table has no exposed-pad QFP: datasheet dims decide
            return None
        body, pitch, pad, span = row
        return {"layout": "quad", "pad_count": count, "pitch": pitch,
                "pad_w": pad[0], "pad_h": pad[1], "span": span,
                "body_w": body, "body_h": body, "smd": True, "ep": None}
    if family == "QFN":
        row = QFN.get(count)
        if not row:
            return None
        body, pitch, pad, span, ep = row
        return {"layout": "quad", "pad_count": count, "pitch": pitch,
                "pad_w": pad[0], "pad_h": pad[1], "span": span,
                "body_w": body, "body_h": body, "smd": True, "ep": [ep, ep]}
    spec = DUAL[family]
    if count < 4 or count % 2 or count > 64:
        return None
    out = {"layout": "dual", "pad_count": count, "pitch": spec["pitch"],
           "pad_w": spec["pad"][0], "pad_h": spec["pad"][1], "span": spec["span"],
           "body_w": spec["body_w"],
           "body_h": round((count // 2 - 1) * spec["pitch"] + spec["extra"], 3),
           "smd": spec["smd"], "ep": None}
    if "drill" in spec:
        out["drill"] = spec["drill"]
    return out
