"""samples/cleanup: planted junk, connected look-alikes and wire-merge cases.

The manifest next to the fixture is the expectation for the cleanup finder
and merge planner: it comes from the generator (samples/generators/
gen_cleanup.py), not from the code under test.
"""

import copy
import dataclasses
import importlib.util
import json
import os
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from netloomcore import geom, sexpr  # noqa: E402
from netloomcore.schematic import connectivity, document, sch_cleanup  # noqa: E402
from netloomcore.schematic.resolve import resolve_symbol  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_netloomcore_schematic import kicad_cli, kicad_nets, our_nets  # noqa: E402

FIXTURE = os.path.join(ROOT, "samples", "cleanup", "cleanup.kicad_sch")
MANIFEST = os.path.join(ROOT, "samples", "cleanup", "manifest.json")
GENERATOR = os.path.join(ROOT, "samples", "generators", "gen_cleanup.py")

JUNK_CATEGORIES = {"dangling_wires", "single_use_labels", "stray_no_connects",
                   "unconnected_power_symbols"}
LOOK_ALIKE_CASES = {
    "wire_ends_pin", "wire_ends_label", "wire_ends_junction", "wire_ends_no_connect",
    "wire_ends_wire", "wire_ends_power_port", "wire_t_joined_both_sides",
    "label_shared_with_label", "label_shared_with_power",
    "label_shared_with_hidden_power_pin", "label_on_net_with_pins",
    "hier_label_used_once", "no_connect_on_pin", "power_touches_wire",
    "power_touches_pin", "power_touches_label",
}
MERGEABLE_CASES = {"collinear_pair", "collinear_chain"}
KEEP_APART_CASES = {"junction_third_wire", "pin", "label", "no_connect", "corner",
                    "bus_pair", "no_shared_endpoint"}


@pytest.fixture(scope="module")
def loaded():
    doc, sch = document.load_document(FIXTURE)
    with open(MANIFEST, encoding="utf-8") as fh:
        return doc, sch, json.load(fh)


def item_types(sch):
    types = {}
    for w in sch.wires:
        types[w.uuid] = w.kind
    for lab in sch.labels:
        types[lab.uuid] = {"local": "label", "global": "global_label",
                           "hier": "hierarchical_label"}[lab.kind]
    for group, kind in ((sch.no_connects, "no_connect"), (sch.junctions, "junction"),
                        (sch.symbols, "symbol")):
        for item in group:
            types[item.uuid] = kind
    return types


def named_items(manifest):
    items = [i for cat in manifest["junk"].values() for i in cat]
    items += manifest["look_alikes"]
    return items


def test_fixture_loads_and_manifest_uuids_exist(loaded):
    _, sch, manifest = loaded
    types = item_types(sch)
    for item in named_items(manifest):
        assert types.get(item["uuid"]) == item["type"], item
    for group in manifest["merge"]["mergeable"] + manifest["merge"]["keep_apart"]:
        for u in group["uuids"]:
            assert types.get(u) == group["type"], (group["case"], u)


def test_all_uuids_unique(loaded):
    _, sch, _ = loaded
    with open(FIXTURE, encoding="utf-8") as fh:
        text = fh.read()
    from netloomcore import sexpr
    seen = []

    def walk(node):
        if isinstance(node, list):
            if node and getattr(node[0], "text", None) == "uuid" and len(node) > 1:
                seen.append(node[1].text)
            for n in node:
                walk(n)

    walk(sexpr.parse(text))
    assert len(seen) > 50 and len(seen) == len(set(seen))


def test_generator_reproduces_committed_files():
    spec = importlib.util.spec_from_file_location("gen_cleanup", GENERATOR)
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    first = gen.build()
    assert first == gen.build()
    with open(FIXTURE, encoding="utf-8") as fh:
        assert fh.read() == first[0]
    with open(MANIFEST, encoding="utf-8") as fh:
        assert fh.read() == first[1]


def test_junk_categories(loaded):
    _, sch, manifest = loaded
    assert set(manifest["junk"]) == JUNK_CATEGORIES
    assert all(manifest["junk"][c] for c in JUNK_CATEGORIES)
    power = manifest["junk"]["unconnected_power_symbols"]
    by_name = {}
    for p in power:
        by_name.setdefault(p["name"], []).append(p["uuid"])
    assert any(len(v) >= 2 for v in by_name.values())
    glob = [i for i in manifest["junk"]["single_use_labels"] if i["type"] == "global_label"]
    assert glob
    for g in glob:
        assert g["name"] not in [lab.text for lab in sch.labels if lab.uuid != g["uuid"]]


