"""kicad_autoroute.py: presets, layer choice, live progress, stop with a partial result.

The router is a stand-in (tests/standin_router.py) that records its arguments;
the DSN export and SES import are KiCad's (skipped without its python)."""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import common  # noqa: E402
import kicad_autoroute as ka  # noqa: E402
import pcb_model  # noqa: E402

SCRIPT = os.path.join(ROOT, "scripts", "netloom", "kicad_autoroute.py")
STANDIN = os.path.join(HERE, "standin_router.py")


def _kicad_python():
    try:
        return common.kicad_python()
    except SystemExit:
        return None


needs_kicad = pytest.mark.skipif(not _kicad_python(), reason="KiCad's python missing")


def unrouted_board(folder, layers=2):
    """samples/rc_led without its copper (5 connections to route)."""
    for name in ("rc_led.kicad_pcb", "rc_led.kicad_pro"):
        shutil.copy(os.path.join(ROOT, "samples", "rc_led", name), folder)
    path = os.path.join(folder, "rc_led.kicad_pcb")
    m = pcb_model.PcbModel.load(path)
    items = m.items()
    m.delete_items([s["uuid"] for s in items["segments"]] + [v["uuid"] for v in items["vias"]])
    if layers in (4, 6, 8):
        import board_setup
        board_setup.apply(pcb_model.PcbModel.load(path), {"layers": layers})
    return path


@pytest.fixture
def work():
    root = os.path.realpath(tempfile.mkdtemp())
    yield root
    shutil.rmtree(root, ignore_errors=True)


def run(work, *args, env=None, board=None, timeout=120):
    log = os.path.join(work, "standin.json")
    full = dict(os.environ, NETLOOM_ROOTS=work, STANDIN_LOG=log, **(env or {}))
    full.pop("NETLOOM_KEEP", None)
    cmd = [sys.executable, SCRIPT, board or os.path.join(work, "rc_led.kicad_pcb"),
           "--freerouting", STANDIN, "--json"] + list(args)
    proc = subprocess.run(cmd, capture_output=True, text=True, env=full, timeout=timeout)
    seen = json.load(open(log)) if os.path.isfile(log) else None
    try:
        report = json.loads(proc.stdout)
    except ValueError:
        report = error_of(proc.stderr)
    return proc, report, seen


def error_of(stderr):
    """The JSON error the script prints last on stderr (after the router's lines)."""
    at = stderr.rfind("\n{\n")
    text = stderr[at + 1:] if at >= 0 else stderr
    try:
        return json.loads(text)
    except ValueError:
        return None


def opt(argv, flag):
    return argv[argv.index(flag) + 1] if flag in argv else None


# ---- the table ------------------------------------------------------------------ #

def test_exactly_five_presets_each_with_passes_via_cost_and_layers():
    assert list(ka.PRESETS) == ["1-layer", "fast-2-layer", "balanced-2-layer",
                                "multilayer-planes", "aggressive-reroute"]
    for name, spec in ka.PRESETS.items():
        assert {"label", "layers", "max_layers", "passes", "via_costs"} <= set(spec), name
        assert name in ka.__doc__
    out = subprocess.run([sys.executable, SCRIPT, "--list-presets"], capture_output=True, text=True)
    assert out.returncode == 0 and json.loads(out.stdout) == ka.PRESETS


def test_default_layers_follow_the_preset_and_the_board():
    four = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert ka.default_layers("1-layer", four) == ["F.Cu"]
    assert ka.default_layers("balanced-2-layer", four) == ["F.Cu", "B.Cu"]
    assert ka.default_layers("multilayer-planes", four) == four
    assert ka.default_layers("balanced-2-layer", ["F.Cu"]) == ["F.Cu"]
    six = ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"]
    assert ka.default_layers("multilayer-planes", six) == six
    assert ka.default_layers("balanced-2-layer", six) == ["F.Cu", "B.Cu"]
    assert ka.check_layers("multilayer-planes", six, six) is None


