#!/usr/bin/env python3
"""fab_formats - PCBWay and NextPCB BOM / position CSVs.

Turns the bom.csv and pos.csv the fab job already produces (kicad_bom and
kicad_fab output) plus a {ref -> "smt"|"tht"} mount map into the upload layouts
of PCBWay and NextPCB. Coordinates are mm, Y up, exactly as kicad-cli writes
them; no JLC rotation offsets are applied.

  write_pcbway(bom, pos, mount, out_dir)            -> PCBWay_bom.csv, PCBWay_positions.csv
  write_nextpcb(bom, pos, mount, out_dir, board)    -> BOM-<board>.csv, CPL-<board>.csv

Each returns {"files": [paths], "missing_mpn": n}.
"""

from __future__ import annotations

import csv
import os

import translate_bom_pnp as t

PCBWAY_BOM_HEADER = ["Designator", "Quantity", "Value", "Footprint", "Package",
                     "MPN", "DNP", "Mount_Type"]
PCBWAY_POS_HEADER = ["pos_x", "pos_y", "rotation", "side", "designator", "mpn",
                     "pack", "footprint", "value", "mount_type"]
NEXTPCB_BOM_HEADER = ["Designator", "Quantity", "MPN", "manufacturer",
                      "Package/Footprint", "Description", "Procurement Type",
                      "Customer Note"]
NEXTPCB_CPL_HEADER = ["Designator", "Val", "Package", "Mid X", "Mid Y",
                      "Rotation", "Layer"]

_DNP_FIELDS = ("dnp", "do not populate")


def _read(path: str) -> tuple[list[str], list[list[str]]]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = [r for r in csv.reader(f) if any((c or "").strip() for c in r)]
    return (rows[0], rows[1:]) if rows else ([], [])


def _cell(row: list[str], idx: int | None) -> str:
    return (row[idx] or "").strip() if idx is not None and idx < len(row) else ""


def _num(v: float) -> str:
    return f"{v:.4f}".rstrip("0").rstrip(".") if v else "0"


def _read_parts(bom_path: str) -> list[dict]:
    """One dict per designator, in BOM order."""
    header, rows = _read(bom_path)
    c_des = t._find_col(header, t.BOM_DES_FIELDS)
    c_val = t._find_col(header, t.BOM_VAL_FIELDS)
    c_foot = t._find_col(header, t.BOM_FOOT_FIELDS)
    c_mpn = t._find_col(header, t.BOM_MPN_FIELDS)
    c_mfg = t._find_col(header, t.BOM_MFG_FIELDS)
    c_dnp = t._find_col(header, _DNP_FIELDS)
    if c_des is None:
        raise ValueError(f"BOM has no Designator/Reference column: {header}")
    parts = []
    for r in rows:
        for ref in t._expand_designators(_cell(r, c_des)):
            parts.append({
                "ref": ref,
                "value": _cell(r, c_val),
                "footprint": _cell(r, c_foot),
                "mpn": _cell(r, c_mpn),
                "mfg": _cell(r, c_mfg),
                "dnp": _cell(r, c_dnp).lower() in ("1", "true", "yes", "dnp", "x"),
            })
    return parts


def _groups(parts: list[dict]) -> list[list[dict]]:
    """Group by value/footprint/MPN, in first-appearance order."""
    out: dict[tuple, list[dict]] = {}
    for p in parts:
        out.setdefault((p["value"], p["footprint"], p["mpn"]), []).append(p)
    return list(out.values())


def _package(footprint: str) -> str:
    return footprint.split(":", 1)[-1]