def test_look_alike_and_merge_cases_present(loaded):
    _, _, manifest = loaded
    assert {i["case"] for i in manifest["look_alikes"]} >= LOOK_ALIKE_CASES
    merge = manifest["merge"]
    assert {g["case"] for g in merge["mergeable"]} == MERGEABLE_CASES
    assert {g["case"] for g in merge["keep_apart"]} >= KEEP_APART_CASES
    chain = [g for g in merge["mergeable"] if g["case"] == "collinear_chain"][0]
    assert len(chain["uuids"]) >= 3


def test_junk_and_look_alikes_are_disjoint(loaded):
    _, _, manifest = loaded
    junk = {i["uuid"] for cat in manifest["junk"].values() for i in cat}
    assert not junk & {i["uuid"] for i in manifest["look_alikes"]}


@pytest.mark.skipif(not kicad_cli(), reason="kicad-cli missing")
def test_nets_match_kicad(loaded):
    doc, _, _ = loaded
    ours, theirs = our_nets(doc), kicad_nets(FIXTURE)
    assert set(ours) == set(theirs)
    wrong = {theirs[g]: ours[g] for g in theirs if ours[g] != theirs[g]}
    assert not wrong, wrong


# --- junk finder (netloomcore.schematic.sch_cleanup.find_junk) ---------------

RC_LED = os.path.join(ROOT, "samples", "rc_led", "rc_led.kicad_sch")


def partition_of(sch):
    symbols = [resolve_symbol(s, sch.lib_symbols.get(s.cache_key)) for s in sch.symbols]
    return connectivity.build(sch, symbols).partition()


def without(sch, uuids):
    uuids = set(uuids)

    def keep(items):
        return [i for i in items if i.uuid not in uuids]

    return dataclasses.replace(sch, wires=keep(sch.wires), labels=keep(sch.labels),
                               no_connects=keep(sch.no_connects),
                               symbols=keep(sch.symbols))


def expected_junk(manifest):
    return {i["uuid"]: cat for cat, items in manifest["junk"].items() for i in items}


def test_finder_returns_exactly_the_planted_junk(loaded):
    _, sch, manifest = loaded
    found = sch_cleanup.find_junk(sch)
    assert {i["uuid"]: i["category"] for i in found} == expected_junk(manifest)
    assert len(found) == len({i["uuid"] for i in found})


def test_finder_items_are_plain_data(loaded):
    _, sch, manifest = loaded
    found = sch_cleanup.find_junk(sch)
    assert json.loads(json.dumps(found)) == found
    names = {i["uuid"]: i["name"] for cat in manifest["junk"].values() for i in cat
             if "name" in i}
    for item in found:
        assert item["position"]
        if item["category"] == "single_use_labels":
            assert item["text"] == names[item["uuid"]]
        if item["category"] == "unconnected_power_symbols":
            assert item["name"] == names[item["uuid"]]


def test_finder_global_label_depends_on_external_names(loaded):
    _, sch, manifest = loaded
    glob = [i for i in manifest["junk"]["single_use_labels"]
            if i["type"] == "global_label"][0]
    base = {i["uuid"] for i in sch_cleanup.find_junk(sch)}
    assert glob["uuid"] in base
    assert base == {i["uuid"] for i in sch_cleanup.find_junk(sch, set())}
    used = {i["uuid"] for i in sch_cleanup.find_junk(sch, {glob["name"]})}
    assert used == base - {glob["uuid"]}


def test_finder_keeps_partition_in_memory(loaded):
    _, sch, _ = loaded
    found = sch_cleanup.find_junk(sch)
    assert partition_of(without(sch, [i["uuid"] for i in found])) == partition_of(sch)


def test_finder_does_not_modify_the_sheet(loaded):
    _, sch, _ = loaded
    before = copy.deepcopy((sch.wires, sch.labels, sch.no_connects, sch.symbols))
    sch_cleanup.find_junk(sch)
    assert (sch.wires, sch.labels, sch.no_connects, sch.symbols) == before


def test_finder_reports_nothing_on_rc_led():
    _, sch = document.load_document(RC_LED)
    assert sch_cleanup.find_junk(sch) == []


