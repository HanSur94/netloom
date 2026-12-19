"""A small server-side client for the BoardRepo MCP server (see docs/boardrepo.md).

The server speaks MCP's Streamable HTTP transport: the first message of a Client is
`initialize` (then `notifications/initialized`), the session id the server returns is
sent back on every later request, and an answer is either plain JSON or a
`text/event-stream` whose `data:` lines carry the JSON-RPC message. The three tools
below are looked up in `tools/list` before the first call. Every request goes through the opener
passed in (a fake one in tests) after web_tools' address check, so a private
address is refused before anything is sent, and every response is read with
web_tools' size limit. Redirects are followed by hand, each hop checked again.

The tools used:
  get_board(owner, board[, version])          -> {version, license, author, upstream}
  list_board_files(owner, board, version)     -> {files: [relative path, ...]}
  read_file(owner, board, version, path)      -> {content} or {content_base64}
Optional: search_boards(query) -> a list of {owner, board, title, description, version}
(schema unverified); without it Client.search fails with code `unsupported`.
The file listing is `list_board_files` in the directory listings of BoardRepo's
server (Claude connector directory, seen 2026-12-08); earlier notes called it
`list_files`. Neither name nor the argument names were checked against a live
`tools/list` (that needs a token), so the client takes whichever name the server
offers.

Failures raise McpError(code, message) with code not_found, too_large, unauthorized, unsupported or network.
"""

import base64
import json
import socket
import urllib.error
import urllib.parse
import urllib.request

import web_tools

MCP_URL = "https://boardrepo.com/mcp"
PROTOCOL_VERSION = "2025-03-26"
# what the client needs -> the names a server may give it, the documented one first
TOOLS = {"get_board": ("get_board",),
         "list_files": ("list_board_files", "list_files"),
         "read_file": ("read_file",)}
# tools the client can live without: a server that lacks one still initialises
OPTIONAL_TOOLS = {"search": ("search_boards",)}
ACCEPT = "application/json, text/event-stream"


def _header(resp, name):
    headers = getattr(resp, "headers", None) or {}
    for k in (name, name.lower()):
        try:
            v = headers.get(k)
        except Exception:
            v = None
        if v:
            return str(v)
    return ""


def _parse_sse(text):
    """The JSON objects in the `data:` lines of an event stream, one per event."""
    out, buf = [], []
    for line in text.splitlines() + [""]:
        if line.startswith("data:"):
            buf.append(line[6:] if line[5:6] == " " else line[5:])
        elif not line and buf:
            try:
                msg = json.loads("\n".join(buf))
            except ValueError:
                msg = None
            if isinstance(msg, dict):
                out.append(msg)
            buf = []
    return out


class McpError(Exception):
    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code
        self.message = message


def urllib_opener(url, body=None, headers=None, timeout=web_tools.TIMEOUT):
    """POST `body` (bytes) to one URL without following redirects; a 3xx or 4xx
    answer is returned like any other response."""
    opener = urllib.request.build_opener(web_tools._NoRedirect)
    head = {"User-Agent": web_tools.USER_AGENT, "Content-Type": "application/json",
            "Accept": ACCEPT}
    head.update(headers or {})
    req = urllib.request.Request(url, data=body, headers=head)
    try:
        return opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        return e