def test_the_rules_file_of_a_six_layer_board_has_a_rule_per_layer():
    six = ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"]
    text = ka.rules_text("b", ["F.Cu", "In2.Cu", "B.Cu"], six, ka.PRESETS["multilayer-planes"])
    for name in six:
        assert "(layer_rule %s\n" % name in text
    assert "(layer_rule In3.Cu\n      (active off)" in text
    assert "(layer_rule In2.Cu\n      (active on)" in text


def test_layer_choices_that_cannot_be_routed_say_why():
    two = ["F.Cu", "B.Cu"]
    assert ka.check_layers("1-layer", ["F.Cu"], two) is None
    assert "1 layer, not 2" in ka.check_layers("1-layer", two, two)
    assert "no copper layer In1.Cu" in ka.check_layers("balanced-2-layer", ["In1.Cu"], two)
    assert "at least one" in ka.check_layers(None, [], two)
    assert "twice" in ka.check_layers(None, ["F.Cu", "F.Cu"], two)


def test_the_rules_file_switches_layers_and_vias():
    text = ka.rules_text("b", ["B.Cu"], ["F.Cu", "B.Cu"], ka.PRESETS["1-layer"])
    assert "(layer_rule F.Cu\n      (active off)" in text
    assert "(layer_rule B.Cu\n      (active on)" in text
    assert "(vias off)" in text and "(via_costs 50)" in text and text.startswith("(rules PCB b\n")
    both = ka.rules_text("b", ["F.Cu", "B.Cu"], ["F.Cu", "B.Cu"], ka.PRESETS["aggressive-reroute"])
    assert "(vias on)" in both and "(via_costs 20)" in both and "(start_ripup_costs 30)" in both
    assert both.count("(") == both.count(")")


# ---- usage errors ---------------------------------------------------------------- #

def test_an_unknown_preset_is_a_usage_error_that_names_the_presets(work):
    unrouted_board(work)
    proc, report, seen = run(work, "--preset", "turbo")
    assert proc.returncode == 2 and seen is None
    assert all(name in report["error"]["message"] for name in ka.PRESETS)


@needs_kicad
@pytest.mark.parametrize("args,word", [
    (["--preset", "1-layer", "--layers", "F.Cu,B.Cu"], "1 layer, not 2"),
    (["--layers", "In1.Cu"], "no copper layer In1.Cu"),
    (["--preset", "fast-2-layer", "--layers", ""], "at least one"),
])
def test_bad_layer_choices_are_usage_errors_before_the_router_runs(work, args, word):
    unrouted_board(work)
    proc, report, seen = run(work, *args)
    assert proc.returncode == 2 and seen is None and word in report["error"]["message"]


def test_layers_and_a_rules_file_do_not_mix(work):
    unrouted_board(work)
    proc, report, _seen = run(work, "--layers", "F.Cu", "--rules", "x.rules")
    assert proc.returncode == 2 and "--rules" in report["error"]["message"]


def test_a_missing_router_is_exit_4(work):
    unrouted_board(work)
    proc = subprocess.run([sys.executable, SCRIPT, os.path.join(work, "rc_led.kicad_pcb"),
                           "--freerouting", "", "--json"], capture_output=True, text=True,
                          env=dict(os.environ, NETLOOM_ROOTS=work, PATH="/usr/bin:/bin",
                                   HOME=work, NETLOOM_FREEROUTING=""))
    assert proc.returncode == 4, proc.stdout


# ---- the command line the router gets -------------------------------------------- #

@needs_kicad
def test_without_preset_and_layers_the_command_line_is_the_old_one(work):
    unrouted_board(work)
    proc, report, seen = run(work, "-o", os.path.join(work, "routed.kicad_pcb"))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    argv = seen["argv"]
    assert argv[0] == "-de" and argv[2] == "-do"
    assert argv[4:] == ["--gui.enabled=false", "--router.automatic_neckdown=false", "-mt", "1"]
    assert {"board", "routed_board", "before", "after", "routing_seconds",
            "freerouting_tail"} <= set(report)
    assert report["preset"] is None and report["layers"] == ["F.Cu", "B.Cu"]
    assert report["before"] == {"export_ok": True, "tracks": 0, "vias": 0, "unconnected": 5,
                                "unconnected_nets": ["+3V3", "GND", "LED_A"]}
    assert report["after"]["unconnected"] == 0 and report["after"]["tracks"] == 13