@pytest.mark.skipif(not kicad_cli(), reason="kicad-cli missing")
def test_cleaned_copy_has_the_same_pin_groups_in_kicad(loaded):
    _, sch, _ = loaded
    found = {i["uuid"] for i in sch_cleanup.find_junk(sch)}
    with open(FIXTURE, encoding="utf-8") as fh:
        tree = sexpr.parse(fh.read())
    tree[:] = [n for n in tree
               if not (isinstance(n, list) and sexpr.value(n, "uuid") in found)]
    assert len(tree) > 10
    with tempfile.TemporaryDirectory(prefix="cleanup-copy-") as tmp:
        path = os.path.join(tmp, "cleaned.kicad_sch")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(sexpr.dumps_sch(tree))
        assert set(kicad_nets(path)) == set(kicad_nets(FIXTURE))


# --- merge planner (netloomcore.schematic.sch_cleanup.plan_wire_merges) ------

def apply_merges(sch, plan):
    removed = {u for e in plan for u in e["removed"]}
    new = {e["uuid"]: [tuple(e["start"]), tuple(e["end"])] for e in plan}
    wires = [dataclasses.replace(w, pts=new.get(w.uuid, w.pts))
             for w in sch.wires if w.uuid not in removed]
    return dataclasses.replace(sch, wires=wires)


def net_names(sch):
    symbols = [resolve_symbol(s, sch.lib_symbols.get(s.cache_key)) for s in sch.symbols]
    conn = connectivity.build(sch, symbols)
    return sorted((sorted(net["pins"]), net["name"]) for net in conn.nets)


def covered(sch, points):
    return {geom.key(p) for p in points if any(
        w.kind == "wire" and any(geom.on_segment(p, a, b) for a, b in zip(w.pts, w.pts[1:]))
        for w in sch.wires)}


def test_merge_plan_is_exactly_the_mergeable_groups(loaded):
    _, sch, manifest = loaded
    plan = sch_cleanup.plan_wire_merges(sch)
    order = [w.uuid for w in sch.wires]
    expected = sorted(sorted(g["uuids"], key=order.index)
                      for g in manifest["merge"]["mergeable"])
    got = sorted(sorted([e["uuid"]] + e["removed"], key=order.index) for e in plan)
    assert got == expected
    for e in plan:
        assert e["uuid"] == min([e["uuid"]] + e["removed"], key=order.index)


def test_merge_plan_entries_are_plain_data_with_outer_ends(loaded):
    _, sch, _ = loaded
    plan = sch_cleanup.plan_wire_merges(sch)
    assert plan and json.loads(json.dumps(plan)) == plan
    by_uuid = {w.uuid: w for w in sch.wires}
    for e in plan:
        ends = {}
        for u in [e["uuid"]] + e["removed"]:
            for p in (by_uuid[u].pts[0], by_uuid[u].pts[-1]):
                ends[geom.key(p)] = ends.get(geom.key(p), 0) + 1
        outer = {k for k, n in ends.items() if n == 1}
        assert {geom.key(e["start"]), geom.key(e["end"])} == outer


def test_merge_plan_is_deterministic(loaded):
    _, sch, _ = loaded
    _, again = document.load_document(FIXTURE)
    assert sch_cleanup.plan_wire_merges(sch) == sch_cleanup.plan_wire_merges(sch)
    assert sch_cleanup.plan_wire_merges(sch) == sch_cleanup.plan_wire_merges(again)


def test_merge_keeps_partition_names_pins_and_junctions(loaded):
    _, sch, _ = loaded
    merged = apply_merges(sch, sch_cleanup.plan_wire_merges(sch))
    assert len(merged.wires) < len(sch.wires)
    assert partition_of(merged) == partition_of(sch)
    assert net_names(merged) == net_names(sch)
    symbols = [resolve_symbol(s, sch.lib_symbols.get(s.cache_key)) for s in sch.symbols]
    points = [p["at"] for s in symbols for p in s["pins"]] + [j.at for j in sch.junctions]
    assert covered(merged, points) == covered(sch, points)


def test_merge_does_not_modify_the_sheet_or_the_finder(loaded):
    _, sch, _ = loaded
    junk = sch_cleanup.find_junk(sch)
    before = copy.deepcopy((sch.wires, sch.junctions, sch.labels))
    sch_cleanup.plan_wire_merges(sch)
    assert (sch.wires, sch.junctions, sch.labels) == before
    assert sch_cleanup.find_junk(sch) == junk


def test_merge_on_rc_led_keeps_partition_and_names():
    _, sch = document.load_document(RC_LED)
    merged = apply_merges(sch, sch_cleanup.plan_wire_merges(sch))
    assert partition_of(merged) == partition_of(sch)
    assert net_names(merged) == net_names(sch)
