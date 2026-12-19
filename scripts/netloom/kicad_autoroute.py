#!/usr/bin/env python3
"""kicad_autoroute - route a KiCad board with Freerouting (headless, no GUI).

Usage:
  kicad_autoroute.py BOARD.kicad_pcb [-o ROUTED.kicad_pcb] [--preset NAME]
                    [--layers F.Cu,B.Cu] [--rules FILE.rules]
                    [--passes N] [--threads N] [--allow-neckdown]
                    [--edge-clearance-um UM] [--timeout S] [--json]
  kicad_autoroute.py --list-presets        the preset table as JSON, no routing

Pipeline: BOARD -> Specctra DSN (KiCad's bundled pcbnew) -> freerouting-cli
(JAR wrapper with bundled JRE 25; the 2.5.0 native CLI binary has a GraalVM serialization crash) -> SES -> routed board (pcbnew import). The routed
board goes to scratch (deleted after the call unless NETLOOM_KEEP=1) - pass -o to
keep it. -o may equal the input path to route the board in place.

Presets (PRESETS below is the one table; --passes wins over a preset's passes):
  1-layer             one copper layer, no vias, 30 passes
  fast-2-layer        two layers, 5 passes: a quick first look
  balanced-2-layer    two layers, 20 passes
  multilayer-planes   every copper layer, cheap vias down to the planes, 30 passes
  aggressive-reroute  every copper layer, 100 passes, cheap rip-up and vias
A preset (or --layers) is handed to Freerouting as a generated rules file:
via costs, rip-up costs and one layer_rule per copper layer (active on / off).
The router puts no new copper on a layer that is switched off; with a single
active layer vias are off too. --layers overrides the preset's layers and
cannot be combined with --rules (your file would decide the layers).

While Freerouting runs its output is passed on line by line on stderr; stdout
carries only the --json report. On SIGTERM / SIGINT the router is stopped and,
if it left a session file, that partial result is imported and reported
("stopped": true, "partial": true); otherwise the script exits 1 and writes
no board.

Exit codes: 0 fully routed | 5 connections left unconnected (DRC-family rc)
            | 1 tool error | 2 usage | 3 timeout | 4 missing dependency
            (freerouting-cli: NETLOOM_FREEROUTING or the ~/bin/freerouting/freerouting wrapper)

--json prints:
  {"board": "...", "routed_board": "...",
   "before": {"tracks": N, "vias": N, "unconnected": N, "unconnected_nets": ["GND"]},
   "after": {"tracks": N, "vias": N, "unconnected": N, "unconnected_nets": []},
   "routing_seconds": 12.3, "freerouting_tail": "...",
   "preset": "balanced-2-layer" | null, "layers": ["F.Cu", "B.Cu"]}
unconnected_nets name the nets that still have unconnected items (KiCad's connectivity,
the count DRC reports); [] when everything is connected.

Copper already on the board (a partly routed board):
  * KiCad writes DSN wire coordinates rounded to whole micrometres, but pad centres can
    lie on half micrometres (rc_led's D1: x = 110062.5). Freerouting counts a wire as
    connected to a pad only when it passes through the pad centre, so such pads looked
    unconnected: it saw 2 unrouted connections on the fully routed rc_led (KiCad: 0) and
    3 with one GND track deleted (KiCad: 2), closed nothing and added copper.
    snap_wires() moves wire ends within 1 um of a pad centre of their net onto it and
    marks the existing wires "fix" so the router keeps them.
  * The cause that remained with real Freerouting 2.5: it also counts wires as connected only
    end to end. A wire ending on the inside of another wire (T-junction: rc_led's R1 on
    the +3V3 track, D1 on the GND track) is not connected to it, which is what the 2 (fully
    routed) and 3 (one GND track deleted) unrouted connections were. snap_wires() splits
    the other wire at such an end, so the ends meet.
  * Also in Freerouting 2.5: the corner of a multi-point wire is not a place where other wires
    connect, and the router cannot route from the end of existing copper. snap_wires() writes
    every segment as a wire of its own. With that, the fully routed rc_led shows no unrouted
    connection; with one GND track deleted the router still leaves the GND connections to
    the run below, which routes the open net from scratch.
  * Whatever else keeps the router from taking a net's copper as connected: when it adds
    nothing although KiCad sees open connections, the run is repeated once with the
    existing wires and vias of the open nets left out of the DSN (drop_net_copper); the
    board's own copper is still kept and the session adds the missing connections.
  * pcbnew's ImportSpecctraSES replaces every track and via of the board with the
    session's. The import step gives the board's own copper back unchanged and adds only
    the session copper that is not already there. (Its comparison keys must hold plain
    coordinates: GetStart() / GetEnd() reference the track itself, which the import deletes;
    through that dangling reference session copper was dropped as "already there", and the
    net the router had routed stayed open in KiCad's count.)
"""

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common