@needs_kicad
@pytest.mark.parametrize("preset", list(ka.PRESETS))
def test_each_preset_reaches_the_router_as_passes_and_a_rules_file(work, preset):
    unrouted_board(work)
    proc, report, seen = run(work, "--preset", preset)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    spec = ka.PRESETS[preset]
    assert opt(seen["argv"], "-mp") == str(spec["passes"])
    assert "(via_costs %d)" % spec["via_costs"] in seen["rules"]
    assert "(start_ripup_costs %d)" % spec["start_ripup_costs"] in seen["rules"]
    want = ["F.Cu"] if preset == "1-layer" else ["F.Cu", "B.Cu"]
    assert report["preset"] == preset and report["layers"] == want
    for name in ("F.Cu", "B.Cu"):
        state = "on" if name in want else "off"
        assert "(layer_rule %s\n      (active %s)" % (name, state) in seen["rules"]
    assert ("(vias on)" in seen["rules"]) == (len(want) > 1)


@needs_kicad
def test_layers_override_the_preset_and_follow_the_board_order(work):
    unrouted_board(work, layers=4)
    proc, report, seen = run(work, "--preset", "multilayer-planes", "--layers", "B.Cu,F.Cu")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert report["layers"] == ["F.Cu", "B.Cu"]
    assert "(layer_rule In1.Cu\n      (active off)" in seen["rules"]
    assert "(layer_rule In2.Cu\n      (active off)" in seen["rules"]
    proc, report, seen = run(work, "--preset", "multilayer-planes")
    assert report["layers"] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]


@needs_kicad
def test_a_six_layer_board_exports_all_six_to_the_router(work):
    unrouted_board(work, layers=6)
    six = ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"]
    proc, report, seen = run(work, "--preset", "multilayer-planes")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert report["layers"] == six
    for name in six:
        assert "(layer_rule %s\n      (active on)" % name in seen["rules"]
    proc, report, seen = run(work, "--preset", "multilayer-planes", "--layers", "In4.Cu,In1.Cu")
    assert proc.returncode == 0 and report["layers"] == ["In1.Cu", "In4.Cu"]


@needs_kicad
def test_explicit_flags_win_over_the_preset(work):
    unrouted_board(work)
    mine = os.path.join(work, "mine.rules")
    open(mine, "w").write("(rules PCB rc_led)\n")
    proc, _report, seen = run(work, "--preset", "balanced-2-layer", "--passes", "3", "--threads", "2",
                              "--allow-neckdown", "--edge-clearance-um", "300", "--rules", mine)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    argv = seen["argv"]
    assert opt(argv, "-mp") == "3" and opt(argv, "-mt") == "2" and opt(argv, "-dr") == mine
    assert "--router.automatic_neckdown=true" in argv
    assert "--router.copperToEdgeClearanceUm=300" in argv


# ---- progress, failure, stop ------------------------------------------------------ #

@needs_kicad
def test_router_lines_arrive_on_stderr_while_it_runs_and_stdout_stays_json(work):
    unrouted_board(work)
    log = os.path.join(work, "standin.json")
    env = dict(os.environ, NETLOOM_ROOTS=work, STANDIN_LOG=log, STANDIN_SLEEP="3", STANDIN_LINES="4")
    proc = subprocess.Popen([sys.executable, SCRIPT, os.path.join(work, "rc_led.kicad_pcb"),
                             "--freerouting", STANDIN, "--json"], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, env=env)
    first = proc.stderr.readline()
    early = proc.poll() is None                # the first line came before the router ended
    out, err = proc.communicate(timeout=120)
    assert first.strip() == "standin: pass 1 of 4" and early
    assert "standin: pass 4 of 4" in err
    report = json.loads(out)                   # nothing but the report on stdout
    assert "standin: pass 4 of 4" in report["freerouting_tail"]


