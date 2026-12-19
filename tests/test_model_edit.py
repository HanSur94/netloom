"""tests/test_model_edit.py - POST /model-edit request validation (M3).

The /model-edit endpoint in scripts/netloom/netloom.py is the only path from the
browser canvas overlays to the sch/pcb edit models. It accepts whitelisted op
names with strictly validated args; everything else must be refused before a
model is loaded, touched, or written. These asserts pin that trust boundary.

Request shape (JSON):
    {"kind": "pcb"|"sch", "file": "<project-relative path>", "op": "<name>",
     "args": {<op-specific, strictly typed>}}

model_edit_request(payload) -> normalized {"kind","file","op","args"} dict,
or ValueError with a short reason. It is pure: no filesystem access.
"""
import os
import re
import sys

sys.path.insert(0, os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "scripts", "netloom")))

import netloom as ev  # noqa: E402

PCB = "rc_led.kicad_pcb"
SCH = "rc_led.kicad_sch"


def req(**kw):
    payload = {"kind": "pcb", "file": PCB, "op": "undo"}
    payload.update(kw)
    return payload


def rejected(payload):
    """True when the validator refuses the payload (any other error = failure)."""
    try:
        ev.model_edit_request(payload)
    except ValueError:
        return True
    return False


def sch_req(**kw):
    payload = {"kind": "sch", "file": SCH, "op": "undo"}
    payload.update(kw)
    return payload


# ---- payload shape ----------------------------------------------------------

def test_rejects_non_object_payload():
    for bad in (None, True, 3, "x", [], ["pcb"], [1, 2]):
        assert rejected(bad), bad


def test_requires_exact_top_level_keys():
    assert rejected({})
    assert rejected({"kind": "pcb", "op": "undo"})                    # no file
    assert rejected({"kind": "pcb", "file": PCB})                     # no op
    assert rejected(req(junk=1))                                      # extra key
    assert rejected(req(kind=None, file=PCB, op="undo"))
    out = ev.model_edit_request(req())
    assert out == {"kind": "pcb", "file": PCB, "op": "undo", "args": {}}
    assert ev.model_edit_request(req(args={})) == out


# ---- kind + file (trust boundary: project-relative, extension per kind) ------

def test_rejects_unknown_kind():
    for bad in ("", "PCB", "Pcb", "pcbx", "board", "pcb ", None, 1, ["pcb"]):
        assert rejected(req(kind=bad)), bad
    assert ev.model_edit_request(sch_req())["kind"] == "sch"


def test_file_must_stay_inside_the_project():
    for bad in (None, "", "/etc/passwd", "../" + PCB, "a/../" + PCB,
                "sub\\x.kicad_pcb", "x.kicad_pcb\n", "x.kicad_pcb ",
                "x\x00.kicad_pcb", "x.kicad_pcb.py", 3):
        assert rejected(req(file=bad)), bad
    # extension must match the kind
    assert rejected(req(file=SCH))
    assert rejected(sch_req(file=PCB))
    assert ev.model_edit_request(req(file="boards/rev-a/" + PCB))["file"] == \
        "boards/rev-a/" + PCB


# ---- op whitelist -----------------------------------------------------------

def test_rejects_unknown_op_names():
    for bad in ("", "undo ", " Undo", "UNDO", "load", "write", "apply", "items",
                "find_boards", "__init__", "__dict__", "move-track-endpoints",
                None, 5, ["undo"]):
        assert rejected(req(op=bad)), bad


def test_required_ops_are_whitelisted():
    pcb_ops = {
        "move-items": {"ids": ["a1b2c3d4"], "dx": 1.25, "dy": -2.5},
        "move-track-endpoint": {"segment": "seg-1", "end": "start",
                                "to": [10.0, 20.0]},
        "delete-items": {"ids": ["a1b2c3d4"]},
        "add-track": {"points": [[0.0, 0.0], [5.0, 0.0], [5.0, 5.0]]},
        "add-via": {"at": [5.0, 5.0]},
        "undo": {},
        "redo": {},
    }
    sch_ops = {
        "move-items": {"ids": ["a1b2c3d4"], "dx": 1.25, "dy": -2.5},
        "rotate-items": {"ids": ["a1b2c3d4"], "angle": 90},
        "delete-items": {"ids": ["a1b2c3d4"]},
        "add-wire": {"points": [[100.0, 50.0], [120.0, 50.0]]},
        "add-label": {"text": "VOUT", "at": [120.0, 50.0]},
        "add-power": {"name": "GND", "at": [100.0, 80.0]},
        "undo": {},
        "redo": {},
    }
    for op, args in pcb_ops.items():
        out = ev.model_edit_request(req(op=op, args=args))
        assert out["op"] == op and out["kind"] == "pcb", op
    for op, args in sch_ops.items():
        out = ev.model_edit_request(sch_req(op=op, args=args))
        assert out["op"] == op and out["kind"] == "sch", op
    # undo/redo carry no args at all
    assert ev.model_edit_request(req(op="undo"))["args"] == {}
    assert ev.model_edit_request(sch_req(op="redo"))["args"] == {}