EXPORT = r'''
import json
import sys

import pcbnew

def id_of(pad):
    return pad.m_Uuid.AsString()


def open_nets(board):
    """Names of the nets whose pads are not all connected to each other."""
    conn = board.GetConnectivity()
    pads = {}
    for p in board.GetPads():
        pads.setdefault(p.GetNetname(), []).append(p)
    out = []
    for name, group in pads.items():
        if name and len(group) > 1:
            reach = {id_of(i) for i in conn.GetConnectedItems(group[0]) if isinstance(i, pcbnew.PAD)}
            if any(id_of(p) not in reach for p in group):
                out.append(name)
    return sorted(out)


board = pcbnew.LoadBoard(sys.argv[1])
dsn = sys.argv[2]
tracks = list(board.GetTracks())
vias = [t for t in tracks if isinstance(t, pcbnew.PCB_VIA)]
board.BuildConnectivity()
conn = board.GetConnectivity()
unconnected = conn.GetUnconnectedCount(False)
ok = pcbnew.ExportSpecctraDSN(board, dsn)
try:
    copper = [board.GetLayerName(l) for l in board.GetEnabledLayers().CuStack()]
except Exception:
    n = board.GetCopperLayerCount()
    copper = ["F.Cu"] + ["In%d.Cu" % i for i in range(1, n - 1)] + ["B.Cu"][:n - 1 or 0]
print(json.dumps({
    "export_ok": bool(ok),
    "tracks": len(tracks) - len(vias),
    "vias": len(vias),
    "unconnected": int(unconnected),
    "copper_layers": [str(c) for c in copper],
    "pads": [[p.GetNetname(), p.GetPosition().x / 1e3, -p.GetPosition().y / 1e3]
             for f in board.GetFootprints() for p in f.Pads()],
    "unconnected_nets": open_nets(board),
}))
'''

