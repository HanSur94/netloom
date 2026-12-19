"""Stored simulation results: store, summary, downsampling, CSV and the HTTP routes."""

import http.client
import json
import math
import os
import re
import sys
import tempfile
import threading
from functools import partial
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import netloom as ev  # noqa: E402
import sim_results as sr  # noqa: E402


def wave(fn, n=2000, t_end=1.0):
    xs = [t_end * i / (n - 1) for i in range(n)]
    return {"ok": True, "analysis": "tran", "measures": {}, "errors": [], "summary": "",
            "op": None, "x": {"name": "time", "values": xs, "unit": "s", "log": False},
            "traces": [{"name": "v(out)", "unit": "V", "values": [fn(t) for t in xs]}]}


def period_of(result):
    return sr.summarize(result)[0]["period"]


@pytest.fixture()
def proj(tmp_path):
    return str(tmp_path)


def test_store_lifecycle(proj):
    rid = sr.create(proj)
    assert re.fullmatch(r"sr-[0-9a-f]{12}", rid)
    path = os.path.join(proj, ".netloom", "sim-results", rid + ".json")
    assert json.load(open(path))["state"] == "running"
    sr.mark_done(proj, rid, wave(math.sin, 10))
    rec = sr.read(proj, rid)
    assert rec["state"] == "done" and rec["result"]["analysis"] == "tran"
    sr.mark_failed(proj, rid, "boom")
    rec = sr.read(proj, rid)
    assert rec["state"] == "failed" and rec["error"] == "boom" and "result" not in rec
    assert os.listdir(os.path.dirname(path)) == [rid + ".json"]      # no temp files left


def test_read_refuses_foreign_ids(proj):
    assert sr.read(proj, "../x") is None
    assert sr.read(proj, "sr-" + "0" * 12) is None


def test_period_sine_and_square():
    f = 7.0
    assert period_of(wave(lambda t: math.sin(2 * math.pi * f * t))) == pytest.approx(1 / f, rel=0.05)
    sq = wave(lambda t: 5.0 if (t * f) % 1 < 0.5 else 0.0, n=5000)
    assert period_of(sq) == pytest.approx(1 / f, rel=0.05)


def test_period_null_cases():
    assert period_of(wave(lambda t: 3.0)) is None
    assert period_of(wave(lambda t: 1.0 if t > 0.5 else 0.0)) is None
    ac = wave(math.sin)
    ac["analysis"] = "ac"
    assert period_of(ac) is None
    ac2 = wave(lambda t: math.sin(40 * t))
    ac2["analysis"] = "dc"
    assert period_of(ac2) is None


def test_summary_values_units_and_op():
    res = wave(lambda t: t)
    res["traces"][0]["unit"] = None
    res["traces"].append({"name": "x", "unit": "V", "values": [None, 2.0, float("nan"), 4.0]})
    s = sr.summarize(res)
    assert s[0]["unit"] == "" and s[0]["min"] == 0 and s[0]["max"] == 1
    assert s[0]["mean"] == pytest.approx(0.5)
    assert (s[1]["min"], s[1]["max"], s[1]["mean"]) == (2.0, 4.0, 3.0)
    op = {"analysis": "op", "x": None, "traces": [], "op": {"v(a)": 1.5, "i(v1)": -0.001}}
    s = sr.summarize(op)
    assert [e["name"] for e in s] == ["v(a)", "i(v1)"]
    assert s[0]["mean"] == 1.5 and s[1]["unit"] == "A" and s[0]["period"] is None


def test_downsample_keeps_extremes_and_peaks():
    n = 20000
    res = wave(lambda t: math.sin(2 * math.pi * 10 * t), n=n)
    res["traces"][0]["values"][12345] = 3.0              # a lone spike
    res["traces"].append({"name": "v(b)", "unit": "V", "values": [i * 1.0 for i in range(n)]})
    out = sr.downsample(res)
    xs = out["x"]["values"]
    assert len(xs) <= sr.MAX_POINTS
    assert all(len(t["values"]) == len(xs) for t in out["traces"])
    assert xs[0] == res["x"]["values"][0] and xs[-1] == res["x"]["values"][-1]
    for full, cut in zip(res["traces"], out["traces"]):
        assert min(cut["values"]) == min(full["values"]) and max(cut["values"]) == max(full["values"])
        assert cut["values"][0] == full["values"][0] and cut["values"][-1] == full["values"][-1]
    # points stay aligned: each kept x maps to the original value
    pos = {x: i for i, x in enumerate(res["x"]["values"])}
    assert all(res["traces"][0]["values"][pos[x]] == v
               for x, v in zip(xs, out["traces"][0]["values"]))
    # 10 cycles = 20 peaks, all kept
    full = res["traces"][0]["values"]
    peaks = [i for i in range(1, n - 1) if full[i] > 0.99 and full[i] >= full[i - 1] and full[i] >= full[i + 1]]
    assert len(peaks) >= 10 and {res["x"]["values"][i] for i in peaks} <= set(xs)


