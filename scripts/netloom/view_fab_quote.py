"""Fab house quote hand-off (/api/v1/fab/package, /api/v1/fab/send-to-quote,
/api/v1/fab/send-to-oshpark).

With the fab choice "other", nothing is uploaded: on an explicit request the viewer's host reveals the fab
package ZIP (the newest ZIP of the Design > Fabrication output dialog, else
fab/<board stem>-fab.zip written by run.export-fab) in Finder and
opens the configured quote page in the default browser, so the user can drag
the file into the quote form. Neither the ZIP nor the URL comes from the
request: the ZIP is derived from the project and the board, the URL from the
settings.

With the fab choice "oshpark" the package also carries a price estimate from
OSH Park's published prices, and send-to-oshpark uploads the ZIP (and only
that) to OSH Park's import call. The target is OSHPARK_BASE: fixed in code,
overridable only by NETLOOM_OSHPARK_BASE at server start, never by a request.

  GET  /api/v1/fab/package?file=       {board, zip: "fab/<stem>-fab.zip" | null, quote_url,
                                        fab_choice, oshpark: estimate}
  POST /api/v1/fab/send-to-quote       {file?} -> {revealed, opened}
  POST /api/v1/fab/send-to-oshpark     {file?} -> {url}   (fab choice oshpark only)
"""

import http.client
import json
import math
import os
import subprocess
import sys
import urllib.parse
import uuid

import settings_store
import view_api_v1 as api
from netloomcore import sexpr as ks

DEFAULT_OSHPARK_BASE = "https://oshpark.com"
OSHPARK_BASE = (os.environ.get("NETLOOM_OSHPARK_BASE") or DEFAULT_OSHPARK_BASE).rstrip("/")
OSHPARK_TIMEOUT = 60                        # seconds (tests shorten it)
OSHPARK_PER = 3                             # OSH Park sells boards in sets of 3
OSHPARK_USD_PER_IN2 = {2: 5.0, 4: 10.0}     # per square inch, per set of 3


def launch(argv):
    """Start a desktop helper and return at once (tests replace this)."""
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)


def _package(root, rel):
    """(board rel, absolute ZIP path or None) for a board of the project."""
    rel = rel or api.default_file(root, ".kicad_pcb")
    api.resolve_rel(root, rel, ".kicad_pcb")
    stem = os.path.splitext(os.path.basename(rel))[0]
    zpath = _job_zip(root, rel)
    if not zpath:
        zpath = os.path.join(os.path.realpath(root), "fab", stem + "-fab.zip")
    return rel, (zpath if os.path.isfile(zpath) else None)


def _job_zip(root, rel):
    """ZIP of the newest finished fab-output job (Design menu) for this board, or None."""
    import view_fab
    project = os.path.realpath(root)
    jobs = [j for j in list(view_fab.JOBS.values())
            if j["state"] == "done" and j["project"] == project and j["file"] == rel
            and j["zip_path"] and os.path.isfile(j["zip_path"])]
    return max(jobs, key=lambda j: j["started"])["zip_path"] if jobs else None


def _shown(root, zpath):
    """Name shown to the user: project-relative inside the project, else the file name."""
    base = os.path.realpath(root)
    if os.path.commonpath([base, os.path.realpath(zpath)]) == base:
        return os.path.relpath(zpath, base).replace(os.sep, "/")
    return os.path.basename(zpath)


def _platform():
    """`sys.platform`; a seam so tests can pose as macOS without patching the process-wide `sys`."""
    return sys.platform