IMPORT = r'''
import json
import sys

import pcbnew

TOL = 1000          # nm: the session is written at 0.1 um, the board at 1 nm


def id_of(pad):
    return pad.m_Uuid.AsString()


def open_nets(board):
    """Names of the nets whose pads are not all connected to each other."""
    conn = board.GetConnectivity()
    pads = {}
    for p in board.GetPads():
        pads.setdefault(p.GetNetname(), []).append(p)
    out = []
    for name, group in pads.items():
        if name and len(group) > 1:
            reach = {id_of(i) for i in conn.GetConnectedItems(group[0]) if isinstance(i, pcbnew.PAD)}
            if any(id_of(p) not in reach for p in group):
                out.append(name)
    return sorted(out)


def key(t):
    via = isinstance(t, pcbnew.PCB_VIA)
    # plain (x, y) copies: GetStart() / GetEnd() may hand out a reference into the track,
    # which dangles once ImportSpecctraSES has deleted the board's own tracks
    ends = [(t.GetStart().x, t.GetStart().y)]
    if not via:
        ends.append((t.GetEnd().x, t.GetEnd().y))
    return via, t.GetNetname(), "" if via else t.GetLayerName(), ends


def close(p, q):
    return abs(p[0] - q[0]) <= TOL and abs(p[1] - q[1]) <= TOL


def same(a, b):
    if a[:3] != b[:3]:
        return False
    if close(a[3][0], b[3][0]) and close(a[3][-1], b[3][-1]):
        return True
    return close(a[3][0], b[3][-1]) and close(a[3][-1], b[3][0])


board = pcbnew.LoadBoard(sys.argv[1])
ses = sys.argv[2]
out = sys.argv[3]
mine = [(key(t), t.Clone()) for t in board.GetTracks()]
ok = pcbnew.ImportSpecctraSES(board, ses)
# ImportSpecctraSES replaced every track and via with the session's: give the board's own
# copper back unchanged and keep only the session copper that is not already there.
dropped = [t for t in board.GetTracks() if any(same(key(t), k) for k, _c in mine)]
for t in dropped:                       # `dropped` keeps them alive until the save
    board.Remove(t)
for _k, c in mine:
    c.thisown = False
    board.Add(pcbnew.Cast_to_BOARD_ITEM(c))
pcbnew.SaveBoard(out, board)
tracks = list(board.GetTracks())
vias = [t for t in tracks if isinstance(t, pcbnew.PCB_VIA)]
board.BuildConnectivity()
conn = board.GetConnectivity()
unconnected = conn.GetUnconnectedCount(False)
print(json.dumps({
    "import_ok": bool(ok),
    "tracks": len(tracks) - len(vias),
    "vias": len(vias),
    "unconnected": int(unconnected),
    "unconnected_nets": open_nets(board),
}))
'''


# The one preset table: what each name means for Freerouting.
#   layers     how many copper layers it uses by default ("all" = every one)
#   max_layers the most it can use (None = no limit)
#   passes     -mp, the autorouting passes
#   via_costs / plane_via_costs / start_ripup_costs   (autoroute_settings ...)
PRESETS = {
    "1-layer": {"label": "1-layer", "layers": 1, "max_layers": 1, "passes": 30,
                "via_costs": 50, "plane_via_costs": 5, "start_ripup_costs": 100},
    "fast-2-layer": {"label": "Fast 2-layer", "layers": 2, "max_layers": 2, "passes": 5,
                     "via_costs": 50, "plane_via_costs": 5, "start_ripup_costs": 100},
    "balanced-2-layer": {"label": "Balanced 2-layer", "layers": 2, "max_layers": 2, "passes": 20,
                         "via_costs": 50, "plane_via_costs": 5, "start_ripup_costs": 100},
    "multilayer-planes": {"label": "Multilayer with planes", "layers": "all", "max_layers": None,
                          "passes": 30, "via_costs": 30, "plane_via_costs": 1,
                          "start_ripup_costs": 100},
    "aggressive-reroute": {"label": "Aggressive reroute", "layers": "all", "max_layers": None,
                           "passes": 100, "via_costs": 20, "plane_via_costs": 5,
                           "start_ripup_costs": 30},
}
DEFAULT_COSTS = {"via_costs": 50, "plane_via_costs": 5, "start_ripup_costs": 100}


def default_layers(preset, copper):
    """The layers a preset routes on for a board with these copper layers."""
    want = PRESETS[preset]["layers"]
    if want == "all" or want >= len(copper):
        return list(copper)
    return [copper[0]] if want == 1 else [copper[0], copper[-1]]


def check_layers(preset, layers, copper):
    """Reason a layer choice cannot be routed, or None."""
    if not layers:
        return "give at least one copper layer"
    if len(set(layers)) != len(layers):
        return "a layer is named twice"
    unknown = [n for n in layers if n not in copper]
    if unknown:
        return "the board has no copper layer %s (it has: %s)" % (", ".join(unknown), ", ".join(copper))
    limit = PRESETS[preset]["max_layers"] if preset else None
    if limit is not None and len(layers) > limit:
        return "preset %s routes on %d layer%s, not %d" % (preset, limit, "" if limit == 1 else "s",
                                                           len(layers))
    return None