@needs_kicad
def test_a_failing_router_is_exit_1_with_the_error_in_the_report(work):
    unrouted_board(work)
    proc, report, _seen = run(work, env={"STANDIN_RC": "7"})
    assert proc.returncode == 1 and "rc=7" in report["error"]["message"]
    proc, report, _seen = run(work, env={"STANDIN_SES": "none"})
    assert proc.returncode == 1 and "no .ses" in report["error"]["message"]


@needs_kicad
def test_a_timeout_is_exit_3_and_leaves_no_router_behind(work):
    unrouted_board(work)
    proc, report, seen = run(work, "--timeout", "1", env={"STANDIN_SLEEP": "30"})
    assert proc.returncode == 3 and "timed out" in report["error"]["message"]
    assert not alive(seen["pid"])


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def stop_run(work, env):
    log = os.path.join(work, "standin.json")
    out = os.path.join(work, "routed.kicad_pcb")
    full = dict(os.environ, NETLOOM_ROOTS=work, STANDIN_LOG=log, STANDIN_SLEEP="30", **env)
    proc = subprocess.Popen([sys.executable, SCRIPT, os.path.join(work, "rc_led.kicad_pcb"),
                             "--freerouting", STANDIN, "--json", "-o", out],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=full)
    assert proc.stderr.readline().startswith("standin: pass 1")
    time.sleep(0.3)
    proc.send_signal(signal.SIGTERM)
    stdout, _err = proc.communicate(timeout=120)
    return proc.returncode, json.loads(stdout), json.load(open(log))["pid"], out


@needs_kicad
def test_stop_with_a_session_imports_the_partial_result(work):
    unrouted_board(work)
    rc, report, pid, out = stop_run(work, {"STANDIN_EARLY": "1"})
    assert report["stopped"] is True and report["partial"] is True
    assert report["before"]["unconnected"] == 5 and report["after"]["tracks"] == 13
    assert rc == 0 and os.path.isfile(out) and not alive(pid)


@needs_kicad
def test_stop_without_a_session_says_so_and_writes_no_board(work):
    unrouted_board(work)
    rc, report, pid, out = stop_run(work, {})
    assert rc == 1 and report["stopped"] is True and report["partial"] is False
    assert "no partial result" in report["error"]["message"]
    assert not os.path.exists(out) and not alive(pid)


# ---- a partly routed board: existing copper must reach the router as connected ---- #

PADS = """
import json, sys
import pcbnew
b = pcbnew.LoadBoard(sys.argv[1])
print(json.dumps([[p.GetNetname(), p.GetPosition().x / 1e3, -p.GetPosition().y / 1e3]
                  for f in b.GetFootprints() for p in f.Pads()]))
"""

COPPER = """
import json, sys
import pcbnew
b = pcbnew.LoadBoard(sys.argv[1])
b.BuildConnectivity()
out = []
for t in b.GetTracks():
    v = isinstance(t, pcbnew.PCB_VIA)
    ends = [(t.GetStart().x, t.GetStart().y)] + ([] if v else [(t.GetEnd().x, t.GetEnd().y)])
    out.append([("via" if v else "track"), sorted(ends), t.GetWidth(), t.GetLayerName() if not v else "",
                t.GetNetname()])
print(json.dumps(sorted(out)))
"""


def partly_routed_board(folder):
    """samples/rc_led with the horizontal GND track at y = 115.5 mm deleted (2 open)."""
    for name in ("rc_led.kicad_pcb", "rc_led.kicad_pro"):
        shutil.copy(os.path.join(ROOT, "samples", "rc_led", name), folder)
    path = os.path.join(folder, "rc_led.kicad_pcb")
    m = pcb_model.PcbModel.load(path)
    gone = [s["uuid"] for s in m.items()["segments"]
            if s["net"] == "GND" and s["start"][1] == s["end"][1] == 115.5]
    assert len(gone) == 1
    m.delete_items(gone)
    return path


