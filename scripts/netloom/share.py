"""Share a live session on the local network: PIN or link, roles, follow.

The viewer itself listens on 127.0.0.1 only and that does not change. Sharing
opens a second listener on one LAN address of this machine, on its own port.
Everything a guest may do goes through that listener, and that listener is
strict:

  - nothing but the join page is served without a session; a session comes
    from the PIN (typed) or the link token (URL / QR code), both random and
    valid only while the share runs
  - a session has one role: view, comment or edit. The role is checked here,
    on the server, for every request; the client only hides what would fail
  - guests get an allowlist of endpoints, not the viewer's API: the design
    documents, the event stream, presence, the 3D export, and (by role) the
    edit commands. Settings, the agent chat, other projects, git, imports,
    exports, history and every legacy endpoint are never reachable
  - a guest's name is set by the server from the session, so presence and
    edits cannot be posted under another name
  - wrong PINs are counted per address; too many lock that address out, and
    too many overall stop the share
  - the share ends after a time limit, or when the host stops it; that closes
    the listener and drops every session

On the local network ("lan", the default) there is no TLS: the PIN and the
session cookie cross the network in clear text. Share only on a network you
trust (the dialog says so).

"tailnet" shares beyond the local network through Tailscale. The listener
binds to this machine's tailnet IPv4 and speaks TLS with a certificate from
`tailscale cert` for the machine's *.ts.net name. The gate is the same, but it
expects that DNS name as Host, https:// as Origin, and marks the cookie Secure.
Guests need to be on the tailnet (or have the machine shared with them).
"""

import hmac
import http.cookies
import io
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse

ROLES = ("view", "comment", "edit")
ROLE_LABEL = {"view": "can view", "comment": "can comment", "edit": "can edit"}
HOURS_DEFAULT = 4
HOURS_MAX = 24
COOKIE = "netloom_share"
PIN_TRIES = 5                 # wrong PINs per address inside PIN_WINDOW_S
PIN_WINDOW_S = 300
PIN_FAILS_MAX = 40            # wrong PINs overall: the share stops
GUESTS_MAX = 12
NAME_RE = re.compile(r"[^\x00-\x1f\x7f<>&\"'\\]{1,24}")
BODY_CAP = 512 * 1024         # a guest's request body
NETWORKS = ("lan", "tailnet")
TAILNET_UNAVAILABLE = "Install Tailscale (tailscale.com) and sign in to share beyond your network"
TAILNET_HTTPS_HINT = "Turn on HTTPS in your tailnet's DNS settings"
TAILSCALE_STATUS_TIMEOUT_S = 5
TAILSCALE_CERT_TIMEOUT_S = 60
TLS_HANDSHAKE_TIMEOUT_S = 10  # a slow or plain-HTTP client must not hold a thread for long

# what a guest may read (exact paths; /, /assets/, /pdfjs/ and /v6/ are the static client)
GUEST_GET = ("/api/v1/project", "/api/v1/sch", "/api/v1/pcb", "/api/v1/events",
             "/api/v1/pcb/3d", "/api/v1/pcb/3d-info", "/api/v1/share/me")
# what a guest may write, by the lowest role that may
GUEST_POST = {"/api/v1/presence": "view",
              "/api/v1/sch/commands": "comment",       # comment ops only, unless edit
              "/api/v1/pcb/commands": "edit",
              "/api/v1/sch/preview-move": "edit"}
COMMENT_OPS = ("add-comment", "comment-reply", "comment-resolve", "comment-reopen")