def rules_text(design, layers, copper, costs):
    """The Freerouting rules file that switches layers on / off and sets the costs."""
    out = ["(rules PCB %s" % design, "  (autoroute_settings", "    (fanout off)",
           "    (autoroute on)", "    (postroute on)",
           "    (vias %s)" % ("on" if len(layers) > 1 else "off"),
           "    (via_costs %d)" % costs["via_costs"],
           "    (plane_via_costs %d)" % costs["plane_via_costs"],
           "    (start_ripup_costs %d)" % costs["start_ripup_costs"]]
    for i, name in enumerate(copper):
        out += ["    (layer_rule %s" % name,
                "      (active %s)" % ("on" if name in layers else "off"),
                "      (preferred_direction %s)" % ("horizontal" if i % 2 == 0 else "vertical"),
                "      (preferred_direction_trace_costs 1.0)",
                "      (against_preferred_direction_trace_costs 2.5)", "    )"]
    return "\n".join(out + ["  )", ")"]) + "\n"


class _Stop(Exception):
    """SIGTERM / SIGINT arrived while the router ran."""


def _route(cmd, timeout):
    """Run Freerouting, passing its lines on as they appear -> (rc, text, stopped)."""
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, errors="replace",
                                start_new_session=True)
    except FileNotFoundError:
        common.error("tool_missing", "binary not found: %s" % cmd[0])
    except OSError as exc:
        common.error("tool_error", "failed to run %s: %s" % (cmd[0], exc))
    lines, state = [], {"stopped": False, "timeout": False}

    def kill(sig=signal.SIGTERM):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    def on_signal(_signum, _frame):
        state["stopped"] = True
        kill()

    def pump():
        for line in proc.stdout:
            lines.append(line)
            sys.stderr.write(line)
            sys.stderr.flush()

    old = {}
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            old[sig] = signal.signal(sig, on_signal)
        except ValueError:                      # not the main thread
            pass
    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    deadline = time.time() + timeout
    try:
        while proc.poll() is None:
            if time.time() > deadline and not state["timeout"]:
                state["timeout"] = True
                kill()
            if (state["stopped"] or state["timeout"]) and time.time() > deadline + 5:
                kill(signal.SIGKILL)
            if state["stopped"] and "kill_at" not in state:
                state["kill_at"] = time.time() + 5
            if state.get("kill_at") and time.time() > state["kill_at"]:
                kill(signal.SIGKILL)
            time.sleep(0.05)
    finally:
        kill(signal.SIGKILL)                    # nothing of the router's group stays behind
        reader.join(timeout=2)
        for sig, handler in old.items():
            signal.signal(sig, handler)
    text = "".join(lines)
    if state["timeout"] and not state["stopped"]:
        common.error("timeout", "timed out after %ss: %s" % (timeout, " ".join(cmd)),
                     stderr_tail=common.tail(text) or None)
    return proc.returncode, text, state["stopped"]