def test_downsample_small_result_unchanged():
    res = wave(math.sin, n=500)
    assert sr.downsample(res) == res


def test_csv_tran_and_op():
    res = wave(lambda t: t, n=5)
    res["traces"].append({"name": "i(r1)", "unit": "A", "values": [1, 2, None, 4, 5]})
    lines = sr.to_csv(res).splitlines()
    assert lines[0] == "time (s),v(out) (V),i(r1) (A)"
    assert len(lines) == 6 and lines[3].endswith(",")
    op = {"x": None, "traces": [], "op": {"v(a)": 1.5, "i(v1)": 2.0}}
    assert sr.to_csv(op).splitlines() == ["v(a) (V),i(v1) (A)", "1.5,2.0"]


# ---- http ------------------------------------------------------------------- #

@pytest.fixture(scope="module")
def server(tmp_path_factory):
    # One server for the whole module: result ids are random, so tests do not clash,
    # and starting/stopping a server per parametrized case cost ~0.5 s each.
    proj = str(tmp_path_factory.mktemp("simres"))
    viewer = SimpleNamespace(project_dir=proj)
    srv = ev.http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(ev.Handler, directory=proj, viewer=viewer))
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05},
                              daemon=True)
    thread.start()
    yield SimpleNamespace(port=srv.server_address[1], proj=proj)
    srv.shutdown()
    srv.server_close()
    thread.join(timeout=5)
    assert not thread.is_alive()


def get(srv, path):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    conn.request("GET", path)
    res = conn.getresponse()
    return res.status, res.getheader("Content-Type"), res.read()


def test_routes(server):
    pending = sr.create(server.proj)
    rid = sr.create(server.proj)
    sr.mark_done(server.proj, rid, wave(math.sin, n=3000))
    bad = sr.create(server.proj)
    sr.mark_failed(server.proj, bad, "no ground")

    code, _, body = get(server, "/api/v1/sim/results/" + pending)
    assert code == 200 and json.loads(body)["state"] == "running"
    code, _, body = get(server, "/api/v1/sim/results/" + bad)
    assert json.loads(body)["error"] == "no ground"
    code, _, body = get(server, "/api/v1/sim/results/" + rid)
    full = json.loads(body)
    assert code == 200 and full["state"] == "done" and len(full["result"]["x"]["values"]) == 3000
    code, _, body = get(server, "/api/v1/sim/results/%s/downsampled" % rid)
    small = json.loads(body)["result"]
    assert code == 200 and len(small["x"]["values"]) <= sr.MAX_POINTS
    for suffix in (".csv", "/csv"):
        code, ctype, body = get(server, "/api/v1/sim/results/%s%s" % (rid, suffix))
        assert code == 200 and ctype.startswith("text/csv")
        lines = body.decode().splitlines()
        assert lines[0] == "time (s),v(out) (V)" and len(lines) == 3001


@pytest.mark.parametrize("tail", [
    "sr-000000000000", "..", "../sr-000000000000", "%2e%2e/%2e%2e/secret",
    "sr-000000000000/../x", "sr-%2e%2e", "a%5Cb", "a\\b", "sr-000000000000x",
    "sr-" + "0" * 400, "", "sr-0000000000000.json"])
@pytest.mark.parametrize("suffix", ["", "/downsampled", ".csv", "/csv"])
def test_bad_ids_are_404(server, tail, suffix):
    secret = os.path.join(server.proj, ".netloom", "secret.json")
    os.makedirs(os.path.dirname(secret), exist_ok=True)
    open(secret, "w").write("{}")
    code, _, _ = get(server, "/api/v1/sim/results/" + tail + suffix)
    assert code == 404


def test_csv_of_unfinished_result_is_404(server):
    rid = sr.create(server.proj)
    assert get(server, "/api/v1/sim/results/%s.csv" % rid)[0] == 404


def test_old_sim_routes_still_dispatch(server):
    code, _, body = get(server, "/api/v1/sim/decks")
    assert code == 200 and json.loads(body)["ok"]
