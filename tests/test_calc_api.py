"""calc.run behind POST /api/v1/calc and the calc.* agent tools: one handler, equal JSON."""

import json
import os
import sys
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core  # noqa: E402
import view_api_v1  # noqa: E402
import view_projects  # noqa: E402


class Req:
    def __init__(self, body):
        raw = json.dumps(body).encode()
        self.path = "/api/v1/calc"
        self.headers = {"Content-Length": str(len(raw))}
        self.rfile = SimpleNamespace(read=lambda n: raw[:n])
        self.sent = None

    def _json(self, code, obj):
        self.sent = (code, json.loads(json.dumps(obj)))


def post(body):
    req = Req(body)
    view_api_v1.handle_post(req, None)          # no project open
    return req.sent


def tool(project, name, args):
    return agent_core.execute_tool(str(project), name, args)


TOOL_OF = {"trace-width": "calc.trace-width", "impedance": "calc.impedance",
           "via-current": "calc.via-current"}
VALID = [
    {"kind": "trace-width", "current_a": 2, "rise_k": 10, "copper_um": 35},
    {"kind": "trace-current", "width_mm": 0.5, "rise_k": 10, "copper_um": 35},
    {"kind": "impedance", "type": "microstrip", "width_mm": 0.3, "height_mm": 0.2, "er": 4.3},
    {"kind": "impedance", "type": "stripline", "width_mm": 0.2, "spacing_mm": 0.5, "er": 4.3},
    {"kind": "via-current", "drill_mm": 0.3, "plating_um": 25, "rise_k": 10},
]


def test_trace_width_route_gives_the_ipc_widths():
    code, body = post(VALID[0])
    assert code == 200 and body["ok"] is True and body["unit"] == "mm"
    assert body["value"] == pytest.approx(0.93, abs=0.01)
    assert body["ipc2221_external_mm"] == pytest.approx(0.78, abs=0.01)


@pytest.mark.parametrize("body", VALID, ids=lambda b: b["kind"] + b.get("type", ""))
def test_every_kind_is_ok_on_valid_input(body):
    code, res = post(body)
    assert code == 200 and res["ok"] is True and res["value"] > 0


@pytest.mark.parametrize("typ", ["microstrip", "stripline"])
def test_impedance_is_ohm_through_route_and_tool(tmp_path, typ):
    body = next(b for b in VALID if b.get("type") == typ)
    args = {k: v for k, v in body.items() if k != "kind"}
    code, res = post(body)
    assert code == 200 and res["ok"] and res["unit"] == "ohm"
    assert tool(tmp_path, "calc.impedance", args) == res


def test_unknown_impedance_type_names_type(tmp_path):
    body = {"kind": "impedance", "type": "coplanar", "width_mm": 0.3, "er": 4}
    code, res = post(body)
    assert code == 400 and res["ok"] is False and "type" in res["error"]
    assert tool(tmp_path, "calc.impedance", {k: v for k, v in body.items() if k != "kind"}) == res


@pytest.mark.parametrize("body", [{}, {"kind": None}, {"kind": "bogus"}, {"kind": 5}])
def test_missing_or_unknown_kind(body):
    code, res = post(body)
    assert code == 400 and res["ok"] is False and "kind" in res["error"]


@pytest.mark.parametrize("body,field", [
    ({"kind": "trace-width", "current_a": 0}, "current_a"),
    ({"kind": "trace-width"}, "current_a"),
    ({"kind": "impedance", "type": "microstrip", "width_mm": 0.3, "height_mm": 0.2, "er": 0.5}, "er"),
    ({"kind": "via-current", "drill_mm": -1}, "drill_mm"),
])
def test_bad_input_names_the_field_and_matches_the_tool(tmp_path, body, field):
    code, res = post(body)
    assert code == 400 and res["ok"] is False and field in res["error"]
    args = {k: v for k, v in body.items() if k != "kind"}
    assert tool(tmp_path, TOOL_OF[body["kind"]], args) == res


def test_tool_json_equals_the_route_body(tmp_path):
    for body in VALID:
        if body["kind"] not in TOOL_OF:
            continue
        args = {k: v for k, v in body.items() if k != "kind"}
        assert tool(tmp_path, TOOL_OF[body["kind"]], args) == post(body)[1]


def test_internal_flag_reaches_the_calculator():
    _, res = post({"kind": "trace-width", "current_a": 2, "internal": True})
    assert res["ok"] is True


def test_calc_tools_are_read_only_and_listed():
    for name in TOOL_OF.values():
        assert name in agent_core.READONLY_TOOLS
        assert name in {t["function"]["name"] for t in agent_core.tool_schemas()}
        assert name in {t["function"]["name"] for t in agent_core.tool_schemas(ask=True)}
        res = agent_core.execute_tool("/nonexistent", name, {"current_a": 1, "drill_mm": 0.3,
                                                              "type": "microstrip"}, read_only=True)
        assert "read-only ask turn" not in json.dumps(res)


def test_route_stays_open_in_a_preview():
    assert view_projects.preview_refusal(
        SimpleNamespace(preview={"boardrepo": {}}), "/api/v1/calc") is None


def test_documented_in_the_module_docstring():
    assert "/api/v1/calc" in view_api_v1.__doc__
