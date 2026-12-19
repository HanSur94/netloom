"""board_gate.py: the Claude Code Stop hook that blocks a board-touching turn once
while nets are open or DRC has errors. The DRC run (agent_core.board_status) is
stubbed; the hook's stdin/stdout contract is what is tested."""
import io
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core  # noqa: E402
import board_gate  # noqa: E402

OPEN = {"ran": True, "clean": False, "unrouted_nets": 1, "open_nets": ["GND"],
        "errors": {}, "warnings": {}, "text": "Board status:\nUnrouted nets: 1 (GND)"}


def run_hook(tmp_path, monkeypatch, capsys, status, payload=None, touched=True, calls=None):
    marker = tmp_path / "marker.json"
    if touched:
        marker.write_text(json.dumps({"board": "x.kicad_pcb"}))

    def fake(project, board=None):
        if calls is not None:
            calls.append((project, board))
        if isinstance(status, Exception):
            raise status
        return status

    monkeypatch.setattr(agent_core, "board_status", fake)
    raw = payload if isinstance(payload, str) else json.dumps(
        {"stop_hook_active": False} if payload is None else payload)
    monkeypatch.setattr(sys, "stdin", io.StringIO(raw))
    code = board_gate.main(["--project", str(tmp_path), "--marker", str(marker)])
    out = capsys.readouterr().out.strip()
    return code, (json.loads(out) if out else None)


def test_blocks_once_on_an_open_net(tmp_path, monkeypatch, capsys):
    calls = []
    code, out = run_hook(tmp_path, monkeypatch, capsys, OPEN, calls=calls)
    assert code == 0
    assert out["decision"] == "block" and "GND" in out["reason"]
    assert calls == [(str(tmp_path), "x.kicad_pcb")]


def test_blocks_on_drc_errors(tmp_path, monkeypatch, capsys):
    status = dict(OPEN, open_nets=[], unrouted_nets=0, errors={"clearance": 2})
    _, out = run_hook(tmp_path, monkeypatch, capsys, status)
    assert out["decision"] == "block"


def test_no_block_when_stop_hook_is_active(tmp_path, monkeypatch, capsys):
    calls = []
    code, out = run_hook(tmp_path, monkeypatch, capsys, OPEN,
                         payload={"stop_hook_active": True}, calls=calls)
    assert code == 0 and out is None and calls == []


def test_no_block_and_no_drc_for_an_untouched_board(tmp_path, monkeypatch, capsys):
    calls = []
    code, out = run_hook(tmp_path, monkeypatch, capsys, OPEN, touched=False, calls=calls)
    assert code == 0 and out is None and calls == []


def test_no_block_for_warnings_only(tmp_path, monkeypatch, capsys):
    status = dict(OPEN, open_nets=[], unrouted_nets=0, warnings={"silk": 3})
    code, out = run_hook(tmp_path, monkeypatch, capsys, status)
    assert code == 0 and out is None


def test_no_block_when_the_check_did_not_run(tmp_path, monkeypatch, capsys):
    status = {"ran": False, "clean": False, "text": "Board status: the DRC check did not run"}
    code, out = run_hook(tmp_path, monkeypatch, capsys, status)
    assert code == 0 and out is None


def test_bad_input_never_blocks(tmp_path, monkeypatch, capsys):
    calls = []
    code, out = run_hook(tmp_path, monkeypatch, capsys, OPEN, payload="not json", calls=calls)
    assert code == 0 and out is None


def test_a_crash_in_the_check_never_blocks(tmp_path, monkeypatch, capsys):
    code, out = run_hook(tmp_path, monkeypatch, capsys, RuntimeError("boom"))
    assert code == 0 and out is None


def test_without_marker_the_default_board_is_checked(tmp_path, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(agent_core, "board_status",
                        lambda project, board=None: calls.append((project, board)) or OPEN)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"stop_hook_active": False})))
    assert board_gate.main(["--project", str(tmp_path)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["decision"] == "block" and "GND" in out["reason"]
    assert calls == [(str(tmp_path), None)]