class Client:
    def __init__(self, opener=None, resolver=None, token=None, url=MCP_URL):
        self.opener = opener or urllib_opener
        self.resolver = resolver or web_tools._system_resolver
        self.token = token
        self.url = url
        self._id = 0
        self.session = None
        self._ready = False
        self.names = {}                  # TOOLS key -> the name this server uses

    def _post(self, payload, notification=False):
        """POST one JSON-RPC message; returns the decoded answer (a dict), or None
        for a notification (the server answers it with an empty 202)."""
        body = json.dumps(payload).encode("utf-8")
        headers = {"Authorization": "Bearer " + self.token} if self.token else {}
        headers["Accept"] = ACCEPT
        if self._ready or notification:
            headers["MCP-Protocol-Version"] = PROTOCOL_VERSION
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        ctype = ""
        url = self.url
        try:
            for _ in range(web_tools.MAX_REDIRECTS + 1):
                web_tools._check_url(url, self.resolver)
                try:
                    resp = self.opener(url, body=body, headers=headers, timeout=web_tools.TIMEOUT)
                except (urllib.error.URLError, OSError) as e:
                    raise McpError("network", "could not reach BoardRepo: %s" % e)
                try:
                    status = web_tools._status(resp)
                    if status in (301, 302, 303, 307, 308):
                        target = resp.headers.get("Location")
                        if not target:
                            raise McpError("network", "HTTP %d redirect without a Location" % status)
                        url = urllib.parse.urljoin(url, target)
                        continue
                    if status == 404:
                        raise McpError("not_found", "BoardRepo does not know this board")
                    if status in (401, 403):
                        raise McpError("unauthorized", "BoardRepo refused the request (HTTP %d): "
                                       "a valid read:public token is needed" % status)
                    if status >= 400:
                        raise McpError("network", "BoardRepo answered HTTP %d" % status)
                    raw = web_tools._read_limited(resp)
                    ctype = _header(resp, "Content-Type").lower()
                    if payload.get("method") == "initialize":
                        self.session = _header(resp, "Mcp-Session-Id") or None
                finally:
                    close = getattr(resp, "close", None)
                    if close:
                        close()
                break
            else:
                raise McpError("network", "more than %d redirects" % web_tools.MAX_REDIRECTS)
        except web_tools.WebError as e:
            if "larger than" in str(e):
                raise McpError("too_large", str(e))
            raise McpError("network", str(e))
        except (TimeoutError, socket.timeout):
            raise McpError("network", "BoardRepo did not answer in time")
        if notification:
            return None
        try:
            text = raw.decode("utf-8")
            if "text/event-stream" in ctype:
                msgs = [m for m in _parse_sse(text) if "result" in m or "error" in m]
                mine = [m for m in msgs if m.get("id") == payload.get("id")]
                if not (mine or msgs):
                    raise ValueError("no answer in the event stream")
                data = (mine or msgs)[-1]
            else:
                data = json.loads(text)
        except (ValueError, UnicodeDecodeError):
            raise McpError("network", "BoardRepo sent an answer that is not JSON")
        if not isinstance(data, dict):
            raise McpError("network", "BoardRepo sent an unexpected answer")
        return data

    def _request(self, method, params):
        self._id += 1
        data = self._post({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params})
        err = data.get("error")
        if err is not None:
            text = str(err.get("message") if isinstance(err, dict) else err)
            raise McpError("not_found" if "not found" in text.lower() else "network",
                           "BoardRepo: %s" % text[:200])
        return data

    def _initialize(self):
        """The MCP handshake, once per Client; also checks the tools we use exist."""
        self._request("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                     "clientInfo": {"name": "netloom", "version": "1"}})
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, notification=True)
        self._ready = True
        res = self._request("tools/list", {}).get("result")
        tools = res.get("tools") if isinstance(res, dict) else None
        names = {t.get("name") for t in tools if isinstance(t, dict)} if isinstance(tools, list) else set()
        missing = []
        for need, offered in TOOLS.items():
            found = next((n for n in offered if n in names), None)
            if found:
                self.names[need] = found
            else:
                missing.append(" or ".join(offered))
        for opt, offered in OPTIONAL_TOOLS.items():
            found = next((n for n in offered if n in names), None)
            if found:
                self.names[opt] = found
        if missing:
            raise McpError("network", "BoardRepo's MCP server has no tool %s" % ", ".join(missing))

    def call(self, tool, arguments, allow_list=False):
        """Call one MCP tool (a TOOLS key or a server name); returns the JSON object
        in its text content."""
        if not self._ready:
            self._initialize()
        data = self._request("tools/call", {"name": self.names.get(tool, tool),
                                            "arguments": arguments})
        result = data.get("result")
        if not isinstance(result, dict) or not isinstance(result.get("content"), list):
            raise McpError("network", "BoardRepo sent an unexpected answer")
        text = "".join(c.get("text", "") for c in result["content"]
                       if isinstance(c, dict) and c.get("type") == "text")
        if result.get("isError"):
            raise McpError("not_found" if "not found" in text.lower() else "network",
                           "BoardRepo: %s" % text[:200])
        try:
            out = json.loads(text)
        except ValueError:
            raise McpError("network", "BoardRepo sent an answer that is not JSON")
        if not isinstance(out, dict) and not (allow_list and isinstance(out, list)):
            raise McpError("network", "BoardRepo sent an unexpected answer")
        return out

    def search(self, query):
        """-> the list of hits `search_boards` sends for `query` (dicts, server order).

        The answer is a bare list or an object with the list under `hits`, `boards` or
        `results`; the schema is unverified (docs/boardrepo.md). Code `unsupported` if
        the server has no `search_boards` tool."""
        if not self._ready:
            self._initialize()
        if "search" not in self.names:
            raise McpError("unsupported", "this BoardRepo server does not offer board search")
        data = self.call("search", {"query": query}, allow_list=True)
        if isinstance(data, dict):
            data = next((data[k] for k in ("hits", "boards", "results")
                         if isinstance(data.get(k), list)), None)
        if not isinstance(data, list):
            raise McpError("network", "BoardRepo sent a search answer that is not a list of boards")
        return [h for h in data if isinstance(h, dict)]

    def board(self, owner, board, version=""):
        """-> {version, license, author, upstream} (the latest version if none given)."""
        args = {"owner": owner, "board": board}
        if version:
            args["version"] = version
        info = self.call("get_board", args)
        ver = info.get("version")
        ver = str(ver) if isinstance(ver, (str, int)) and not isinstance(ver, bool) else ""
        if not ver:
            raise McpError("network", "BoardRepo did not say which version this is")
        return {"version": ver, "license": info.get("license"), "author": info.get("author"),
                "upstream": info.get("upstream")}

    def list_files(self, owner, board, version):
        data = self.call("list_files", {"owner": owner, "board": board, "version": version})
        files = data.get("files")
        if not isinstance(files, list) or not all(isinstance(f, str) for f in files):
            raise McpError("network", "BoardRepo sent a file list that is not a list of paths")
        return files

    def read_file(self, owner, board, version, path):
        data = self.call("read_file", {"owner": owner, "board": board,
                                       "version": version, "path": path})
        if isinstance(data.get("content_base64"), str):
            try:
                return base64.b64decode(data["content_base64"], validate=True)
            except ValueError:
                raise McpError("network", "BoardRepo sent a file that is not valid base64")
        if isinstance(data.get("content"), str):
            return data["content"].encode("utf-8")
        raise McpError("network", "BoardRepo sent no content for %s" % path)