def _json_line(text):
    """The last stdout line that is a JSON object; pcbnew may print warnings around it."""
    for line in reversed((text or "").splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                return obj
    return None


def _run_json(interp, snippet, args, what, timeout=120):
    proc = common.run_in(interp, snippet, args=args, timeout=timeout)
    err = proc.stderr or ""
    report = _json_line(proc.stdout)
    if report is not None:
        # The report is complete; noise from pcbnew (SWIG leak warnings, wx
        # asserts, a non-zero exit while tearing down) does not undo it.
        return report
    if proc.returncode != 0:
        if "ModuleNotFoundError" in err or "ImportError" in err:
            common.error("tool_missing", "pcbnew not available under %s" % interp,
                         stderr_tail=common.tail(err))
        first = next((l.strip() for l in reversed(err.splitlines())
                      if l.strip() and "assert" not in l.lower()), "")
        common.error("tool_error", "%s failed: %s" % (what, first or "unknown error"),
                     stderr_tail=common.tail(err))
    common.error("tool_error", "%s produced no JSON" % what,
                 stderr_tail=common.tail((proc.stdout or "") + "\n" + err))


def _num(v):
    return "%d" % v if v == int(v) else ("%.3f" % v).rstrip("0")


_NET = r'("[^"]*"|[^\s)]+)'          # a net name; KiCad quotes names such as "Net-(D1-A)"


def _split_at_tees(wires):
    """Insert every wire end that lies on the inside of another wire of the same layer and
    net into that wire as a corner. wires: [[prefix, [(x, y)...], net]], changed in place."""
    ends = {}
    for prefix, pts, net in wires:
        ends.setdefault((prefix.split()[0], net), []).extend([pts[0], pts[-1]])
    for prefix, pts, net in wires:
        out = [pts[0]]
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            dx, dy = x2 - x1, y2 - y1
            length2 = dx * dx + dy * dy
            hits = []
            for x, y in ends[(prefix.split()[0], net)]:
                t = ((x - x1) * dx + (y - y1) * dy) / length2 if length2 else 0.0
                if length2 and 0 < t < 1 and abs((x - x1) * dy - (y - y1) * dx) ** 2 < length2 \
                        and (x, y) not in ((x1, y1), (x2, y2)):
                    hits.append((t, (x, y)))
            out += [p for _t, p in sorted(set(hits))]
            out.append((x2, y2))
        pts[:] = out


def snap_wires(dsn_text, pads):
    """DSN text with existing wires and vias made connected for the router and kept ("fix").

    pads: [[net, x_um, y_um]] in DSN coordinates. A wire corner or via position within
    1 um of a pad centre of the same net moves onto the centre, and a wire that ends on the
    inside of another wire of its net (a T-junction) splits that wire there: Freerouting
    counts wires as connected only end to end (see the module doc)."""
    centres = {}
    for net, x, y in pads:
        centres.setdefault(net, []).append((x, y))

    def snap(net, x, y):
        for cx, cy in centres.get(net.strip('"'), ()):
            if abs(cx - x) < 1.0 and abs(cy - y) < 1.0:
                return cx, cy
        return x, y

    wires = []

    def collect(m):
        nums = [float(n) for n in m.group(2).split()]
        wires.append([m.group(1), [snap(m.group(3), nums[i], nums[i + 1])
                                   for i in range(0, len(nums), 2)], m.group(3)])
        return "\0%d\0" % (len(wires) - 1)

    def via(m):
        x, y = snap(m.group(4), float(m.group(2)), float(m.group(3)))
        return "%s %s %s)(net %s)(type fix)" % (m.group(1), _num(x), _num(y), m.group(4))

    text = re.sub(r"\(wire \(path (\S+ [\d.]+)\s+([^)]*)\)\(net " + _NET + r"\)\(type route\)\)",
                  collect, dsn_text)
    _split_at_tees(wires)
    def segments(m):
        prefix, pts, net = wires[int(m.group(1))]
        return "\n    ".join("(wire (path %s  %s %s  %s %s)(net %s)(type fix))" % (
            prefix, _num(a[0]), _num(a[1]), _num(b[0]), _num(b[1]), net)
            for a, b in zip(pts, pts[1:]))

    text = re.sub(r"\0(\d+)\0", segments, text)
    return re.sub(r"(\(via \S+) ([-\d.]+) ([-\d.]+)\)\(net " + _NET + r"\)\(type route\)", via, text)


def drop_net_copper(dsn_text, nets):
    """DSN text without the existing wires and vias of these nets (they stay as pads).

    The fallback when the router does not see a net's existing copper as connected, whatever
    the reason: it routes the net from scratch, and the board's own copper is kept anyway."""
    names = set(nets)

    def gone(m):
        return "" if m.group(1).strip('"') in names else m.group(0)

    text = re.sub(r"[ \t]*\(wire \(path [^)]*\)\(net " + _NET + r"\)\(type fix\)\)[ \t]*\n?", gone,
                  dsn_text)
    return re.sub(r"[ \t]*\(via \S+ [-\d.]+ [-\d.]+\)\(net " + _NET + r"\)\(type fix\)[ \t]*\n?",
                  gone, text)


def export_dsn(interp, pcb, dsn):
    """Write the board's DSN for the router -> KiCad's report of the board before routing."""
    before = _run_json(interp, EXPORT, [pcb, dsn], "DSN export")
    pads = before.pop("pads", [])
    if before.get("export_ok"):
        with open(dsn, encoding="utf-8") as fh:
            text = fh.read()
        with open(dsn, "w", encoding="utf-8") as fh:
            fh.write(snap_wires(text, pads))
    return before


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pcb", nargs="?", help="path to .kicad_pcb")
    ap.add_argument("-o", "--output",
                    help="routed board path (default: scratch, deleted; "
                         "may equal the input path for in-place routing)")
    ap.add_argument("--preset", help="one of: %s" % ", ".join(PRESETS))
    ap.add_argument("--layers", help="copper layers to route on, comma-separated "
                                     "(default: the preset's)")
    ap.add_argument("--list-presets", action="store_true",
                    help="print the preset table as JSON and exit")
    ap.add_argument("--rules", help="freerouting .rules file (optional)")
    ap.add_argument("--passes", type=int, help="max autorouting passes (-mp)")
    ap.add_argument("--threads", type=int, default=1,
                    help="route-optimizer threads (-mt; default 1 - upstream flags "
                         "multi-threaded optimization as violation-prone)")
    ap.add_argument("--allow-neckdown", action="store_true",
                    help="allow automatic trace neckdown below the netclass width "
                         "(default: off - full width for DRC-clean output)")
    ap.add_argument("--edge-clearance-um", type=int,
                    help="copper-to-edge clearance in um (KiCad DSN export omits it; "
                         "Freerouting default: 250)")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--json", action="store_true", help="print JSON report on stdout")
    ap.add_argument("--freerouting", dest="freerouting",
                    help="freerouting-cli path (or set NETLOOM_FREEROUTING)")
    ap.add_argument("--kicad-python", dest="kicad_python")
    a = ap.parse_args(argv)
    common.set_json(a.json)
    if a.list_presets:
        print(json.dumps(PRESETS, indent=2))
        return common.EXIT_OK
    if not a.pcb:
        common.error("usage", "give a .kicad_pcb to route")
    if a.preset is not None and a.preset not in PRESETS:
        common.error("usage", "unknown preset %s; the presets are: %s"
                     % (a.preset, ", ".join(PRESETS)))
    layers = [n.strip() for n in a.layers.split(",") if n.strip()] if a.layers is not None else None
    if layers is not None and a.rules:
        common.error("usage", "--layers cannot be combined with --rules: the rules file "
                              "decides the layers")

    pcb = common.resolve_input(a.pcb, ".kicad_pcb")
    fr = common.find_tool("freerouting-cli", a.freerouting, env="NETLOOM_FREEROUTING",
                          fallbacks=("~/bin/freerouting/freerouting",
                         "~/bin/freerouting/freerouting-cli"),
                          hint="install the Freerouting CLI wrapper or set NETLOOM_FREEROUTING")
    interp = common.kicad_python(a.kicad_python)
    scratch = common.scratch("kicad-autoroute")
    try:
        base = os.path.splitext(os.path.basename(pcb))[0]
        dsn = os.path.join(scratch, base + ".dsn")
        ses = os.path.join(scratch, base + ".ses")
        out = (os.path.abspath(os.path.expanduser(a.output)) if a.output
               else os.path.join(scratch, base + "-routed.kicad_pcb"))

        before = export_dsn(interp, pcb, dsn)
        if not before.get("export_ok"):
            common.error("tool_error", "ExportSpecctraDSN failed")
        copper = before.pop("copper_layers", None) or ["F.Cu", "B.Cu"]
        used = list(copper)
        rules = os.path.abspath(os.path.expanduser(a.rules)) if a.rules else None
        if a.preset or layers is not None:
            used = layers if layers is not None else default_layers(a.preset, copper)
            why = check_layers(a.preset, used, copper)
            if why:
                common.error("usage", why)
            used = [n for n in copper if n in used]          # board order
            if not rules:
                rules = os.path.join(scratch, base + ".rules")
                with open(rules, "w", encoding="utf-8") as fh:
                    fh.write(rules_text(base, used, copper,
                                        PRESETS[a.preset] if a.preset else DEFAULT_COSTS))
        passes = a.passes if a.passes is not None else (PRESETS[a.preset]["passes"]
                                                        if a.preset else None)

        cmd = [fr, "-de", dsn, "-do", ses, "--gui.enabled=false",
               "--router.automatic_neckdown=%s"
               % ("true" if a.allow_neckdown else "false")]
        if a.edge_clearance_um is not None:
            cmd.append("--router.copperToEdgeClearanceUm=%d" % a.edge_clearance_um)
        if rules:
            cmd += ["-dr", rules]
        if passes is not None:
            cmd += ["-mp", str(passes)]
        if a.threads is not None:
            cmd += ["-mt", str(a.threads)]
        t0 = time.time()
        rc, text, stopped = _route(cmd, a.timeout)
        seconds = round(time.time() - t0, 1)
        tail = common.tail(text)
        base_report = {"board": pcb, "preset": a.preset, "layers": used,
                       "before": before, "routing_seconds": seconds,
                       "freerouting_tail": tail}
        if stopped and not os.path.isfile(ses):
            payload = dict(base_report, stopped=True, partial=False,
                           error={"code": "stopped",
                                  "message": "stopped; the router left no partial result"})
            common.emit(payload, a.json, "stopped; the router left no partial result")
            return common.EXIT_TOOL_ERROR
        if not stopped:
            if rc != 0:
                common.error("tool_error", "freerouting failed (rc=%d)" % rc,
                             stderr_tail=tail)
            if not os.path.isfile(ses):
                common.error("tool_error", "freerouting produced no .ses", stderr_tail=tail)

        after = _run_json(interp, IMPORT, [pcb, ses, out], "SES import")
        if not after.get("import_ok"):
            common.error("tool_error", "ImportSpecctraSES failed")
        open_before = before.get("unconnected_nets") or []
        if not stopped and after["unconnected"] and open_before:
            # KiCad still sees open connections after the run, whether or not the router
            # added copper (it may add a via or a stub and still not take the existing copper
            # of a net as connected). Route the nets that stay open from scratch; the board's
            # own copper is kept by the import and the session adds to it. The better of
            # the two results is kept.
            again = after.get("unconnected_nets") or open_before
            with open(dsn, encoding="utf-8") as fh:
                text = fh.read()
            with open(dsn, "w", encoding="utf-8") as fh:
                fh.write(drop_net_copper(text, again))
            first_ses = ses + ".first"
            if os.path.isfile(ses):
                os.replace(ses, first_ses)
            rc, text2, stopped = _route(cmd, a.timeout)
            seconds = round(time.time() - t0, 1)
            if os.path.isfile(ses):
                retry = _run_json(interp, IMPORT, [pcb, ses, out], "SES import")
                if retry.get("import_ok") and retry["unconnected"] <= after["unconnected"]:
                    after = retry
                    tail = common.tail(text2) or tail
                elif os.path.isfile(first_ses):
                    os.replace(first_ses, ses)
                    after = _run_json(interp, IMPORT, [pcb, ses, out], "SES import")
            elif os.path.isfile(first_ses):
                os.replace(first_ses, ses)

        payload = {"board": pcb, "routed_board": out, "before": before,
                   "after": after, "routing_seconds": seconds,
                   "freerouting_tail": tail, "preset": a.preset, "layers": used}
        if stopped:
            payload.update(stopped=True, partial=True)
        common.emit(payload, a.json,
                    "%s in %ss: %d unconnected before, %d after "
                    "(%d tracks, %d vias) -> %s"
                    % ("stopped, partial result" if stopped else "routed", seconds,
                       before["unconnected"], after["unconnected"],
                       after["tracks"], after["vias"], out))
        return (common.EXIT_VIOLATIONS if after["unconnected"] else common.EXIT_OK)
    finally:
        common.cleanup(scratch)


if __name__ == "__main__":
    sys.exit(main())
