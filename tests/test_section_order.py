#!/usr/bin/env python3
"""assert checks for the section signal-flow order
(python3 tests/test_section_order.py)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "scripts", "netloom"))
import section_order as so  # noqa: E402


def links_of(nets):
    """The weights agent_board._links computes: 1 / (k - 1) per pair of a net."""
    out = {}
    for refs in nets:
        refs = set(refs)
        for a in refs:
            for b in refs:
                if a != b:
                    out[(a, b)] = out.get((a, b), 0.0) + 1.0 / (len(refs) - 1)
    return out


def sec(name, refs, x=0.0):
    return {"name": name, "refs": refs, "x": x}


def raises_value_error(fn):
    try:
        fn()
    except ValueError as e:
        return str(e)
    raise AssertionError("no ValueError")


def main():
    # weights: a rail shared by many parts ties less than a two-part signal
    sections = [sec("A", ["R1", "R2"]), sec("B", ["R3", "R4"]),
                sec("C", ["R5"]), sec("D", ["R6"])]
    links = links_of([["R1", "R3", "R5", "R6", "R7", "R8", "R9", "R10"],  # rail
                      ["R2", "R4"]])                                      # signal
    g = so.section_graph(sections, links)
    assert g["A"]["B"] > g["A"]["C"]
    assert abs(g["A"]["C"] - 1 / 7) < 1e-9 and g["A"]["B"] == g["B"]["A"]
    # two rails on the same pair (0.2 + 0.25) must not look like a signal net
    gnd = ["J1", "R1", "R2", "C2", "R3", "C3"]
    vcc = ["J1", "R1", "R2", "R3", "C3"]
    rails = links_of([gnd, vcc, ["J1", "R2"], ["C2", "R3"]])
    assert so.rail_only(rails[("J1", "R3")]) and not so.rail_only(1.0)
    assert not so.rail_only(0.5) and not so.rail_only(rails[("J1", "R2")])
    secs = [sec("Start", ["J1", "R1"], 50), sec("A", ["R2", "C2"], 200),
            sec("B", ["R3", "C3"], 0)]
    assert so.order_sections(secs, rails, {}) == ["Start", "A", "B"]
    # a link inside one section is no edge
    assert so.section_graph([sec("A", ["R1", "R2"])], links_of([["R1", "R2"]])) == {"A": {}}

    # chain: hop distance wins over x position and role
    chain = [sec("Far", ["R3"], x=0), sec("Mid", ["R2"], x=500),
             sec("In", ["J1"], x=900), sec("Out", ["LED1"], x=100)]
    ln = links_of([["J1", "R2"], ["R2", "R3"], ["R3", "LED1"]])
    assert so.order_sections(chain, ln, {}) == ["In", "Mid", "Far", "Out"]

    # a GND net shared by every section must not flatten the chain
    gnd = links_of([["J1", "R2"], ["R2", "R3"], ["R3", "LED1"],
                    ["J1", "R2", "R3", "LED1"]])
    assert so.order_sections(chain, gnd, {}) == ["In", "Mid", "Far", "Out"]
    big = links_of([["J1", "R2"], ["R2", "R3"], ["R3", "LED1"],
                    ["J1", "R2", "R3", "LED1", "C1", "C2", "C3", "C4"]])  # 8-part rail
    chain8 = chain + [sec("Caps", ["C1"], x=-5)]
    assert so.order_sections(chain8, big, {}) == ["In", "Mid", "Far", "Out", "Caps"]

    # several GND parts (decoupling caps) per section must not flatten it either
    caps = {"Far": ["C1", "C2", "C3"], "Mid": ["C4", "C5", "C6"],
            "In": ["C7", "C8", "C9"], "Out": ["C10", "C11", "C12"]}
    capsec = [sec(n, r + caps[n], x) for n, r, x in
              [("Far", ["R3"], 0), ("Mid", ["R2"], 500), ("In", ["J1"], 900),
               ("Out", ["LED1"], 100)]]
    allrefs = ["J1", "R2", "R3", "LED1"] + [c for v in caps.values() for c in v]
    ln = links_of([["J1", "R2"], ["R2", "R3"], ["R3", "LED1"], allrefs])
    assert so.order_sections(capsec, ln, {}) == ["In", "Mid", "Far", "Out"]

    # same distance: role, then x, then name
    star = [sec("c", ["J1"]), sec("mcu", ["U1"], 1), sec("prot", ["D1"], 9),
            sec("plain", ["R1"], 0), sec("out", ["Q1"], 0)]
    ln = links_of([["J1", "U1"], ["J1", "D1"], ["J1", "R1"], ["J1", "Q1"]])
    assert so.order_sections(star, ln, {"U1": "STM32F4"}) == \
        ["c", "prot", "mcu", "out", "plain"]
    tie = [sec("c", ["J1"]), sec("b", ["R1"], 5), sec("a", ["R2"], 5), sec("z", ["R3"], 1)]
    ln = links_of([["J1", "R1"], ["J1", "R2"], ["J1", "R3"]])
    assert so.order_sections(tie, ln, {}) == ["c", "z", "a", "b"]

    # hops, not weighted cost: a 3-part net (w=.5) is one hop like a 2-part one,
    # so the role decides (weighted cost would put MCU first)
    hop = [sec("Conn", ["J1"]), sec("Prot", ["D1"], 5), sec("MCU", ["U1"], 9)]
    ln = links_of([["J1", "D1", "R9"], ["J1", "U1"]])
    assert so.order_sections(hop, ln, {"U1": "STM32"}) == ["Conn", "Prot", "MCU"]
    # hop order differs from weighted order: B is 1 hop away over a 3-part net
    # (cost 2); E is 1 hop, C 2 hops over 2-part nets (cost 2)
    d = [sec("A", ["J1"]), sec("B", ["R1"], 9), sec("E", ["R2"], 5), sec("C", ["R3"], 0)]
    ln = links_of([["J1", "R1", "R9"], ["J1", "R2"], ["R2", "R3"]])
    assert so.order_sections(d, ln, {}) == ["A", "E", "B", "C"]
    # a section behind a weak rail only comes after strongly reached ones
    w = [sec("A", ["J1"]), sec("Rail", ["C1"], -9), sec("S", ["R1"], 9)]
    ln = links_of([["J1", "C1", "R5", "R6", "R7"], ["J1", "R1"]])
    assert so.order_sections(w, ln, {}) == ["A", "S", "Rail"]

    # roles
    assert so.ref_role("J2") == so.ref_role("P1") == so.CONNECTOR
    assert so.ref_role("D1") == so.ref_role("F1") == so.ref_role("TVS1") == so.PROTECTION
    assert so.ref_role("U2", "tps7a LDO") == so.ref_role("U2", "Buck 3A") == so.REGULATOR
    assert so.ref_role("U3", "ESP32-S3") == so.ref_role("U3", "ATmega328") == so.MCU
    for v in ("LM2904", "LM2902", "LM2903", "LM2901", "LM258", "LM358", "74HC595 shift register"):
        assert so.ref_role("U1", v) == so.NO_ROLE, v
    for v in ("REG", "3V3 REG", "5V REG", "REG 3V3", "Voltage regulator"):
        assert so.ref_role("U2", v) == so.REGULATOR, v
    for v in ("LM2931", "LM2940", "LM2575", "LM2596", "LM2674", "LM2733"):
        assert so.ref_role("U1", v) == so.REGULATOR, v
    assert so.ref_role("U3", "opamp") == so.NO_ROLE and so.ref_role("R1", "ldo") == so.NO_ROLE
    # several roles: the earliest wins
    assert so.section_role(["U1", "D1"], {"U1": "MCU"}) == so.PROTECTION
    assert so.section_role(["U1", "J1"], {"U1": "REG"}) == so.CONNECTOR

    # unreachable sections come after all reachable ones, by the same tie-breaks
    un = [sec("c", ["J1", "J2"]), sec("island2", ["R9"], 5), sec("island1", ["R8"], -50),
          sec("r", ["R1"], 99)]
    assert so.order_sections(un, links_of([["J1", "R1"]]), {}) == \
        ["c", "r", "island1", "island2"]

    # Input / Protection / Regulator / MCU
    flow = [sec("MCU", ["U2"], 3), sec("Regulator", ["U1"], 2),
            sec("Protection", ["D1"], 1), sec("Input", ["J1"], 0)]
    ln = links_of([["J1", "D1"], ["D1", "U1"], ["U1", "U2"]])
    v = {"U1": "AP2112 LDO", "U2": "ESP32"}
    want = ["Input", "Protection", "Regulator", "MCU"]
    assert so.order_sections(flow, ln, v) == want
    assert so.order_sections(list(reversed(flow)), ln, v) == want

    # section_order pins to the front; the rest keep the computed order
    assert so.order_sections(flow, ln, v, ["MCU", "Input"]) == \
        ["MCU", "Input", "Protection", "Regulator"]
    msg = raises_value_error(lambda: so.order_sections(flow, ln, v, ["Nope"]))
    assert "Nope" in msg and all(n in msg for n in want)
    assert so.order_sections([], {}, {}) == []
    print("PASS")


def test_section_order():
    main()


def test_led_is_output_and_lm2596_is_regulator():
    assert so.ref_role("D5", "LED") == so.OUTPUT
    assert so.ref_role("D1", "1N4148") == so.PROTECTION
    assert so.ref_role("U2", "LM2596") == so.REGULATOR


def test_led_output_section_sorts_after_power_and_mcu():
    secs = [sec("Conn", ["J1", "J2"], 0), sec("Outputs", ["D5", "Q1", "R5"], 1),
            sec("Misc", ["R9"], 2), sec("MCU", ["U3"], 3), sec("Power", ["U2"], 4)]
    ln = links_of([["J1", "R5"], ["J1", "R9"], ["J1", "U3"], ["J1", "U2"]])
    v = {"D5": "LED", "U3": "STM32F103", "U2": "LM2596"}
    assert so.order_sections(secs, ln, v) == \
        ["Conn", "Power", "MCU", "Outputs", "Misc"]


if __name__ == "__main__":
    main()
