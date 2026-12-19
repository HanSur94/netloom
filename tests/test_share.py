"""Live session sharing (share.py): the guest listener's gate.

The share opens the project to other devices, so this file is its security
review as tests: nothing without a session, roles enforced on the server,
an allowlist instead of the viewer's API, names set by the server, PIN
lockout, Host / Origin checks, and a clean end.
"""

import http.client
import json
import os
import shutil
import sys
import threading
from functools import partial
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import netloom as ev  # noqa: E402
import share  # noqa: E402
import view_api_v1 as api  # noqa: E402

SCH = "rc_led.kicad_sch"


@pytest.fixture()
def host(monkeypatch, tmp_path):
    proj = str(tmp_path / "share")
    os.makedirs(proj)
    for name in ("rc_led.kicad_sch", "rc_led.kicad_pcb", "rc_led.kicad_pro"):
        shutil.copy(os.path.join(ROOT, "samples", "rc_led", name), proj)
    dist = str(tmp_path / "v6-dist")
    os.makedirs(dist)
    with open(os.path.join(dist, "index.html"), "w") as fh:
        fh.write("<!doctype html><title>client</title>")
    monkeypatch.setattr(api, "V6_DIST", dist)
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH",
                       str(tmp_path / "share-settings" / "settings.json"))
    viewer = SimpleNamespace(project_dir=proj)
    srv = ev.http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(ev.Handler, directory=proj, viewer=viewer))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    ns = SimpleNamespace(port=srv.server_address[1], proj=proj, viewer=viewer)
    yield ns
    share.stop()
    srv.shutdown()


def start(host, role="view", hours=1):
    return share.start(ev.Handler, host.viewer, host.proj, role=role, hours=hours,
                       address="127.0.0.1")


