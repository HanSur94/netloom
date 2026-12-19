"""Schematic model -> the v1 API document (docs/design/netloom-v6-architecture.md)."""

from __future__ import annotations

import base64
import hashlib
import struct
import os

from .. import geom
from .. import sexpr as ks
from . import comments, connectivity, load as loader
from .resolve import (DEFAULT_LINE, effects_dict, label_frame, resolve_symbol,
                      sheet_graphic)

VERSION = 1
JUNCTION_DIAMETER = 0.9144     # 36 mil, eeschema's default
WIRE_WIDTH = DEFAULT_LINE
BUS_WIDTH = 0.3048


def build(sch, rev=""):
    """Resolved, connected, JSON-ready document for one sheet."""
    box = geom.BBox()
    symbols = []
    for sym in sch.symbols:
        resolved = resolve_symbol(sym, sch.lib_symbols.get(sym.cache_key))
        symbols.append(resolved)
        b = resolved["bbox"]
        box.add((b[0], b[1])).add((b[2], b[3]))
        for f in resolved["fields"]:
            if not f["hidden"]:
                box.add(tuple(f["at"]))
    conn = connectivity.build(sch, symbols)
    for sym in symbols:
        for i, pin in enumerate(sym["pins"]):
            pin["net"] = conn.pin_net.get((sym["uuid"], i))

    wires = []
    for w in sch.wires:
        for p in w.pts:
            box.add(p)
        wires.append({"uuid": w.uuid, "kind": w.kind, "pts": [geom.pt(p) for p in w.pts],
                      "w": geom.r4(w.width) if w.width else
                      (BUS_WIDTH if w.kind == "bus" else WIRE_WIDTH),
                      "net": conn.item_net.get(w.uuid)})
    for e in sch.bus_entries:
        end = geom.add(e.at, e.size)
        box.add(e.at).add(end)
        wires.append({"uuid": e.uuid, "kind": "bus_entry",
                      "pts": [geom.pt(e.at), geom.pt(end)], "w": WIRE_WIDTH,
                      "net": None})

    labels = []
    for lab in sch.labels:
        box.add(lab.at, 1.27)
        angle, jh = label_frame(lab.angle)
        labels.append({"uuid": lab.uuid, "kind": lab.kind, "text": lab.text,
                       "at": geom.pt(lab.at), "spin": geom.norm_angle(lab.angle),
                       "angle": angle, "jh": jh, "shape": lab.shape,
                       "size": geom.r4(lab.effects.size[0]),
                       "net": conn.item_net.get(lab.uuid)})

    graphics = []
    for g in sch.graphics:
        item, gbox = sheet_graphic(g)
        if item:
            graphics.append(item)
            box.merge(gbox)

    texts = []
    for t in sch.texts:
        box.add(t.at, 1.27)
        texts.append(dict({"uuid": t.uuid, "text": t.text, "at": geom.pt(t.at),
                           "angle": geom.norm_angle(t.angle),
                           "box": geom.pt(t.box) if t.box else None},
                          **effects_dict(t.effects)))

    sections = _sections(sch, symbols)

    sheets = []
    for s in sch.sheets:
        box.add(s.at).add(geom.add(s.at, s.size))
        sheets.append({"uuid": s.uuid, "at": geom.pt(s.at), "size": geom.pt(s.size),
                       "name": s.name, "file": s.file,
                       "pins": [{"uuid": p.uuid, "name": p.name, "type": p.etype,
                                 "at": geom.pt(p.at), "spin": geom.norm_angle(p.angle),
                                 "size": geom.r4(p.effects.size[0])} for p in s.pins],
                       "fields": [{"name": f.name, "text": f.text, "at": geom.pt(f.at),
                                   "angle": geom.norm_angle(f.angle),
                                   "hidden": f.hidden, **effects_dict(f.effects)}
                                  for f in s.fields]})

    return {
        "version": VERSION,
        "file": os.path.basename(sch.path) if sch.path else "",
        "rev": rev,
        "uuid": sch.uuid,
        "paper": sch.paper,
        "title_block": title_block(sch.tree),
        "bbox": box.to_list() or [0, 0, sch.paper["w"], sch.paper["h"]],
        "symbols": symbols,
        "wires": wires,
        "junctions": [{"uuid": j.uuid, "at": geom.pt(j.at),
                       "d": geom.r4(j.diameter or JUNCTION_DIAMETER),
                       "net": conn.item_net.get(j.uuid)} for j in sch.junctions],
        "no_connects": [{"uuid": n.uuid, "at": geom.pt(n.at)} for n in sch.no_connects],
        "labels": labels,
        "texts": texts,
        "comments": [p for p in (comments.decode(c.text) for c in sch.carriers) if p],
        "sections": sections,
        "graphics": graphics,
        "images": [{"uuid": i.uuid, "at": geom.pt(i.at), "scale": geom.r4(i.scale), "data": i.data, "px": png_size(i.data)}
                   for i in sch.images],
        "sheets": sheets,
        "nets": conn.nets,
    }


SECTION_MARKER = "netloom-section:"     # href of a section's title text (see sch_model)


def _sections(sch, symbols):
    """Named boxes: a title text whose href names a rectangle of the sheet.
    Members are the parts whose box centre lies inside the rectangle."""
    rects = {g.uuid: g.node for g in sch.graphics if g.node is not None and g.node[0].text == "rectangle"}
    out = []
    for t in sch.texts:
        eff = ks.child(t.node, "effects") if t.node is not None else None
        href = (ks.value(eff, "href", "") or "") if eff is not None else ""
        rect = rects.get(href[len(SECTION_MARKER):]) if href.startswith(SECTION_MARKER) else None
        if rect is None:
            continue
        a = [float(v) for v in ks.values(rect, "start")[:2]]
        b = [float(v) for v in ks.values(rect, "end")[:2]]
        x0, y0, x1, y1 = min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])
        members = []
        for sym in symbols:
            bb = sym["bbox"]
            if (x0 <= (bb[0] + bb[2]) / 2 <= x1 and y0 <= (bb[1] + bb[3]) / 2 <= y1
                    and sym["ref"] not in members):
                members.append(sym["ref"])
        out.append({"id": href[len(SECTION_MARKER):], "title_id": t.uuid, "name": t.text,
                    "rect": [geom.r4(x0), geom.r4(y0), geom.r4(x1), geom.r4(y1)],
                    "members": members})
    return out


def png_size(data):
    try:
        raw = base64.b64decode(data)
        if raw.startswith(b"\x89PNG\r\n\x1a\n") and len(raw) >= 24:
            return list(struct.unpack(">II", raw[16:24]))
    except (ValueError, TypeError):
        pass
    return None


def title_block(tree):
    out = {}
    block = ks.child(tree, "title_block")
    for name in ("title", "date", "rev", "company"):
        value = ks.value(block, name) if block is not None else None
        if value is not None:
            out[name] = ks.unescape(value)
    for comment in ks.children(block, "comment") if block is not None else []:
        vals = [a.text for a in comment[1:] if isinstance(a, ks.Atom)]
        if len(vals) >= 2:
            out["comment" + vals[0]] = ks.unescape(vals[1])
    return out


def file_rev(data):
    return hashlib.sha1(data).hexdigest()


def load_document(path):
    """Read, resolve and connect one schematic file -> (document, model)."""
    with open(path, "rb") as fh:
        raw = fh.read()
    sch = loader.load_text(raw.decode("utf-8"), os.path.abspath(path))
    return build(sch, file_rev(raw)), sch