def package(root, rel):
    rel, zpath = _package(root, rel)
    choice = settings_store.fab_choice()
    estimate = None                     # only OSH Park needs it; "other" must not depend on the board's content
    if choice == "oshpark":
        try:
            estimate = oshpark_estimate(api.resolve_rel(root, rel, ".kicad_pcb"))
        except (OSError, ValueError, IndexError, AttributeError, TypeError) as exc:
            estimate = {"width_mm": None, "height_mm": None, "area_in2": None, "area_exact_in2": None,
                        "layers": 0, "price": None, "per": OSHPARK_PER,
                        "reason": "the board file could not be read (%s)" % (str(exc) or type(exc).__name__)}
    return {"ok": True, "board": rel,
            "zip": _shown(root, zpath) if zpath else None,
            "quote_url": settings_store.public()["fab_quote_url"],
            "fab_choice": choice,
            "oshpark": estimate}


def send_to_quote(root, body):
    """Reveal the ZIP in Finder, then open the quote page. Only `file` is read from `body`."""
    rel = body.get("file")
    if rel is not None and not isinstance(rel, str):
        raise api.ApiError(400, "bad file")
    if _platform() != "darwin":
        raise api.ApiError(501, "revealing the fab package needs Finder (macOS)")
    rel, zpath = _package(root, rel or None)
    if not zpath:
        raise api.ApiError(409, "no fab package yet: generate it first (run.export-fab)")
    url = settings_store.public()["fab_quote_url"]
    if not url:
        raise api.ApiError(409, "no fab house quote URL set: add it in Settings")
    launch(["open", "-R", zpath])
    launch(["open", url])
    return {"ok": True, "revealed": _shown(root, zpath),
            "opened": url}


# ---- OSH Park ----------------------------------------------------------------- #

def _arc_points(start, mid, end):
    """End points plus the axis extremes the arc passes through (its true bounding box)."""
    (ax, ay), (bx, by), (cx, cy) = start, mid, end
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-9:                                   # straight: no bulge
        return [start, mid, end]
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay)
          + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx)
          + (cx * cx + cy * cy) * (bx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)

    def angle(p):
        return math.atan2(p[1] - uy, p[0] - ux) % math.tau

    a0, am, a1 = angle(start), angle(mid), angle(end)
    ccw = (am - a0) % math.tau <= (a1 - a0) % math.tau   # the mid point lies on the way a0 -> a1
    pts = [start, mid, end]
    for k in range(4):
        ak = k * math.pi / 2
        inside = ((ak - a0) % math.tau <= (a1 - a0) % math.tau) if ccw \
            else ((a0 - ak) % math.tau <= (a0 - a1) % math.tau)
        if inside:
            pts.append((ux + r * math.cos(ak), uy + r * math.sin(ak)))
    return pts


def _outline_box(tree):
    """(x0, y0, x1, y1) mm around everything on Edge.Cuts, or None without an outline."""
    pts = []
    for node in tree[1:]:
        if not (isinstance(node, ks.Node) and node.head.startswith("gr_")
                and ks.value(node, "layer") == "Edge.Cuts"):
            continue

        def xy(key):
            v = ks.values(node, key)
            return (float(v[0]), float(v[1])) if len(v) >= 2 else None

        if node.head == "gr_circle" and xy("center") and xy("end"):
            (cx, cy), (ex, ey) = xy("center"), xy("end")
            r = math.hypot(ex - cx, ey - cy)
            pts += [(cx - r, cy - r), (cx + r, cy + r)]
        elif node.head == "gr_arc" and xy("start") and xy("mid") and xy("end"):
            pts += _arc_points(xy("start"), xy("mid"), xy("end"))
        else:
            pts += [p for p in (xy("start"), xy("end")) if p]
        poly = ks.child(node, "pts")
        for item in (poly[1:] if poly is not None else []):
            if isinstance(item, ks.Node) and item.head == "xy":
                pts.append((float(item[1].text), float(item[2].text)))
    if not pts:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def oshpark_estimate(pcb_path):
    """Price estimate from OSH Park's published prices: bounding box of the outline,
    copper layers, $ per set of 3. `price` is None, with a `reason`, when it cannot be given."""
    with open(pcb_path, encoding="utf-8") as fh:
        tree = ks.parse(fh.read())
    layers = next((n for n in tree[1:] if isinstance(n, ks.Node) and n.head == "layers"), None)
    copper = sum(1 for n in (layers[1:] if layers is not None else [])
                 if isinstance(n, ks.Node) and len(n) > 1 and str(n[1].text).endswith(".Cu"))
    out = {"width_mm": None, "height_mm": None, "area_in2": None, "area_exact_in2": None,
           "layers": copper, "price": None, "per": OSHPARK_PER, "reason": None}
    box = _outline_box(tree)
    if box is None:
        out["reason"] = "the board has no outline (Edge.Cuts), so its area is unknown"
        return out
    w, h = box[2] - box[0], box[3] - box[1]
    area = w * h / 25.4 ** 2
    out.update(width_mm=round(w, 2), height_mm=round(h, 2),
               area_in2=round(area, 2), area_exact_in2=area)
    rate = OSHPARK_USD_PER_IN2.get(copper)
    if rate is None:
        out["reason"] = "OSH Park has no price for %d copper layers (2 or 4 only)" % copper
    else:
        out["price"] = round(area * rate, 2)
    return out