def _read_pos(pos_path: str) -> list[dict]:
    header, rows = _read(pos_path)
    c_ref = t._find_col(header, t.PNP_REF_FIELDS)
    c_x = t._find_col(header, t.PNP_X_FIELDS + ("posx",))
    c_y = t._find_col(header, t.PNP_Y_FIELDS + ("posy",))
    c_layer = t._find_col(header, t.PNP_LAYER_FIELDS)
    c_rot = t._find_col(header, t.PNP_ROT_FIELDS)
    c_val = t._find_col(header, t.BOM_VAL_FIELDS)
    c_pkg = t._find_col(header, ("package",))
    if None in (c_ref, c_x, c_y):
        raise ValueError(f"positions file lacks Ref/PosX/PosY columns: {header}")
    unit_x = t._parse_units_from_header(header[c_x])
    unit_y = t._parse_units_from_header(header[c_y])
    out = []
    for r in rows:
        ref = _cell(r, c_ref)
        x = t._coord_to_mm(_cell(r, c_x), unit_x)
        y = t._coord_to_mm(_cell(r, c_y), unit_y)
        if not ref or x is None or y is None:
            continue
        try:
            rot = float(_cell(r, c_rot) or 0)
        except ValueError:
            rot = 0.0
        out.append({
            "ref": ref, "x": x, "y": y, "rot": rot % 360,
            "bottom": t._normalize_layer(_cell(r, c_layer)) == "B",
            "value": _cell(r, c_val), "package": _cell(r, c_pkg),
        })
    return out


def _open(path: str, bom: bool):
    f = open(path, "w", newline="", encoding="utf-8-sig" if bom else "utf-8")
    return f, csv.writer(f, lineterminator="\n")


def _mount(mount: dict, ref: str) -> str:
    return "tht" if mount.get(ref) == "tht" else "smt"


def _missing(parts: list[dict]) -> int:
    return sum(1 for p in parts if not p["mpn"])


def write_pcbway(bom_path: str, pos_path: str, mount: dict, out_dir: str) -> dict:
    parts = _read_parts(bom_path)
    by_ref = {p["ref"]: p for p in parts}
    os.makedirs(out_dir, exist_ok=True)
    bom_out = os.path.join(out_dir, "PCBWay_bom.csv")
    pos_out = os.path.join(out_dir, "PCBWay_positions.csv")

    f, w = _open(bom_out, True)
    with f:
        w.writerow(PCBWAY_BOM_HEADER)
        for g in _groups(parts):
            p = g[0]
            w.writerow([", ".join(x["ref"] for x in g), len(g), p["value"],
                        p["footprint"], _package(p["footprint"]), p["mpn"],
                        "DNP" if all(x["dnp"] for x in g) else "",
                        _mount(mount, p["ref"])])

    f, w = _open(pos_out, True)
    with f:
        w.writerow(PCBWAY_POS_HEADER)
        for r in _read_pos(pos_path):
            p = by_ref.get(r["ref"], {})
            fp = p.get("footprint", "")
            w.writerow([_num(r["x"]), _num(r["y"]), _num(r["rot"]),
                        "bottom" if r["bottom"] else "top", r["ref"],
                        p.get("mpn", ""), r["package"] or _package(fp), fp,
                        p.get("value") or r["value"], _mount(mount, r["ref"])])
    return {"files": [bom_out, pos_out], "missing_mpn": _missing(parts)}


def write_nextpcb(bom_path: str, pos_path: str, mount: dict, out_dir: str,
                  board: str) -> dict:
    parts = _read_parts(bom_path)
    by_ref = {p["ref"]: p for p in parts}
    os.makedirs(out_dir, exist_ok=True)
    bom_out = os.path.join(out_dir, f"BOM-{board}.csv")
    cpl_out = os.path.join(out_dir, f"CPL-{board}.csv")

    f, w = _open(bom_out, False)
    with f:
        w.writerow(NEXTPCB_BOM_HEADER)
        for g in _groups(parts):
            p = g[0]
            w.writerow([", ".join(x["ref"] for x in g), len(g), p["mpn"],
                        p["mfg"], p["footprint"], p["value"], "", ""])

    f, w = _open(cpl_out, False)
    with f:
        w.writerow(NEXTPCB_CPL_HEADER)
        for r in _read_pos(pos_path):
            p = by_ref.get(r["ref"], {})
            rot = (180 - r["rot"]) % 360 if r["bottom"] else r["rot"]
            w.writerow([r["ref"], p.get("value") or r["value"],
                        r["package"] or _package(p.get("footprint", "")),
                        _num(r["x"]), _num(r["y"]), _num(rot),
                        "bottom" if r["bottom"] else "top"])
    return {"files": [bom_out, cpl_out], "missing_mpn": _missing(parts)}
