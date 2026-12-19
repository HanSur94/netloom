#!/usr/bin/env python3
"""assert checks for G3c sim probe markers (netlist -> schematic pin mapping)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
              "..", "scripts", "netloom"))
import netloom as ev  # noqa: E402

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SCH = os.path.join(ROOT, "samples", "rc_led", "rc_led.kicad_sch")

XML = """<?xml version="1.0" encoding="utf-8"?>
<export version="E">
  <nets>
    <net code="1" name="/LED_A" class="Default">
      <node ref="D1" pin="2" pinfunction="A" pintype="passive"/>
      <node ref="R1" pin="2" pintype="passive"/>
    </net>
    <net code="2" name="GND" class="Default">
      <node ref="D1" pin="1" pintype="passive"/>
      <node ref="ZZ9" pin="7" pintype="passive"/>
    </net>
    <net code="3" name="Net-(C1-Pad1)" class="Default">
      <node ref="C1" pin="1" pintype="passive"/>
    </net>
  </nets>
</export>
"""


def main():
    # name normalization: drop the sheet-path '/' so sim nodes match nets
    assert ev.norm_net("/LED_A") == "LED_A"
    assert ev.norm_net("LED_A") == "LED_A"
    assert ev.norm_net(" /x ") == "x"
    assert ev.norm_net("") == ""

    # waveform series name -> probed node
    assert ev.probe_node("V(out)") == "out"
    assert ev.probe_node("V(/LED_A)") == "/LED_A"
    assert ev.probe_node("I(R1)") == "R1"
    assert ev.probe_node("out") == "out"

    pos = {"D1": (73.66, 59.69), "R1": (71.12, 55.88), "C1": (66.04, 55.88)}
    m = ev.netlist_pin_map(XML, pos)

    # every net key is normalized (leading '/' gone)
    assert set(m) == {"LED_A", "GND", "Net-(C1-Pad1)"}

    # net -> pins of connected components, each carrying its symbol coordinate
    assert m["LED_A"] == [
        {"ref": "D1", "pin": "2", "x": 73.66, "y": 59.69},
        {"ref": "R1", "pin": "2", "x": 71.12, "y": 55.88},
    ]
    # pins whose component has no known position are dropped (ZZ9 unknown)
    assert m["GND"] == [{"ref": "D1", "pin": "1", "x": 73.66, "y": 59.69}]
    assert m["Net-(C1-Pad1)"] == [{"ref": "C1", "pin": "1", "x": 66.04, "y": 55.88}]

    # a net with no resolvable pin never becomes a key
    xml2 = '<export><nets><net code="9" name="N$1">' \
           '<node ref="QQ1" pin="1"/></net></nets></export>'
    assert ev.netlist_pin_map(xml2, pos) == {}

    # bad / empty input degrades to an empty map, never raises
    assert ev.netlist_pin_map("", pos) == {}
    assert ev.netlist_pin_map("not xml at all", pos) == {}
    assert ev.netlist_pin_map(XML, {}) == {}

    # page size comes back in mm (A4 default / parsed) for the overlay viewBox
    if os.path.isfile(SCH):
        w, h = ev.sch_page_size(SCH)
        assert abs(w - 297) < 1 and abs(h - 210) < 1, (w, h)

    # probe de-dup + numbering + color carry (mirrors _sim_probes' join)
    analyses = [
        {"series": [{"name": "V(/LED_A)", "color": "#7ab0f5", "y": [1]},
                    {"name": "V(GND)", "color": "#57b87f", "y": [2]}]},
        {"series": [{"name": "V(LED_A)", "color": "#999", "y": [3]}]},  # same node
    ]
    seen, order = {}, []
    for an in analyses:
        for s in an.get("series") or []:
            node = ev.norm_net(ev.probe_node(s.get("name", "")))
            if not node:
                continue
            if node not in seen:
                seen[node] = {"node": node, "color": s.get("color"), "names": []}
                order.append(node)
            if s.get("name") not in seen[node]["names"]:
                seen[node]["names"].append(s["name"])
    assert order == ["LED_A", "GND"]            # LED_A first-seen, not duplicated
    assert seen["LED_A"]["names"] == ["V(/LED_A)", "V(LED_A)"]
    assert seen["LED_A"]["color"] == "#7ab0f5"  # first trace color wins

    print("test_sim_probes: OK")


if __name__ == "__main__":
    main()