def call(port, method, path, body=None, cookie=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        hdrs.setdefault("Content-Type", "application/json")
    if cookie:
        hdrs["Cookie"] = "%s=%s" % (share.COOKIE, cookie)
    conn.request(method, path, body=data, headers=hdrs)
    res = conn.getresponse()
    raw = res.read()
    try:
        out = json.loads(raw)
    except ValueError:
        out = raw.decode("utf-8", "replace")
    return res.status, out, res


def join(live, role, name="Ada"):
    pin = next(a["pin"] for a in live.public(with_qr=False)["access"] if a["role"] == role)
    status, out, res = call(live.port, "POST", "/share/join", {"pin": pin, "name": name})
    assert status == 200 and out["ok"], out
    cookie = res.getheader("Set-Cookie")
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
    return cookie.split(";")[0].split("=", 1)[1]


def wire(n=0):
    return {"file": SCH, "commands": [{"op": "add-wire", "points": [[10 + n, 200], [20 + n, 200]]}]}


# ---- nothing without a session -------------------------------------------- #

def test_without_a_session_only_the_join_page_is_served(host):
    live = start(host)
    status, page, _ = call(live.port, "GET", "/")
    assert status == 200 and "Join the Netloom session" in page
    for path in ("/api/v1/project", "/api/v1/sch?file=" + SCH, "/api/v1/settings",
                 "/api/v1/events", "/api/v1/share", "/status.json", "/files.json", "/git.json",
                 "/" + SCH, "/v6/assets/app.js", "/assets/app.js", "/pdfjs/x.wasm"):
        status, out, _ = call(live.port, "GET", path)
        assert status == 401, (path, status, out)
        assert "kicad_sch" not in json.dumps(out)
    status, _, _ = call(live.port, "POST", "/api/v1/sch/commands", wire())
    assert status == 401


def test_a_wrong_pin_is_refused_and_repeated_tries_lock_the_address_out(host):
    live = start(host)
    for _ in range(share.PIN_TRIES):
        status, out, _ = call(live.port, "POST", "/share/join", {"pin": "000000x"})
        assert status == 403 and "not right" in out["reason"]
    good = live.public(with_qr=False)["access"][0]["pin"]
    status, out, _ = call(live.port, "POST", "/share/join", {"pin": good})
    assert status == 429                       # even the right PIN waits now


def test_many_wrong_pins_overall_stop_the_share():
    live = share.Share("view", 1, "127.0.0.1", 1)
    with pytest.raises(share.ShareError):
        for i in range(share.PIN_FAILS_MAX + 1):
            try:
                live.join("10.0.0.%d" % (i % 250), pin="nope")
            except share.ShareError as exc:
                if exc.status == 410:
                    raise
    assert live.expired()


def test_the_link_token_joins_with_the_role_of_its_pin(host):
    live = start(host, role="comment")
    link = live.public(with_qr=False)["access"][0]["link"]
    status, _, res = call(live.port, "GET", link[len(live.base_url()):])
    assert status == 303 and res.getheader("Location") == "/"
    cookie = res.getheader("Set-Cookie").split(";")[0].split("=", 1)[1]
    status, me, _ = call(live.port, "GET", "/api/v1/share/me", cookie=cookie)
    assert status == 200 and me["role"] == "comment" and me["guest"] is True
    status, _, _ = call(live.port, "GET", "/join/not-the-token")
    assert status == 403


# ---- roles ----------------------------------------------------------------- #

def test_a_viewer_reads_the_design_and_cannot_change_it(host):
    live = start(host, role="view")
    cookie = join(live, "view")
    status, out, _ = call(live.port, "GET", "/api/v1/sch?file=" + SCH, cookie=cookie)
    assert status == 200 and out["document"]["symbols"]
    before = open(os.path.join(host.proj, SCH), "rb").read()
    for path, body in (("/api/v1/sch/commands", wire()),
                       ("/api/v1/pcb/commands", {"commands": [{"op": "undo"}]}),
                       ("/api/v1/sch/commands",
                        {"file": SCH, "commands": [{"op": "add-comment", "anchors": ["x"], "text": "hi"}]})):
        status, out, _ = call(live.port, "POST", path, body, cookie=cookie)
        assert status == 403, (path, out)
    assert open(os.path.join(host.proj, SCH), "rb").read() == before


def test_a_commenter_may_comment_and_nothing_else(host):
    live = start(host, role="comment")
    cookie = join(live, "comment")
    _, doc, _ = call(live.port, "GET", "/api/v1/sch?file=" + SCH, cookie=cookie)
    anchor = doc["document"]["symbols"][0]["uuid"]
    status, out, _ = call(live.port, "POST", "/api/v1/sch/commands",
                          {"file": SCH, "commands": [{"op": "add-comment", "anchors": [anchor], "text": "check this"}]},
                          cookie=cookie)
    assert status == 200 and out["document"]["comments"][0]["thread"][0]["text"] == "check this"
    status, out, _ = call(live.port, "POST", "/api/v1/sch/commands", wire(), cookie=cookie)
    assert status == 403 and "comments only" in out["reason"]
    # a comment op cannot carry an edit along in the same batch
    mixed = {"file": SCH, "commands": [{"op": "comment-reply", "id": "x", "text": "y"}, wire()["commands"][0]]}
    status, _, _ = call(live.port, "POST", "/api/v1/sch/commands", mixed, cookie=cookie)
    assert status == 403
    status, _, _ = call(live.port, "POST", "/api/v1/pcb/commands", {"commands": [{"op": "undo"}]}, cookie=cookie)
    assert status == 403


def test_an_editor_edits_as_a_user_and_still_sees_only_the_allowlist(host):
    live = start(host, role="edit")
    cookie = join(live, "edit", name="Grace")
    body = dict(wire(), actor="agent")          # a guest cannot pose as the agent
    status, out, _ = call(live.port, "POST", "/api/v1/sch/commands", body, cookie=cookie)
    assert status == 200 and out["ok"]
    import file_history
    newest = file_history.list_versions(host.proj, SCH)[0]
    assert newest["author"] == "user"
    for method, path, payload in (
            ("GET", "/api/v1/settings", None), ("GET", "/api/v1/projects", None),
            ("GET", "/api/v1/chat?channel=main", None), ("GET", "/api/v1/git/status", None),
            ("GET", "/api/v1/history?file=" + SCH, None), ("GET", "/api/v1/share", None),
            ("GET", "/api/v1/autosave", None), ("GET", "/status.json", None),
            ("GET", "/" + SCH, None), ("GET", "/legacy", None),
            ("POST", "/api/v1/settings", {"model": "x"}),
            ("POST", "/api/v1/chat/send", {"text": "hi", "channel": "main", "mode": "agent"}),
            ("POST", "/api/v1/project/open", {"path": "/"}),
            ("POST", "/api/v1/git/init", {}), ("POST", "/api/v1/git/commit", {"message": "x"}),
            ("POST", "/api/v1/history/restore", {"file": SCH, "ts": "x"}),
            ("POST", "/api/v1/import/foreign", {"path": "/etc/hosts"}),
            ("POST", "/api/v1/parts/import", {"lcsc": "C1"}),
            ("POST", "/api/v1/share/start", {"role": "edit"}), ("POST", "/api/v1/share/stop", {}),
            ("POST", "/send", {"text": "x"}), ("POST", "/run", {"tool": "drc"}),
            ("POST", "/model-edit", {}), ("POST", "/project/new", {"name": "x"})):
        status, out, _ = call(live.port, method, path, payload, cookie=cookie)
        assert status == 403, (method, path, status, out)
    status, _, _ = call(live.port, "PUT", "/api/v1/sch/commands", wire(), cookie=cookie)
    assert status == 405


def test_presence_is_posted_under_the_session_name(host):
    live = start(host, role="view")
    cookie = join(live, "view", name="Ada")
    status, _, _ = call(live.port, "POST", "/api/v1/presence",
                        {"actor": "you", "file": SCH, "at": [1, 2],
                         "view": {"ws": "sch", "box": [0, 0, 10, 10]}}, cookie=cookie)
    assert status == 200
    rows = api.presence_list()
    mine = [r for r in rows if r.get("file") == SCH]
    assert [r["actor"] for r in mine] == ["Ada"] and mine[0]["role"] == "view"
    assert mine[0]["view"] == {"ws": "sch", "box": [0.0, 0.0, 10.0, 10.0]}
    api.set_presence({"actor": "Ada", "leave": True})


def test_two_guests_with_one_name_get_distinct_names():
    live = share.Share("view", 1, "127.0.0.1", 1)
    pin = live.public(with_qr=False)["access"][0]["pin"]
    names = [live.join("10.0.0.%d" % i, pin=pin, name="Ada")[1]["name"] for i in range(3)]
    assert names == ["Ada", "Ada 2", "Ada 3"]
    assert live.join("10.0.0.9", pin=pin, name="<script>")[1]["name"] == "Guest"
    assert live.join("10.0.0.8", pin=pin, name="you")[1]["name"] == "you 2"


# ---- requests from elsewhere ----------------------------------------------- #

def test_host_header_and_origin_are_checked(host):
    live = start(host, role="edit")
    cookie = join(live, "edit")
    status, out, _ = call(live.port, "GET", "/api/v1/project", cookie=cookie,
                          headers={"Host": "evil.example:%d" % live.port})
    assert status == 403 and "Host" in out["reason"]
    status, out, _ = call(live.port, "POST", "/api/v1/sch/commands", wire(), cookie=cookie,
                          headers={"Origin": "http://evil.example"})
    assert status == 403 and "cross-site" in out["reason"]
    status, _, _ = call(live.port, "POST", "/api/v1/sch/commands", wire(1), cookie=cookie,
                        headers={"Origin": live.base_url()})
    assert status == 200


def test_the_hosts_own_listener_controls_the_share_and_guests_cannot(host):
    status, out, _ = call(host.port, "POST", "/api/v1/share/start", {"role": "view", "hours": 1})
    # no LAN in a test sandbox is a clean 503, a LAN gives a running share
    assert status in (200, 503), out
    share.stop()
    live = start(host, role="edit")
    status, out, _ = call(host.port, "GET", "/api/v1/share")
    assert status == 200 and out["active"] and out["access"][0]["role"] == "edit"
    assert len(out["access"][0]["pin"]) == 6
    status, me, _ = call(host.port, "GET", "/api/v1/share/me")
    assert me == {"ok": True, "guest": False, "role": "host", "shared": True}
    status, out, _ = call(host.port, "POST", "/api/v1/share/access", {"role": "view"})
    assert status == 200 and {a["role"] for a in out["access"]} == {"view", "edit"}
    cookie = join(live, "view", name="Ada")
    status, out, _ = call(host.port, "POST", "/api/v1/share/kick", {"name": "Ada"})
    assert status == 200 and out["guests"] == []
    status, _, _ = call(live.port, "GET", "/api/v1/project", cookie=cookie)
    assert status == 401
    # a web page of another site cannot start or stop a share
    status, _, _ = call(host.port, "POST", "/api/v1/share/stop", {}, headers={"Origin": "http://evil.example"})
    assert status == 403


# ---- the end --------------------------------------------------------------- #

def test_stop_ends_every_session_and_closes_the_listener(host):
    live = start(host, role="view")
    cookie = join(live, "view")
    port = live.port
    assert call(port, "GET", "/api/v1/project", cookie=cookie)[0] == 200
    share.stop()
    assert live.session(cookie) is None and share.current() is None
    with pytest.raises(OSError):
        for _ in range(50):                   # the accept loop winds down within a moment
            call(port, "GET", "/api/v1/project", cookie=cookie)
            threading.Event().wait(0.05)


def test_a_share_expires_by_itself_and_only_one_runs_at_a_time(host):
    live = start(host, role="view", hours=1)
    with pytest.raises(share.ShareError, match="already shared"):
        start(host)
    pin = live.public(with_qr=False)["access"][0]["pin"]
    with pytest.raises(share.ShareError) as err:
        live.join("10.0.0.1", pin=pin, now=live.expires + 1)
    assert err.value.status == 410
    assert live.expired(live.expires + 1)
    for bad in ({"role": "admin"}, {"hours": 0}, {"hours": 100}, {"hours": True}):
        with pytest.raises(share.ShareError):
            share.Share(bad.get("role", "view"), bad.get("hours", 1), "127.0.0.1", 1)


def test_roles_are_ordered_and_the_qr_code_is_optional():
    assert share.may("edit", "comment") and share.may("comment", "view") and share.may("view", "view")
    assert not share.may("view", "comment") and not share.may("comment", "edit")
    assert not share.may("root", "view") and not share.may("edit", "root")
    svg = share.qr_svg("http://192.168.1.20:5555/join/abc")
    assert svg == "" or svg.lstrip().startswith("<svg")


# ---- sharing over the tailnet (TLS) ---------------------------------------- #

import datetime  # noqa: E402
import ipaddress  # noqa: E402
import ssl  # noqa: E402
import subprocess  # noqa: E402

FIXTURES = os.path.join(ROOT, "tests", "fixtures", "share")
DNS = "mybox.tail1234.ts.net"
UNAVAILABLE = "Install Tailscale (tailscale.com) and sign in to share beyond your network"


def _self_signed(tmp_path):
    from cryptography import x509  # in requirements-test.txt: a missing package must fail, not skip
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                         content_commitment=False, key_encipherment=False,
                                         data_encipherment=False, key_agreement=False,
                                         encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                           critical=False)
            .sign(key, hashes.SHA256()))
    cert_pem = tmp_path / "stub-cert.pem"
    key_pem = tmp_path / "stub-key.pem"
    cert_pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_pem.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                          serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    return str(cert_pem), str(key_pem)