def _multipart(name, filename, data):
    boundary = "netloom" + uuid.uuid4().hex
    safe = filename.replace('"', "").replace("\r", "").replace("\n", "")
    head = ('--%s\r\nContent-Disposition: form-data; name="%s"; filename="%s"\r\n'
            "Content-Type: application/zip\r\n\r\n" % (boundary, name, safe)).encode("utf-8")
    return "multipart/form-data; boundary=" + boundary, head + data + ("\r\n--%s--\r\n" % boundary).encode()


def _message(raw):
    """The `error` / `message` text of an OSH Park JSON answer, else None."""
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if isinstance(data, dict):
        for key in ("error", "message"):
            if isinstance(data.get(key), str) and data[key].strip():
                return data[key].strip()[:300]
    return None


def send_to_oshpark(root, body):
    """Upload the fab ZIP to <OSHPARK_BASE>/import.json; returns {url}. Only `file` is read from `body`."""
    rel = body.get("file")
    if rel is not None and not isinstance(rel, str):
        raise api.ApiError(400, "bad file")
    if settings_store.fab_choice() != "oshpark":
        raise api.ApiError(409, "the fab choice is not OSH Park: pick it in Settings")
    rel, zpath = _package(root, rel or None)
    if not zpath:
        raise api.ApiError(409, "no fab package yet: generate the fab package first (run.export-fab)")
    with open(zpath, "rb") as fh:
        ctype, payload = _multipart("file", os.path.basename(zpath), fh.read())
    target = urllib.parse.urlsplit(OSHPARK_BASE + "/import.json")
    cls = http.client.HTTPSConnection if target.scheme == "https" else http.client.HTTPConnection
    try:
        conn = cls(target.netloc, timeout=OSHPARK_TIMEOUT)
        try:
            conn.request("POST", target.path, body=payload,
                         headers={"Content-Type": ctype, "Accept": "application/json"})
            res = conn.getresponse()
            raw = res.read(1_000_000)
        finally:
            conn.close()
    except TimeoutError:
        raise api.ApiError(504, "OSH Park did not answer within %d seconds" % OSHPARK_TIMEOUT)
    except (OSError, http.client.HTTPException) as exc:
        raise api.ApiError(502, "could not reach OSH Park: %s" % (exc or type(exc).__name__))
    if res.status >= 400:
        raise api.ApiError(502, _message(raw) or "OSH Park answered HTTP %d" % res.status)
    try:
        url = json.loads(raw).get("url")
    except (ValueError, AttributeError):
        raise api.ApiError(502, "OSH Park's answer was unreadable")
    if not (isinstance(url, str) and url.startswith(("http://", "https://"))
            and urllib.parse.urlsplit(url).hostname):
        raise api.ApiError(502, "OSH Park's answer has no project link")
    return {"ok": True, "url": url}
