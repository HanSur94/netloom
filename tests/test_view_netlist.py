"""GET /api/v1/sch/netlist: kicad-cli netlist export into a temp folder."""
import hashlib
import http.client
import json
import os
import stat
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts", "netloom"))
import kicad_netlist  # noqa: E402
import view_api_v1 as api  # noqa: E402
from test_view_api_v1 import get, server  # noqa: E402,F401

# stands in for kicad-cli: logs its arguments, writes the netlist to --output
FAKE_CLI = """#!%(py)s
import sys, time
args = sys.argv[1:]
open(%(log)r, "w").write("\\n".join(args))
out = args[args.index("--output") + 1]
time.sleep(%(delay)s)
%(body)s
"""
WRITE = 'open(out, "wb").write(b"NETLIST " + args[args.index("--format") + 1].encode())'


@pytest.fixture()
def fake_cli(tmp_path, monkeypatch):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    log = str(tmp_path / "args.log")

    def make(body=WRITE, delay=0):
        path = tmp_path / "kicad-cli"
        path.write_text(FAKE_CLI % {"py": sys.executable, "log": log, "delay": delay, "body": body})
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
        monkeypatch.setattr(api, "find_tool", lambda name: str(path))
    make.scratch = scratch
    make.log = log
    return make


def fetch(srv, path):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    conn.request("GET", path)
    res = conn.getresponse()
    return res.status, dict(res.getheaders()), res.read()


def snapshot(proj):
    out = {}
    for d, _, files in os.walk(proj):
        for f in files:
            p = os.path.join(d, f)
            with open(p, "rb") as fh:
                out[p] = (hashlib.md5(fh.read()).hexdigest(), os.stat(p).st_mtime_ns)
    return out


def reason(body):
    return json.loads(body)["reason"]


@pytest.mark.parametrize("fmt", sorted(kicad_netlist.EXT))
def test_every_format_downloads_as_attachment(server, fake_cli, fmt):
    fake_cli()
    code, headers, data = fetch(server, "/api/v1/sch/netlist?file=rc_led.kicad_sch&format=" + fmt)
    assert code == 200
    assert data == b"NETLIST " + fmt.encode()
    assert headers["Content-Disposition"] == 'attachment; filename="rc_led.%s"' % kicad_netlist.EXT[fmt]


def test_defaults_to_kicadsexpr_and_root_schematic(server, fake_cli):
    fake_cli()
    code, headers, data = fetch(server, "/api/v1/sch/netlist")
    assert code == 200 and data == b"NETLIST kicadsexpr"
    assert 'filename="rc_led.net"' in headers["Content-Disposition"]


def test_cli_gets_the_project_schematic_path(server, fake_cli):
    fake_cli()
    fetch(server, "/api/v1/sch/netlist?file=rc_led.kicad_sch")
    with open(fake_cli.log) as fh:
        args = fh.read().split("\n")
    assert os.path.realpath(args[-1]) == os.path.realpath(os.path.join(server.proj, "rc_led.kicad_sch"))


def test_unknown_format_is_400_listing_formats(server, fake_cli):
    fake_cli()
    status, _, body = get(server, "/api/v1/sch/netlist?format=nope")
    assert status == 400
    assert all(f in reason(body) for f in kicad_netlist.EXT)
    assert not os.path.exists(fake_cli.log)


@pytest.mark.parametrize("rel", ["../x.kicad_sch", "rc_led.kicad_pcb", "rc_led.kicad_pro", "nope.kicad_sch"])
def test_bad_file_is_refused_without_calling_cli(server, fake_cli, rel):
    fake_cli()
    status, _, _ = get(server, "/api/v1/sch/netlist?file=" + rel)
    assert 400 <= status < 500
    assert not os.path.exists(fake_cli.log)


@pytest.mark.parametrize("body,word", [
    ("sys.exit(3)", "failed"),
    ("pass", "empty"),
    ('open(out, "wb").write(b"")', "empty"),
])
def test_cli_failures_name_the_case(server, fake_cli, body, word):
    fake_cli(body=body)
    code, headers, data = fetch(server, "/api/v1/sch/netlist")
    assert code >= 500 and word in reason(data)
    assert "Content-Disposition" not in headers


def test_timeout(server, fake_cli, monkeypatch):
    fake_cli(delay=3)
    monkeypatch.setattr(api, "NETLIST_TIMEOUT", 0.5)
    status, _, data = get(server, "/api/v1/sch/netlist")
    assert status >= 500 and "timed out" in reason(data)


def test_missing_cli(server, fake_cli, monkeypatch):
    monkeypatch.setattr(api, "find_tool", lambda name: None)
    status, _, data = get(server, "/api/v1/sch/netlist")
    assert status >= 500 and "missing" in reason(data)


@pytest.mark.parametrize("body", [WRITE, "sys.exit(3)", "pass"])
def test_project_untouched_and_temp_removed(server, fake_cli, body):
    fake_cli(body=body)
    before = snapshot(server.proj)
    get(server, "/api/v1/sch/netlist")
    assert snapshot(server.proj) == before
    assert os.listdir(fake_cli.scratch) == []