def _stub(tmp_path, monkeypatch, status="tailscale-status.json", cert_error=None):
    """A `tailscale` for share.py: status prints a fixture, cert writes a self-signed pair or fails.
    Faked in-process (no script to exec), so no runner's exec or PATH quirks can matter."""
    cert_pem, key_pem = _self_signed(tmp_path)

    def run(args, **kwargs):
        if args[1:3] == ["status", "--json"]:
            with open(os.path.join(FIXTURES, status)) as fh:
                return subprocess.CompletedProcess(args, 0, fh.read(), "")
        if args[1] == "cert":
            if cert_error:
                return subprocess.CompletedProcess(args, 1, "", cert_error)
            shutil.copy(cert_pem, args[args.index("--cert-file") + 1])
            shutil.copy(key_pem, args[args.index("--key-file") + 1])
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, 2, "", "")

    monkeypatch.setattr(share, "subprocess", SimpleNamespace(run=run, SubprocessError=subprocess.SubprocessError))
    monkeypatch.setattr(share.shutil, "which", lambda name: "/stub/tailscale" if name == "tailscale" else None)
    return cert_pem


@pytest.fixture()
def tailnet(host, monkeypatch, tmp_path):
    host.cert = _stub(tmp_path, monkeypatch)
    monkeypatch.setenv("NETLOOM_TLS_DIR", str(tmp_path / "tls"))
    return host