def kicad_json(snippet, *args):
    proc = common.run_in(_kicad_python(), snippet, args=args)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def wire_points(dsn_text):
    """(net, x, y) of every wire corner in a DSN's wiring section."""
    import re
    out = []
    for m in re.finditer(r"\(wire \(path \S+ [\d.]+\s+([^)]*)\)\(net ([^)]+)\)", dsn_text):
        nums = [float(n) for n in m.group(1).split()]
        out += [(m.group(2), nums[i], nums[i + 1]) for i in range(0, len(nums), 2)]
    return out


@needs_kicad
def test_the_exported_wires_end_exactly_on_the_pad_centres(work):
    """The cause of the ticket: KiCad's DSN export writes wire coordinates rounded to whole
    micrometres, but pad centres of rc_led (D1) lie on half micrometres. Freerouting only
    counts a wire as connected to a pad when it passes through the pad centre, so D1-1 and
    D1-2 looked unconnected on the finished board (2 unrouted) and the router added copper."""
    path = partly_routed_board(work)
    dsn = os.path.join(work, "x.dsn")
    ka.export_dsn(_kicad_python(), path, dsn)
    pads = kicad_json(PADS, path)
    text = open(dsn).read()
    near = 0
    for net, x, y in wire_points(text):
        for pnet, px, py in pads:
            if pnet == net and abs(px - x) < 1.0 and abs(py - y) < 1.0:
                near += 1
                assert (x, y) == (px, py), (net, x, y, px, py)
    assert near >= 6                            # the wire ends on pads were really checked


def test_snap_moves_wire_ends_on_to_the_pad_centre_of_their_own_net_only():
    text = ("(wiring\n    (wire (path F.Cu 300  110062 -113000  110062 -115500)(net GND)(type route))\n"
            "    (wire (path F.Cu 300  110062 -115500  113950 -115500)(net LED)(type route))\n  )\n")
    out = ka.snap_wires(text, [["GND", 110062.5, -113000.0], ["LED", 110062.5, -113000.0]])
    assert "110062.5 -113000  110062 -115500" in out          # GND end snapped
    assert "110062 -115500  113950 -115500" in out            # LED wire has no pad near
    assert "(type fix)" in out and "(type route)" not in out   # kept as it is by the router


def test_snap_splits_a_wire_where_another_wire_of_its_net_ends_on_it():
    text = ("(wire (path F.Cu 300  0 0  4000 0)(net A)(type route))\n"
            "(wire (path F.Cu 300  1000 2000  1000 0)(net A)(type route))\n"
            "(wire (path B.Cu 300  3000 2000  3000 0)(net A)(type route))\n"
            "(wire (path F.Cu 300  2000 2000  2000 0)(net B)(type route))")
    out = ka.snap_wires(text, [])
    assert "(path F.Cu 300  0 0  1000 0)(net A)" in out            # T of the same net and layer:
    assert "(path F.Cu 300  1000 0  4000 0)(net A)" in out         # the wire is split in two
    assert "(path B.Cu 300  3000 2000  3000 0)(net A)" in out      # other layer: nothing to split
    assert "(path F.Cu 300  2000 2000  2000 0)(net B)" in out      # other net: untouched
    assert "(type route)" not in out


def test_snap_writes_every_wire_as_single_segments():
    """The cause of the remaining open connections with Freerouting 2.5: it does not take the
    corner of a multi-point wire as a place where other wires connect (with the rc_led's
    +3V3 / GND copper it saw 2 unrouted connections that KiCad does not, and it could not
    route from the ends of existing copper). Each segment is a wire of its own."""
    text = "(wire (path F.Cu 300  0 0  1000 0  1000 500)(net A)(type route))"
    out = ka.snap_wires(text, [])
    assert "(path F.Cu 300  0 0  1000 0)(net A)(type fix)" in out
    assert "(path F.Cu 300  1000 0  1000 500)(net A)(type fix)" in out
    for m in __import__("re").finditer(r"\(wire \(path \S+ [\d.]+\s+([^)]*)\)", out):
        assert len(m.group(1).split()) == 4