# ---- args are strictly typed per op -----------------------------------------

def test_args_must_be_an_object():
    for bad in (None, "x", [], 1, True):
        assert rejected(req(args=bad)), bad


def test_rejects_missing_unknown_and_junk_args():
    assert rejected(req(op="delete-items"))                        # args missing
    assert rejected(req(op="delete-items", args={}))               # ids missing
    assert rejected(req(op="undo", args={"x": 1}))                 # undo: none
    assert rejected(req(op="delete-items",
                        args={"ids": ["a1b2c3d4"], "z": 2}))      # extra key
    assert rejected(req(op="delete-items", args={"ids": "a"}))     # not a list
    assert rejected(req(op="delete-items", args={"ids": []}))      # empty
    assert rejected(req(op="delete-items", args={"ids": ["a"] * 65}))
    assert rejected(req(op="delete-items", args={"ids": ["a" * 65]}))
    assert rejected(req(op="delete-items", args={"ids": ["../x"]}))
    assert rejected(req(op="delete-items", args={"ids": [1]}))


def test_rejects_bad_numbers_and_points():
    nan = float("nan")
    inf = float("inf")
    for bad in ([nan, 0.0], [0.0, inf], [0.0], [0.0, 0.0, 0.0], ["0", "0"],
                [1e9, 0.0], [0.0, -1e9]):
        assert rejected(req(op="add-via", args={"at": bad})), bad
    for bad in (nan, inf, "1", None, 1e9, -1e9):
        assert rejected(req(op="move-items",
                            args={"ids": ["a"], "dx": bad, "dy": 0.0})), bad
    assert rejected(req(op="move-items", args={"ids": ["a"], "dx": 1.0}))  # dy
    for bad in ("x", [[0.0, 0.0]], [[0.0, 0.0], [nan, 1.0]],
                [[0.0, 0.0]] * 100):
        assert rejected(req(op="add-track", args={"points": bad})), bad
    assert rejected(req(op="move-track-endpoint",
                        args={"segment": "s", "end": "middle", "to": [0, 0]}))
    assert rejected(req(op="move-track-endpoint",
                        args={"segment": "s", "end": "start", "to": [0]}))


def test_rejects_bad_text_and_names():
    for bad in ("", "x" * 200, "line\nbreak", "tab\there", 5, None):
        assert rejected(sch_req(op="add-label",
                                args={"text": bad, "at": [0.0, 0.0]})), bad
    for bad in ("", "power:GND", "GND/../x", "X" * 65, "GND space", 5, None):
        assert rejected(sch_req(op="add-power",
                                args={"name": bad, "at": [0.0, 0.0]})), bad


# ---- whitelist table shape (every op stays schema-validated) ----------------

ARG_TYPES = {"num", "int", "point", "points", "ids", "refs", "str", "enum", "net",
             "bool", "pin", "ref", "libid", "placements", "setup", "tracks", "vias",
             "copper", "coppers", "layer", "xyz", "keepout"}
OP_NAME_RE = re.compile(r"[a-z][a-z0-9-]{0,31}")


def test_whitelist_table_is_well_formed():
    table = ev.MODEL_EDIT_OPS
    assert set(table) == {"pcb", "sch"}
    for kind, ops in table.items():
        assert ops, kind
        for name, spec in ops.items():
            assert OP_NAME_RE.fullmatch(name), name
            assert isinstance(spec, dict), name
            args = spec.get("args")
            assert isinstance(args, dict), name
            for arg, rule in args.items():
                assert isinstance(arg, str) and arg, (name, arg)
                assert isinstance(rule, dict) and rule.get("type") in ARG_TYPES, \
                    (name, arg, rule)
    for name in ("undo", "redo", "delete-items"):
        assert name in table["pcb"] and name in table["sch"], name


if __name__ == "__main__":
    fns = sorted((n, f) for n, f in list(globals().items())
                 if n.startswith("test_") and callable(f))
    for name, fn in fns:
        fn()
        print("ok", name)