def tconn(port, cert):
    ctx = ssl.create_default_context(cafile=cert)
    ctx.check_hostname = False
    ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT  # Python 3.13+ defaults to strict; the stub cert is throwaway
    return http.client.HTTPSConnection("127.0.0.1", port, timeout=10, context=ctx)


def tcall(port, method, path, body=None, cookie=None, headers=None, cert=None):
    conn = tconn(port, cert)
    hdrs = {"Host": "%s:%d" % (DNS, port)}
    hdrs.update(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        hdrs.setdefault("Content-Type", "application/json")
    if cookie:
        hdrs["Cookie"] = "%s=%s" % (share.COOKIE, cookie)
    conn.request(method, path, body=data, headers=hdrs)
    res = conn.getresponse()
    raw = res.read()
    try:
        out = json.loads(raw)
    except ValueError:
        out = raw.decode("utf-8", "replace")
    return res.status, out, res


def api_start(host, **body):
    return call(host.port, "POST", "/api/v1/share/start", dict({"role": "edit"}, **body))


def test_tailnet_start_gives_an_https_link_on_the_dns_name(tailnet):
    status, out, _ = api_start(tailnet, network="tailnet")
    assert status == 200, out
    port = share.current().port
    assert out["url"] == "https://%s:%d" % (DNS, port)
    assert out["access"][0]["link"].startswith("https://%s:%d/join/" % (DNS, port))
    assert out["network"] == "tailnet"
    status, page, _ = tcall(port, "GET", "/", cert=tailnet.cert)
    assert status == 200 and "Join the Netloom session" in page


def test_tailnet_cookie_is_secure_and_the_guest_reads_over_tls(tailnet):
    api_start(tailnet, network="tailnet")
    live = share.current()
    pin = live.public(with_qr=False)["access"][0]["pin"]
    status, out, res = tcall(live.port, "POST", "/share/join", {"pin": pin, "name": "Ada"},
                             headers={"Origin": "https://%s:%d" % (DNS, live.port)}, cert=tailnet.cert)
    assert status == 200, out
    cookie_header = res.getheader("Set-Cookie")
    for flag in ("Secure", "HttpOnly", "SameSite=Strict"):
        assert flag in cookie_header
    cookie = cookie_header.split(";")[0].split("=", 1)[1]
    for path in ("/api/v1/project", "/api/v1/sch"):
        status, _, _ = tcall(live.port, "GET", path, cookie=cookie, cert=tailnet.cert)
        assert status == 200, path
    conn = tconn(live.port, tailnet.cert)
    conn.request("GET", "/api/v1/events", headers={"Host": "%s:%d" % (DNS, live.port),
                                                    "Cookie": "%s=%s" % (share.COOKIE, cookie)})
    res = conn.getresponse()
    assert res.status == 200 and "text/event-stream" in res.getheader("Content-Type")
    conn.close()


def test_tailnet_wrong_pin_then_lockout(tailnet):
    api_start(tailnet, network="tailnet")
    live = share.current()
    good = live.public(with_qr=False)["access"][0]["pin"]
    bad = "000000" if good != "000000" else "111111"
    for _ in range(share.PIN_TRIES):
        status, _, _ = tcall(live.port, "POST", "/share/join", {"pin": bad}, cert=tailnet.cert)
        assert status == 403
    status, _, _ = tcall(live.port, "POST", "/share/join", {"pin": good}, cert=tailnet.cert)
    assert status == 429


def test_tailnet_host_origin_and_plain_http_are_refused(tailnet):
    api_start(tailnet, network="tailnet")
    live = share.current()
    status, _, _ = tcall(live.port, "GET", "/", headers={"Host": "127.0.0.1:%d" % live.port},
                         cert=tailnet.cert)
    assert status == 403
    status, _, _ = tcall(live.port, "POST", "/share/join", {"pin": "1"},
                         headers={"Origin": "http://%s:%d" % (DNS, live.port)}, cert=tailnet.cert)
    assert status == 403
    conn = http.client.HTTPConnection("127.0.0.1", live.port, timeout=5)
    try:
        conn.request("GET", "/", headers={"Host": "%s:%d" % (DNS, live.port)})
        got = conn.getresponse().read()
    except (OSError, http.client.HTTPException):
        got = b""
    assert b"Join the Netloom session" not in got


def test_refused_post_body_is_drained_so_the_refusal_arrives(tailnet):
    api_start(tailnet, network="tailnet")
    live = share.current()
    for _ in range(10):
        status, out, _ = tcall(live.port, "POST", "/share/join", {"pin": "1" * 4000},
                               headers={"Origin": "http://evil.example"}, cert=tailnet.cert)
        assert status == 403 and out["reason"] == "cross-site write refused"


def test_tailnet_unavailable_without_tailscale(host, monkeypatch, tmp_path):
    monkeypatch.setattr(share.shutil, "which", lambda name: None)
    status, out, _ = api_start(host, network="tailnet")
    assert status == 503 and out["reason"] == UNAVAILABLE
    status, out, _ = call(host.port, "GET", "/api/v1/share")
    assert out["tailnet"] == {"available": False, "reason": UNAVAILABLE}
    assert share.current() is None


def test_tailnet_unavailable_when_signed_out(host, monkeypatch, tmp_path):
    _stub(tmp_path, monkeypatch, status="tailscale-signed-out.json")
    status, out, _ = api_start(host, network="tailnet")
    assert status == 503 and out["reason"] == UNAVAILABLE


def test_tailnet_available_is_reported(tailnet):
    status, out, _ = call(tailnet.port, "GET", "/api/v1/share")
    assert out["tailnet"] == {"available": True, "reason": ""}


def test_tailnet_cert_failure_names_tailscales_error_and_leaves_no_listener(host, monkeypatch, tmp_path):
    _stub(tmp_path, monkeypatch, cert_error="HTTPS not enabled\n")
    monkeypatch.setenv("NETLOOM_TLS_DIR", str(tmp_path / "tls"))
    status, out, _ = api_start(host, network="tailnet")
    assert status == 503
    assert out["reason"].index("HTTPS not enabled") < out["reason"].index(
        "Turn on HTTPS in your tailnet's DNS settings")
    assert share.current() is None


def test_unknown_network_is_400_and_lan_stays_plain_http(host):
    status, out, _ = api_start(host, network="wifi")
    assert status == 400
    live = start(host)
    assert live.base_url().startswith("http://")
    pin = live.public(with_qr=False)["access"][0]["pin"]
    _, _, res = call(live.port, "POST", "/share/join", {"pin": pin})
    assert "Secure" not in res.getheader("Set-Cookie")