def test_snap_handles_net_names_with_parentheses():
    text = ('(wire (path F.Cu 300  110062 -113000  110062 -115500)(net "Net-(D1-A)")(type route))\n'
            '(via V 110062 -113000)(net "Net-(D1-A)")(type route)')
    out = ka.snap_wires(text, [["Net-(D1-A)", 110062.5, -113000.0]])
    assert '110062.5 -113000  110062 -115500)(net "Net-(D1-A)")(type fix)' in out
    assert '(via V 110062.5 -113000)(net "Net-(D1-A)")(type fix)' in out


@needs_kicad
def test_the_exported_wires_of_rc_led_meet_end_to_end(work):
    """Every wire end of a net is an end of another wire or on a pad centre: no T-junctions."""
    path = partly_routed_board(work)
    dsn = os.path.join(work, "t.dsn")
    ka.export_dsn(_kicad_python(), path, dsn)
    text = open(dsn).read()
    wires = [(m.group(1), [float(n) for n in m.group(2).split()], m.group(3)) for m in __import__("re").finditer(
        r"\(wire \(path (\S+) [\d.]+\s+([^)]*)\)\(net ([^)]+)\)", text)]
    for layer, nums, net in wires:
        for end in ((nums[0], nums[1]), (nums[-2], nums[-1])):
            for l2, n2, net2 in wires:
                if (l2, net2) != (layer, net):
                    continue
                pts = list(zip(n2[::2], n2[1::2]))
                for a, b in zip(pts, pts[1:]):
                    on = (a[1] == b[1] == end[1] and min(a[0], b[0]) < end[0] < max(a[0], b[0])) or \
                         (a[0] == b[0] == end[0] and min(a[1], b[1]) < end[1] < max(a[1], b[1]))
                    assert not on, (net, end)


def empty_ses(folder):
    """A session without any wire: the router found nothing to add."""
    text = open(os.path.join(HERE, "data", "rc_led_routed.ses")).read()
    path = os.path.join(folder, "empty.ses")
    open(path, "w").write(text[:text.index("(network_out")] + "(network_out\n    )\n  )\n)\n")
    return path


def stub_ses(folder):
    """A session that adds a little copper (a stub on +3V3) but connects nothing of GND."""
    text = open(os.path.join(HERE, "data", "rc_led_routed.ses")).read()
    stub = ("(network_out\n      (net +3V3\n        (wire\n          (path F.Cu 2000\n"
            "            1100500 -1080000\n            1100500 -1085000\n          )\n"
            "        )\n      )\n    )\n  )\n)\n")
    path = os.path.join(folder, "stub.ses")
    open(path, "w").write(text[:text.index("(network_out")] + stub)
    return path


def drc_unconnected(folder, board):
    """Unconnected items kicad-cli pcb drc reports for a board."""
    cli = shutil.which("kicad-cli")
    report = os.path.join(folder, "drc.json")
    subprocess.run([cli, "pcb", "drc", "--format", "json", "-o", report, board],
                   capture_output=True, text=True, timeout=120)
    return len(json.load(open(report))["unconnected_items"])


needs_cli = pytest.mark.skipif(not shutil.which("kicad-cli"), reason="kicad-cli missing")


@needs_kicad
def test_a_session_import_keeps_the_copper_already_on_the_board(work):
    """ImportSpecctraSES drops every track of the board; the run must give them back."""
    path = partly_routed_board(work)
    out = os.path.join(work, "out.kicad_pcb")
    after = ka._run_json(_kicad_python(), ka.IMPORT, [path, empty_ses(work), out], "SES import")
    assert after["tracks"] == 7 and after["unconnected"] == 2
    assert after["unconnected_nets"] == ["GND"]
    assert kicad_json(COPPER, out) == kicad_json(COPPER, path)


@needs_kicad
def test_a_session_import_keeps_all_the_copper_the_session_adds(work):
    """ImportSpecctraSES deletes the board's tracks; the ends kept for comparing them must be
    copies (a reference into a deleted track dangles and made session copper vanish, which
    left a net open that the router had routed)."""
    ses = os.path.join(HERE, "data", "rc_led_gap.ses")     # Freerouting 2.5's session: 7 segments
    path = partly_routed_board(work)
    out = os.path.join(work, "out.kicad_pcb")
    after = ka._run_json(_kicad_python(), ka.IMPORT, [path, ses, out], "SES import")
    routed = kicad_json(COPPER, out)
    assert all(c in routed for c in kicad_json(COPPER, path))
    assert len(routed) == 7 + 7
    assert after["unconnected"] == 0 and after["unconnected_nets"] == []