class ShareError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def lan_address():
    """This machine's address on the local network, or None (offline)."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 1))        # no packet is sent
        ip = probe.getsockname()[0]
    except OSError:
        ip = None
    finally:
        probe.close()
    if ip and not ip.startswith("127."):
        return ip
    return None


def tailnet_identity():
    """This machine on the tailnet -> (DNS name without the trailing dot, tailnet IPv4).
    Raises ShareError(503) when Tailscale is missing, signed out or has no IPv4."""
    binary = shutil.which("tailscale")
    if not binary:
        raise ShareError(TAILNET_UNAVAILABLE, 503)
    try:
        run = subprocess.run([binary, "status", "--json"], capture_output=True, text=True,
                             timeout=TAILSCALE_STATUS_TIMEOUT_S)
        info = json.loads(run.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise ShareError(TAILNET_UNAVAILABLE, 503)
    me = info.get("Self") if isinstance(info, dict) else None
    me = me if isinstance(me, dict) else {}
    dns = str(me.get("DNSName") or "").rstrip(".")
    ips = [ip for ip in (me.get("TailscaleIPs") or []) if isinstance(ip, str) and "." in ip]
    if not dns or not ips:
        raise ShareError(TAILNET_UNAVAILABLE, 503)
    return dns, ips[0]


def tailnet_status():
    """What the dialog needs to know: {available, reason}."""
    try:
        tailnet_identity()
    except ShareError as exc:
        return {"available": False, "reason": str(exc)}
    return {"available": True, "reason": ""}


def tailnet_context(dns):
    """TLS context with a fresh certificate for `dns` from `tailscale cert`."""
    folder = os.environ.get("NETLOOM_TLS_DIR") or os.path.join(os.path.expanduser("~"), ".netloom", "tls")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    cert, key = os.path.join(folder, dns + ".crt"), os.path.join(folder, dns + ".key")
    failure = None
    try:
        run = subprocess.run([shutil.which("tailscale") or "tailscale", "cert", "--cert-file", cert,
                              "--key-file", key, "--min-validity=720h", dns],
                             capture_output=True, text=True, timeout=TAILSCALE_CERT_TIMEOUT_S)
        if run.returncode:
            failure = (run.stderr or run.stdout).strip() or "tailscale cert exited with %d" % run.returncode
    except (OSError, subprocess.SubprocessError) as exc:
        failure = str(exc)
    if failure is not None:
        raise ShareError("%s. %s" % (failure.rstrip(". "), TAILNET_HTTPS_HINT), 503)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        context.load_cert_chain(cert, key)
    except (OSError, ssl.SSLError) as exc:
        raise ShareError("tailscale cert gave no usable certificate (%s). %s" % (exc, TAILNET_HTTPS_HINT), 503)
    return context


def may(role, need):
    """True when `role` includes what `need` allows."""
    return role in ROLES and need in ROLES and ROLES.index(role) >= ROLES.index(need)


def clean_name(value, fallback):
    value = " ".join(str(value or "").split())
    return value if NAME_RE.fullmatch(value) else fallback


def qr_svg(text):
    """QR code of `text` as an SVG string, or "" when no encoder is installed."""
    try:
        import segno
        out = io.BytesIO()
        segno.make(text, error="m").save(out, kind="svg", scale=4, border=2, xmldecl=False,
                                         svgns=True, nl=False)
        return out.getvalue().decode("utf-8")
    except Exception:
        return ""


class Share:
    """One running share of one viewer."""

    def __init__(self, role, hours, address, port, now=None, host=None, tls=False):
        if role not in ROLES:
            raise ShareError("role must be view, comment or edit")
        if isinstance(hours, bool) or not isinstance(hours, (int, float)) or not 0 < hours <= HOURS_MAX:
            raise ShareError("hours must be between 0 and %d" % HOURS_MAX)
        self.address, self.port = address, port
        self.host = host or address        # the name guests use (the DNS name on a tailnet)
        self.tls = tls
        self.tls_context = None
        self.started = time.time() if now is None else now
        self.expires = self.started + hours * 3600
        self.lock = threading.Lock()
        self.pins = {}                     # pin -> role
        self.tokens = {}                   # link token -> role
        self.sessions = {}                 # cookie value -> {name, role, since, addr}
        self.fails = {}                    # address -> [timestamps of wrong PINs]
        self.fail_total = 0
        self.stopped = False
        self.server = None
        self.add_access(role)

    # ---- access ---------------------------------------------------------- #

    def add_access(self, role):
        """A fresh PIN and link token for a role (replacing that role's old ones)."""
        if role not in ROLES:
            raise ShareError("role must be view, comment or edit")
        with self.lock:
            for table in (self.pins, self.tokens):
                for key in [k for k, r in table.items() if r == role]:
                    del table[key]
            pin = "%06d" % secrets.randbelow(10 ** 6)
            while pin in self.pins:
                pin = "%06d" % secrets.randbelow(10 ** 6)
            self.pins[pin] = role
            self.tokens[secrets.token_urlsafe(24)] = role
        return pin

    def base_url(self):
        return "%s://%s:%d" % ("https" if self.tls else "http", self.host, self.port)

    def expired(self, now=None):
        return self.stopped or (time.time() if now is None else now) >= self.expires

    def _locked_out(self, addr, now):
        recent = [t for t in self.fails.get(addr, []) if now - t < PIN_WINDOW_S]
        self.fails[addr] = recent
        return len(recent) >= PIN_TRIES

    def join(self, addr, pin=None, token=None, name=None, now=None):
        """A session for a correct PIN or link token -> (cookie value, session).
        Raises ShareError (403 wrong, 429 locked out, 410 over)."""
        now = time.time() if now is None else now
        with self.lock:
            if self.expired(now):
                raise ShareError("this share has ended", 410)
            if self._locked_out(addr, now):
                raise ShareError("too many wrong PINs from this device; wait a few minutes", 429)
            role = None
            if token is not None:
                for known, r in self.tokens.items():
                    if hmac.compare_digest(str(token).encode(), known.encode()):
                        role = r
            elif pin is not None:
                digits = re.sub(r"\D", "", str(pin))[:12]
                for known, r in self.pins.items():
                    if hmac.compare_digest(digits.encode(), known.encode()):
                        role = r
            if role is None:
                self.fails.setdefault(addr, []).append(now)
                self.fail_total += 1
                if self.fail_total >= PIN_FAILS_MAX:
                    self.stopped = True
                    raise ShareError("too many wrong PINs: the share was stopped", 410)
                raise ShareError("that PIN is not right", 403)
            if len(self.sessions) >= GUESTS_MAX:
                raise ShareError("this share is full (%d guests)" % GUESTS_MAX, 429)
            taken = {s["name"] for s in self.sessions.values()}
            base = clean_name(name, "Guest")
            label, n = base, 1
            while label in taken or label.lower() in ("you", "agent"):
                n += 1
                label = "%s %d" % (base, n)
            key = secrets.token_urlsafe(32)
            session = {"name": label, "role": role, "since": now, "addr": addr}
            self.sessions[key] = session
            return key, session

    def session(self, key, now=None):
        if not key or self.expired(now):
            return None
        with self.lock:
            return self.sessions.get(key)

    def leave(self, key):
        with self.lock:
            return self.sessions.pop(key, None)

    def kick(self, name):
        with self.lock:
            for key in [k for k, s in self.sessions.items() if s["name"] == name]:
                del self.sessions[key]

    def public(self, with_qr=True):
        """What the host's dialog shows."""
        with self.lock:
            access = []
            for role in ROLES:
                pin = next((p for p, r in self.pins.items() if r == role), None)
                token = next((t for t, r in self.tokens.items() if r == role), None)
                if pin is None:
                    continue
                link = "%s/join/%s" % (self.base_url(), token)
                access.append({"role": role, "label": ROLE_LABEL[role], "pin": pin, "link": link,
                               "qr": qr_svg(link) if with_qr else ""})
            guests = [{"name": s["name"], "role": s["role"], "since": s["since"]}
                      for s in self.sessions.values()]
        return {"active": not self.expired(), "url": self.base_url(), "expires": self.expires,
                "network": "tailnet" if self.tls else "lan",
                "access": access, "guests": sorted(guests, key=lambda g: g["since"])}

    def stop(self):
        self.stopped = True
        with self.lock:
            self.sessions.clear()
            self.pins.clear()
            self.tokens.clear()
        server = self.server
        self.server = None
        if server is not None:
            def close():
                try:
                    server.shutdown()          # ends serve_forever, then the socket closes
                finally:
                    server.server_close()
            threading.Thread(target=close, daemon=True, name="netloom-share-stop").start()


# ---- the guest listener ---------------------------------------------------- #

JOIN_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Join - Netloom</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#f4f3ee;color:#1d2025;
font:15px -apple-system,BlinkMacSystemFont,"Helvetica Neue",system-ui,sans-serif}
@media (prefers-color-scheme:dark){body{background:#0b0d11;color:#e9ebee}input{background:#12151b;color:#e9ebee;border-color:#333}}
form{width:min(340px,88vw);display:flex;flex-direction:column;gap:12px}h1{font-size:20px;margin:0}
label{display:flex;flex-direction:column;gap:4px;font-size:13px}
input{font:inherit;padding:10px 12px;border:1px solid #bbb;border-radius:8px}
input[name=pin]{font:600 22px ui-monospace,Menlo,monospace;letter-spacing:.3em;text-align:center}
button{font:inherit;font-weight:600;padding:11px;border:0;border-radius:8px;background:#1565c0;color:#fff;cursor:pointer}
p{margin:0;font-size:13px;opacity:.75}.err{color:#c62828;opacity:1;min-height:1.2em}</style></head><body>
<form id="f"><h1>Join the Netloom session</h1>
<label>Your name<input name="name" maxlength="24" autocomplete="nickname" placeholder="Guest"></label>
<label>PIN<input name="pin" inputmode="numeric" autocomplete="one-time-code" maxlength="6" required autofocus></label>
<button>Join</button><p class="err" id="e" role="alert">__ERROR__</p>
<p>The host sees your name. What you may do (view, comment, edit) is set by the PIN.</p></form>
<script>document.getElementById("f").addEventListener("submit",async function(ev){ev.preventDefault();
var f=ev.target,e=document.getElementById("e");e.textContent="";
try{var r=await fetch("/share/join",{method:"POST",headers:{"Content-Type":"application/json"},
body:JSON.stringify({pin:f.pin.value,name:f.name.value})});var j=await r.json();
if(j.ok){location.href="/";}else{e.textContent=j.reason||"could not join";}}
catch(x){e.textContent="the host is not reachable";}});</script></body></html>"""


def make_handler(base, share):
    """Handler class for the guest listener: `base` behind the share's gate."""

    class SharedHandler(base):
        share_state = share

        def setup(self):
            if share.tls_context is not None:
                # handshake here, in the request thread, with a timeout
                self.request.settimeout(TLS_HANDSHAKE_TIMEOUT_S)
                self.request = share.tls_context.wrap_socket(self.request, server_side=True)
                self.request.settimeout(None)
            super().setup()

        def finish(self):
            try:
                super().finish()
            finally:
                # wrap_socket detached the socket the server knows: close the TLS one ourselves
                if share.tls_context is not None:
                    try:
                        self.request.close()
                    except OSError:
                        pass

        # -- small helpers --------------------------------------------------- #
        def _cookie(self):
            try:
                jar = http.cookies.SimpleCookie(self.headers.get("Cookie") or "")
            except http.cookies.CookieError:
                return None
            morsel = jar.get(COOKIE)
            return morsel.value if morsel else None

        def _send(self, code, body, ctype, headers=()):
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in headers:
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def _deny(self, code, reason):
            self.close_connection = True
            self._send(code, json.dumps({"ok": False, "reason": reason}), "application/json")
            return False

        def _join_page(self, error="", code=200):
            page = JOIN_PAGE.replace("__ERROR__", error.replace("&", "&amp;").replace("<", "&lt;"))
            self._send(code, page, "text/html; charset=utf-8",
                       [("Content-Security-Policy",
                         "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                         "connect-src 'self'; form-action 'none'; frame-ancestors 'none'")])
            return False

        def _set_cookie(self, key):
            left = max(60, int(share.expires - time.time()))
            return ("Set-Cookie", "%s=%s; Path=/; Max-Age=%d; HttpOnly; SameSite=Strict%s"
                    % (COOKIE, key, left, "; Secure" if share.tls else ""))

        def _host_ok(self, write):
            """This listener answers only to its own address, and takes writes
            only from its own pages."""
            expect = "%s:%d" % (share.host.lower(), share.port)
            if (self.headers.get("Host") or "").strip().lower() != expect:
                return "unknown Host header"
            if write:
                origin = (self.headers.get("Origin") or "").strip()
                site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
                if origin and origin.lower() != ("https://" if share.tls else "http://") + expect:
                    return "cross-site write refused"
                if not origin and site == "cross-site":
                    return "cross-site write refused"
            return None

        def _refused(self, write):       # the base's localhost rule does not apply here
            return False

        def _read_json(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if n <= 0 or n > BODY_CAP:
                return None
            try:
                body = json.loads(self.rfile.read(n).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return None
            return body if isinstance(body, dict) else None

        def _drain(self):
            """Read an unread (bounded) request body before refusing it: closing
            a socket with unread bytes resets the connection, and the client
            then loses the refusal it was owed."""
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if 0 < n <= BODY_CAP:
                    self.rfile.read(n)
            except (ValueError, OSError):
                pass

        def _replay(self, body):
            """Hand a body this gate has read (and corrected) on to the viewer's API."""
            raw = json.dumps(body).encode("utf-8")
            self.rfile = io.BytesIO(raw)
            del self.headers["Content-Length"]
            self.headers["Content-Length"] = str(len(raw))

        # -- the gate -------------------------------------------------------- #
        def _gate(self, method):
            """True when the request may go on to the viewer's own handler."""
            if share.expired():
                return self._deny(410, "this share has ended")
            write = method == "POST"
            problem = self._host_ok(write)
            if problem:
                self._drain()
                return self._deny(403, problem)
            url = urllib.parse.urlparse(self.path)
            path = url.path
            addr = self.client_address[0]
            session = share.session(self._cookie())

            if method != "POST" and path.startswith("/join/"):
                try:
                    key, _ = share.join(addr, token=path[len("/join/"):])
                except ShareError as exc:
                    return self._join_page(str(exc), exc.status)
                self._send(303, "", "text/plain", [self._set_cookie(key), ("Location", "/")])
                return False
            if write and path == "/share/join":
                body = self._read_json() or {}
                try:
                    key, joined = share.join(addr, pin=body.get("pin"), name=body.get("name"))
                except ShareError as exc:
                    return self._deny(exc.status, str(exc))
                self._send(200, json.dumps({"ok": True, "name": joined["name"], "role": joined["role"]}),
                           "application/json", [self._set_cookie(key)])
                return False
            if session is None:
                if write or path.startswith("/api/"):
                    return self._deny(401, "join with the PIN first")
                if path in ("/", "/join", "/v6", "/v6/") or path.endswith(".html"):
                    return self._join_page()
                return self._deny(401, "join with the PIN first")

            self.guest = session
            if write and path == "/share/leave":
                share.leave(self._cookie())
                self._send(200, json.dumps({"ok": True}), "application/json",
                           [("Set-Cookie", "%s=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict%s"
                              % (COOKIE, "; Secure" if share.tls else ""))])
                return False
            if not write:
                if path == "/join":
                    self._send(303, "", "text/plain", [("Location", "/")])
                    return False
                if path == "/api/v1/share/me":
                    self._send(200, json.dumps({"ok": True, "shared": True, "guest": True,
                                                "name": session["name"], "role": session["role"],
                                                "expires": share.expires}), "application/json")
                    return False
                if path in ("/", "/v6") or path.startswith(("/v6/", "/assets/", "/pdfjs/")) or path in GUEST_GET:
                    return True
                return self._deny(403, "not available to guests")

            need = GUEST_POST.get(path)
            if need is None:
                return self._deny(403, "not available to guests")
            if not may(session["role"], need):
                return self._deny(403, "your role (%s) does not allow this" % ROLE_LABEL[session["role"]])
            body = self._read_json()
            if body is None:
                return self._deny(400, "bad request body")
            if path == "/api/v1/presence":
                body["actor"] = session["name"]              # never under another name
                body["role"] = session["role"]
            else:
                body.pop("actor", None)                      # `actor` marks agent edits
                body["guest"] = session["name"]
                if path == "/api/v1/sch/commands" and not may(session["role"], "edit"):
                    cmds = body.get("commands")
                    if not isinstance(cmds, list) or not cmds or not all(
                            isinstance(c, dict) and c.get("op") in COMMENT_OPS for c in cmds):
                        return self._deny(403, "your role (can comment) allows comments only")
            self._replay(body)
            return True

        def do_GET(self):
            if self._gate("GET"):
                return super().do_GET()
            return None

        def do_HEAD(self):
            if self._gate("HEAD"):
                return super().do_HEAD()
            return None

        def do_POST(self):
            if self._gate("POST"):
                return super().do_POST()
            return None

        def do_PUT(self):
            return self._deny(405, "not available to guests")

        do_DELETE = do_PATCH = do_OPTIONS = do_PUT

    return SharedHandler


# ---- one share per viewer process ------------------------------------------ #

_CURRENT = {"share": None}
_LOCK = threading.Lock()


def current():
    share = _CURRENT["share"]
    if share is not None and share.expired():
        share.stop()
        _CURRENT["share"] = None
        return None
    return share


def start(base_handler, viewer, directory, role="view", hours=HOURS_DEFAULT, address=None,
          network="lan"):
    """Open the guest listener -> the Share. One share at a time.
    network "tailnet" binds to the tailnet address and serves TLS (see the module docstring)."""
    import functools
    import http.server
    if network not in NETWORKS:
        raise ShareError("network must be lan or tailnet")
    with _LOCK:
        if current() is not None:
            raise ShareError("this session is already shared; stop it first", 409)
        host = context = None
        if network == "tailnet":
            host, address = tailnet_identity()
            context = tailnet_context(host)
        address = address or lan_address()
        if not address:
            raise ShareError("no local network address found: connect to a network first", 503)
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.bind((address, 0))               # must be an address of this machine
            port = probe.getsockname()[1]
        except OSError:
            raise ShareError("%s is not an address of this machine" % address)
        finally:
            probe.close()
        share = Share(role, hours, address, port, host=host, tls=context is not None)
        share.tls_context = context
        handler = make_handler(base_handler, share)
        import socketserver

        class Listener(http.server.ThreadingHTTPServer):
            daemon_threads = True

            def server_bind(self):
                # the stock bind asks DNS for this address's name, which can hang
                # for seconds on a LAN address; the name is never used here
                socketserver.TCPServer.server_bind(self)
                self.server_name, self.server_port = self.server_address[:2]

            def handle_error(self, request, client_address):
                # a plain-HTTP client on the TLS port fails its handshake: not worth a traceback
                if not isinstance(sys.exc_info()[1], (ssl.SSLError, ConnectionError, TimeoutError)):
                    super().handle_error(request, client_address)

        try:
            server = Listener(
                (address, port), functools.partial(handler, directory=directory, viewer=viewer))
        except OSError as exc:
            raise ShareError("could not open the share listener: %s" % exc, 503)
        share.server = server
        threading.Thread(target=server.serve_forever, daemon=True, name="netloom-share").start()
        _CURRENT["share"] = share
        return share


def stop():
    with _LOCK:
        share = _CURRENT["share"]
        _CURRENT["share"] = None
    if share is not None:
        share.stop()
    return {"ok": True, "active": False}


def state():
    share = current()
    if share is None:
        return {"ok": True, "active": False, "lan": lan_address() is not None,
                "tailnet": tailnet_status()}
    return dict(share.public(), ok=True, lan=True,
                tailnet={"available": True, "reason": ""} if share.tls else tailnet_status())
