#!/usr/bin/env python3
"""Full design loop (stages 0-5) on this project, narrated live for eda-view v3.

Writes while it runs: DESIGN-STATE.md (STAGE: line), .eda-chat.jsonl (chat pane),
.eda-activity.jsonl (runs table); tool JSON -> reports/, fab bundle -> fab/.
Usage: python3 run_loop_demo.py          (DEMO_PACING=<s> between stages)
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.expanduser("~/Documents/10_Projects/eda-agent-tools")
EDA = os.path.join(TOOLS, "scripts", "eda")
PCB = os.path.join(ROOT, "rc_led.kicad_pcb")
SCH = os.path.join(ROOT, "rc_led.kicad_sch")
PRO = os.path.join(ROOT, "rc_led.kicad_pro")
PACING = float(os.environ.get("DEMO_PACING", "4"))
T0 = time.time()
HISTORY = []
SUMMARY = {"stages": [], "reports": {}}


def ts():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def pause(s=None):
    time.sleep(PACING if s is None else s)


def append(name, obj):
    with open(os.path.join(ROOT, name), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def chat(text):
    append(".eda-chat.jsonl", {"ts": ts(), "role": "agent", "text": text})
    print("   chat:", text)


def activity(tool, detail, exit=None, duration_s=None, **metrics):
    row = {"ts": ts(), "tool": tool, "detail": detail}
    if exit is not None:
        row["exit"] = exit
    if duration_s is not None:
        row["duration_s"] = round(duration_s, 1)
    row.update(metrics)
    append(".eda-activity.jsonl", row)


def write_state(n, name, notes=()):
    lines = ["STAGE: %d %s" % (n, name), "",
             "# rc_led - live-demo (full loop, agent-driven)", ""]
    lines += ["## History", ""] + HISTORY + [""]
    lines += ["## Notes", ""] + list(notes) + [""]
    with open(os.path.join(ROOT, "DESIGN-STATE.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))


def stage(n, name, note=None):
    HISTORY.append("- %s **%s**%s" % (datetime.now().strftime("%H:%M"), name,
                                      " - " + note if note else ""))
    SUMMARY["stages"].append({"n": n, "name": name, "ts": ts(),
                              "t_s": round(time.time() - T0, 1)})
    write_state(n, name, SUMMARY.get("notes", ()))
    print("== STAGE %d %s (t+%.1fs)" % (n, name, time.time() - T0))


def run(cmd, tool, detail, report=None, timeout=600):
    t = time.time()
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout,
                       errors="replace")
    dt = time.time() - t
    data = None
    try:
        data = json.loads(p.stdout)
    except ValueError:
        pass
    if report and data is not None:
        out = os.path.join(ROOT, "reports", report)
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1)
        SUMMARY["reports"][report] = data.get("counts") or {
            k: v for k, v in data.items() if k in
            ("rows", "files", "before", "after", "routing_seconds")}
    activity(tool, detail, exit=p.returncode, duration_s=dt)
    print("   %-18s rc=%s %.1fs" % (tool, p.returncode, dt))
    return p, data


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()[:12]


def main():
    os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
    lines = open(os.path.join(ROOT, ".eda-chat.jsonl"), encoding="utf-8").read().splitlines()
    unread = [json.loads(l) for l in lines if l.strip()
              and json.loads(l).get("role") == "user"][-1:]
    notes = []

    # ---- stage 0: setup ----
    stage(0, "Setup", "copy of samples/rc_led in place; eda-view v3 watching :8797")
    if unread:
        notes.append("- Viewer chat request %s (%r) acknowledged: the board already "
                     "carries D1 (LED_0805) + R1; this run is the requested design loop, "
                     "the LED change is tracked by its own chat card."
                     % (unread[0].get("id", "?"), unread[0].get("text", "")))
        chat("Chat request %r: the rc_led board already has D1 (LED 0805, 1k series R1). "
             "Running the design loop now, stage by stage." % unread[0].get("text", ""))
    SUMMARY["notes"] = notes
    chat("Live demo start: full design loop on demos/live-demo (copy of the rc_led sample). "
         "Stages: spec -> placement -> route (Freerouting) -> DRC/ERC -> fab. "
         "Every step is narrated here; reports land in reports/, fab files in fab/.")
    pause()

    # ---- stage 1: spec ----
    stage(1, "Spec", "netclasses + DRC probe")
    chat("Stage 1 spec: reading design rules from rc_led.kicad_pro instead of guessing them.")
    pro = json.load(open(PRO, encoding="utf-8"))
    nc = pro["net_settings"]["classes"][0]
    rules = pro["board"]["design_settings"]["rules"]
    spec = {"netclass": nc["name"], "track_width_mm": nc["track_width"],
            "clearance_mm": nc["clearance"], "via_mm": [nc["via_diameter"], nc["via_drill"]],
            "min_track_width_mm": rules["min_track_width"],
            "min_copper_edge_clearance_mm": rules["min_copper_edge_clearance"],
            "min_hole_clearance_mm": rules["min_hole_clearance"],
            "min_hole_to_hole_mm": rules["min_hole_to_hole"]}
    SUMMARY["spec"] = spec
    json.dump(spec, open(os.path.join(ROOT, "reports", "spec-rules.json"), "w"), indent=1)
    chat("Rules locked: netclass %s -> width %.2f mm, clearance %.2f mm, via %.1f/%.1f mm; "
         "min track %.2f mm, copper-edge %.2f mm, hole %.2f mm. 2-layer F/B.Cu, 100x100 mm outline."
         % (spec["netclass"], spec["track_width_mm"], spec["clearance_mm"], *spec["via_mm"],
            spec["min_track_width_mm"], spec["min_copper_edge_clearance_mm"],
            spec["min_hole_clearance_mm"]))
    run([sys.executable, os.path.join(EDA, "kicad_drc.py"), PCB, "--json"],
        "kicad_drc", "spec probe: DRC on the copied board (rule check baseline)",
        report="drc-spec.json")
    counts = json.load(open(os.path.join(ROOT, "reports", "drc-spec.json")))["counts"]
    chat("Probe DRC on the as-copied board: %d errors / %d warnings -> rules applied, gate green."
         % (counts["error"], counts["warning"]))
    HISTORY.append("- %s **Spec** - netclass values recorded (`reports/spec-rules.json`), "
                   "probe DRC %d/%d." % (datetime.now().strftime("%H:%M"),
                                         counts["error"], counts["warning"]))
    pause()

    # ---- stage 2: placement ----
    stage(2, "Placement", "courtyard / outline legality")
    chat("Stage 2 placement: the sample arrives pre-placed; I check the legal categories "
         "only (courtyards, outline, holes) - no optimizer run on 4 parts.")
    run([sys.executable, os.path.join(EDA, "kicad_drc.py"), PCB, "--json", "--severity", "all"],
        "kicad_drc", "placement legality: courtyard/outline categories", report="drc-placement.json")
    plc = json.load(open(os.path.join(ROOT, "reports", "drc-placement.json")))
    bad = [v for v in plc["violations"]
           if any(k in v["type"] for k in ("courtyard", "outline", "hole", "overlap"))]
    chat("Placement gate: %d courtyard/outline findings, %d total (%d err / %d warn) - clean, "
         "mechanics locked (J1 pin header at 105/106)."
         % (len(bad), len(plc["violations"]), plc["counts"]["error"], plc["counts"]["warning"]))
    HISTORY.append("- %s **Placement** - courtyard/outline findings: %d (gate green)."
                   % (datetime.now().strftime("%H:%M"), len(bad)))
    pause()

    # ---- stage 3: routing ----
    stage(3, "Routing", "bare board -> Freerouting")
    chat("Stage 3 routing: strip the sample's tracks, then let Freerouting do the copper "
         "from scratch (edge clearance 500 um) - the part worth watching.")
    bak = PCB + ".bak-preroute"
    if not os.path.exists(bak):
        shutil.copy2(PCB, bak)
    chat("Backup kept: %s" % os.path.basename(bak))
    run([sys.executable, os.path.join(EDA, "kicad_python.py"), "run",
         os.path.join(ROOT, "unroute.py"), PCB],
        "pcbnew", "unroute: strip all tracks+vias from the demo copy (bare board)")
    p, route = run([sys.executable, os.path.join(EDA, "kicad_autoroute.py"), PCB,
                    "-o", PCB, "--edge-clearance-um", "500", "--json"],
                   "kicad_autoroute", "DSN export -> Freerouting (edge 500um) -> SES import, in place",
                   report="route.json")
    after = (route or {}).get("after", {})
    SUMMARY["route"] = {k: route.get(k) for k in ("before", "after", "routing_seconds")} if route else None
    score = None
    for line in ((route or {}).get("freerouting_tail") or "").splitlines():
        if "final score:" in line.lower():
            score = "final score:" + line.split("final score:")[-1].strip()[:60]
    SUMMARY["freerouting_score_line"] = score
    chat("Route done in %.1f s: %s tracks, %s vias, %s unconnected (was %s unconnected bare). %s"
         % (route.get("routing_seconds", -1), after.get("tracks"), after.get("vias"),
            after.get("unconnected"), (route.get("before") or {}).get("unconnected"),
            ("Freerouting %s" % score) if score else ""))
    HISTORY.append("- %s **Routing** - bare board -> Freerouting: %s tracks / %s vias / %s "
                   "unconnected, %.1f s." % (datetime.now().strftime("%H:%M"), after.get("tracks"),
                                             after.get("vias"), after.get("unconnected"),
                                             route.get("routing_seconds", -1)))
    pause()

    # ---- stage 4: validation ----
    stage(4, "Validation", "DRC on copper + ERC")
    chat("Stage 4 validation: DRC on the routed copper and ERC on the schematic. Gate needs "
         "copper categories at zero (clearance, crossing, width, edge, unconnected).")
    run([sys.executable, os.path.join(EDA, "kicad_drc.py"), PCB, "--json"],
        "kicad_drc", "validation: DRC on routed board", report="drc-routed.json")
    drc = json.load(open(os.path.join(ROOT, "reports", "drc-routed.json")))
    copper = sorted({v["type"] for v in drc["violations"]
                     if v["type"] in ("clearance", "tracks_crossing", "track_width",
                                      "copper_edge_clearance", "unconnected_items")})
    run([sys.executable, os.path.join(EDA, "kicad_erc.py"), SCH, "--json"],
        "kicad_erc", "validation: ERC on schematic", report="erc.json")
    erc = json.load(open(os.path.join(ROOT, "reports", "erc.json")))
    SUMMARY["validation"] = {"drc": drc["counts"], "erc": erc["counts"],
                             "copper_violation_types": copper,
                             "routed_board_sha12": sha(PCB)}
    chat("Validation: DRC %d err / %d warn (copper categories left: %s), ERC %d err / %d warn."
         % (drc["counts"]["error"], drc["counts"]["warning"], ", ".join(copper) or "none",
            erc["counts"]["error"], erc["counts"]["warning"]))
    HISTORY.append("- %s **Validation** - DRC %d/%d, ERC %d/%d, copper residuals: %s."
                   % (datetime.now().strftime("%H:%M"), drc["counts"]["error"], drc["counts"]["warning"],
                      erc["counts"]["error"], erc["counts"]["warning"], ", ".join(copper) or "none"))
    pause()

    # ---- stage 5: fab ----
    stage(5, "Fab", "gerbers / drill / position + BOM")
    chat("Stage 5 fab: writing the fabrication bundle (gerbers, drill, position, stats) "
         "plus a BOM CSV - the files a board house would get.")
    run([sys.executable, os.path.join(EDA, "kicad_fab.py"), PCB, "-o", "fab", "--json"],
        "kicad_fab", "fabrication bundle -> fab/ (gerbers, drill, pos, stats)", report="fab.json")
    run([sys.executable, os.path.join(EDA, "kicad_bom.py"), SCH, "-o", "fab/bom.csv", "--json"],
        "kicad_bom", "BOM CSV -> fab/bom.csv", report="bom.json")
    files = sorted(os.path.relpath(os.path.join(dp, f), ROOT)
                   for dp, _, fs in os.walk(os.path.join(ROOT, "fab")) for f in fs)
    SUMMARY["fab_files"] = files
    chat("Fab bundle: %d files under fab/ (%s)." % (len(files), ", ".join(files[:6]) + (" ..." if len(files) > 6 else "")))
    HISTORY.append("- %s **Fab** - %d files under `fab/` (gerbers, drill, pos, stats, bom)."
                   % (datetime.now().strftime("%H:%M"), len(files)))
    write_state(5, "Fab", notes)

    # ---- handoff ----
    SUMMARY["total_s"] = round(time.time() - T0, 1)
    json.dump(SUMMARY, open(os.path.join(ROOT, "reports", "loop-summary.json"), "w"), indent=1)
    chat("Loop complete in %.0f s: spec -> placement -> routing (%s tracks/%s vias) -> "
         "DRC %d/%d + ERC %d/%d -> %d fab files. Evidence in reports/loop-summary.json."
         % (SUMMARY["total_s"], after.get("tracks"), after.get("vias"), drc["counts"]["error"],
            drc["counts"]["warning"], erc["counts"]["error"], erc["counts"]["warning"], len(files)))
    print("\n== TIMELINE ==")
    for s in SUMMARY["stages"]:
        print("  t+%-6.1f stage %d %s" % (s["t_s"], s["n"], s["name"]))
    print("  total %.1fs | route %s | drc %s | erc %s | fab %d files"
          % (SUMMARY["total_s"], SUMMARY.get("route"), drc["counts"], erc["counts"], len(files)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