@needs_kicad
@needs_cli
def test_a_partly_routed_board_is_completed_and_keeps_its_copper(work):
    path = partly_routed_board(work)
    before = kicad_json(COPPER, path)
    out = os.path.join(work, "routed.kicad_pcb")
    proc, report, _seen = run(work, "--preset", "balanced-2-layer", "-o", out, board=path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert report["before"]["unconnected"] == 2 and report["after"]["unconnected"] == 0
    assert report["before"]["unconnected_nets"] == ["GND"]
    assert report["after"]["unconnected_nets"] == []
    routed = kicad_json(COPPER, out)
    assert all(c in routed for c in before)
    assert drc_unconnected(work, path) == 2 and drc_unconnected(work, out) == 0


def test_drop_net_copper_removes_only_the_named_nets_wires_and_vias():
    text = ("(wire (path F.Cu 300  0 0  4000 0)(net A)(type fix))\n"
            "(wire (path F.Cu 300  0 5  4000 5)(net B)(type fix))\n"
            "(via V 10 20)(net A)(type fix)\n(via V 30 40)(net B)(type fix)\n")
    out = ka.drop_net_copper(text, ["A"])
    assert "(net A)" not in out and "(net B)" in out and out.count("(via") == 1


@needs_kicad
def test_the_router_adding_nothing_on_an_open_board_is_run_again_without_the_open_nets_copper(work):
    """Whatever keeps the real router from seeing existing copper as connected, a run that
    adds nothing while KiCad sees open connections is repeated once, those nets from scratch."""
    path = partly_routed_board(work)
    out = os.path.join(work, "routed.kicad_pcb")
    before = kicad_json(COPPER, path)
    proc, report, _seen = run(work, "--preset", "balanced-2-layer", "-o", out, board=path,
                              env={"STANDIN_SES_FIRST": empty_ses(work), "STANDIN_DSN_COPY": work})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert report["after"]["unconnected"] == 0 and report["after"]["unconnected_nets"] == []
    routed = kicad_json(COPPER, out)
    assert all(c in routed for c in before)
    first = open(os.path.join(work, "dsn-copy0")).read()
    second = open(os.path.join(work, "dsn-copy1")).read()
    assert "(net GND)(type fix)" in first and "(net GND)(type fix)" not in second


@needs_kicad
def test_a_run_that_adds_copper_but_leaves_a_net_open_is_run_again_for_that_net(work):
    path = partly_routed_board(work)
    out = os.path.join(work, "routed.kicad_pcb")
    before = kicad_json(COPPER, path)
    proc, report, _seen = run(work, "--preset", "balanced-2-layer", "-o", out, board=path,
                              env={"STANDIN_SES_FIRST": stub_ses(work), "STANDIN_DSN_COPY": work})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert report["after"]["unconnected"] == 0 and report["after"]["unconnected_nets"] == []
    assert all(c in kicad_json(COPPER, out) for c in before)
    assert "(net GND)(type fix)" not in open(os.path.join(work, "dsn-copy1")).read()


@needs_kicad
def _real_router():
    cand = os.environ.get("NETLOOM_FREEROUTING") or os.path.expanduser("~/bin/freerouting/freerouting")
    return cand if os.path.isfile(cand) and os.access(cand, os.X_OK) else None


needs_router = pytest.mark.skipif(not _real_router(), reason="Freerouting missing")


@needs_kicad
@needs_cli
@needs_router
@pytest.mark.parametrize("gap", [True, False])
def test_the_real_router_completes_a_partly_routed_board_and_adds_nothing_to_a_routed_one(work, gap):
    """The ticket's reproduction with the real Freerouting: the GND track at y = 115.5 mm
    deleted is closed (exit 0, 0 unconnected, own copper kept); the untouched board gets no
    extra copper."""
    if gap:
        path = partly_routed_board(work)
    else:
        path = os.path.join(work, "full.kicad_pcb")
        shutil.copy(os.path.join(ROOT, "samples", "rc_led", "rc_led.kicad_pcb"), path)
    before = kicad_json(COPPER, path)
    out = os.path.join(work, "routed.kicad_pcb")
    proc = subprocess.run([sys.executable, SCRIPT, path, "--preset", "balanced-2-layer", "-o", out,
                           "--freerouting", _real_router(), "--json"], capture_output=True,
                          text=True, env=dict(os.environ, NETLOOM_ROOTS=work), timeout=300)
    report = json.loads(proc.stdout)
    assert proc.returncode == 0, proc.stdout[-800:] + proc.stderr[-800:]
    assert report["before"]["unconnected"] == (2 if gap else 0) and report["after"]["unconnected"] == 0
    routed = kicad_json(COPPER, out)
    assert all(c in routed for c in before)
    assert (len(routed) > len(before)) == gap
    assert drc_unconnected(work, out) == 0


@needs_kicad
@needs_cli
@needs_router
def test_the_real_router_routes_an_eight_layer_board_and_kicad_checks_it(work):
    import agent_core
    path = unrouted_board(work, layers=8)
    eight = ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "In5.Cu", "In6.Cu", "B.Cu"]
    out = os.path.join(work, "routed.kicad_pcb")
    proc = subprocess.run([sys.executable, SCRIPT, path, "--preset", "multilayer-planes", "-o", out,
                           "--freerouting", _real_router(), "--json"], capture_output=True,
                          text=True, env=dict(os.environ, NETLOOM_ROOTS=work), timeout=600)
    report = json.loads(proc.stdout)
    assert proc.returncode == 0, proc.stdout[-800:] + proc.stderr[-800:]
    assert report["layers"] == eight and report["after"]["unconnected"] == 0
    shutil.copy(out, path)
    drc = agent_core.execute_tool(work, "run.kicad_drc", {"file": "rc_led.kicad_pcb"})
    assert "Failed to load" not in json.dumps(drc), drc


@needs_kicad
def test_an_eight_layer_board_exports_all_eight_to_the_router(work):
    unrouted_board(work, layers=8)
    proc, report, seen = run(work, "--preset", "multilayer-planes")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(report["layers"]) == 8 and report["layers"][-3:] == ["In5.Cu", "In6.Cu", "B.Cu"]
    assert "(layer_rule In6.Cu\n      (active on)" in seen["rules"]


def test_a_fully_routed_board_gets_no_extra_copper(work):
    unrouted_board(work)
    board = os.path.join(work, "full.kicad_pcb")
    shutil.copy(os.path.join(ROOT, "samples", "rc_led", "rc_led.kicad_pcb"), board)
    out = os.path.join(work, "routed.kicad_pcb")
    proc, report, _seen = run(work, "-o", out, board=board,
                              env={"STANDIN_SES": empty_ses(work)})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert report["before"]["unconnected"] == 0 and report["after"]["unconnected"] == 0
    assert kicad_json(COPPER, out) == kicad_json(COPPER, board)


def test_run_json_ignores_noise_around_the_report(monkeypatch):
    """pcbnew's SWIG leak warning / wx assert (even a non-zero exit) do not undo a complete report."""
    out = ('swig/python detected a memory leak\n{"tracks": 4, "unconnected": 0, '
           '"unconnected_nets": []}\n')
    for rc in (0, 134):
        proc = subprocess.CompletedProcess(
            [], rc, stdout=out, stderr="./src/common/stdpbase.cpp(59): assert \"traits\" failed")
        monkeypatch.setattr(common, "run_in", lambda *a, **k: proc)
        assert ka._run_json("py", "x", [], "SES import")["unconnected"] == 0


def test_run_json_still_fails_without_a_report(monkeypatch):
    proc = subprocess.CompletedProcess([], 0, stdout="only noise\n", stderr="")
    monkeypatch.setattr(common, "run_in", lambda *a, **k: proc)
    with pytest.raises(SystemExit):
        ka._run_json("py", "x", [], "SES import")
