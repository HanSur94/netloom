"""Codex CLI as a harness for the in-app agent (optional, needs the CLI).

Sibling of `agent_claude`: same idea, same limits, another CLI. It finds the
CLI, tells whether it is signed in, probes it (no tokens, nothing written to
the user's `~/.codex`) and runs one chat turn through `codex exec --json`
with the project's MCP server (`mcp_server.py`) as its only tools:

    viewer chat -> codex exec -c mcp_servers.netloom.* (this run only)
                -> the same tools, the same validation and ghost policy

No API key: Codex uses the login of whoever started the viewer. What it may
do is fixed on the command line: its shell and file tools are off, the
sandbox is read-only, nothing is persisted and the user's config.toml is not
read (so no foreign MCP servers); the server gets `--no-apply`. The flags
are only a request, so the event stream is checked too: the first tool
outside the netloom server ends the turn.

`available()` is the switch: True when a `codex` executable is found
(`NETLOOM_CODEX_CLI` overrides the lookup).
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time

from agent_claude import MAX_BAD_CALLS  # noqa: F401
MAX_TOOL_CALLS = 400                   # then the turn pauses with a handoff, like Claude's
TURN_TIMEOUT = 1200                    # s; one whole turn, tools included
from agent_claude import (BAD_INPUT_KEY, HANDOFF_TIMEOUT, HERE, SERVER, _kill,
                          prompt_text, quota_of)
import agent_handoff

LOGIN_TIMEOUT = 15                     # s; `codex login status` is a local read
MODELS_TIMEOUT = 15                    # s; `codex app-server` answering model/list


def cli():
    """Path of the codex executable, or None."""
    explicit = os.environ.get("NETLOOM_CODEX_CLI")
    if explicit:
        return explicit if os.path.isfile(explicit) else None
    return shutil.which("codex")


def available():
    return cli() is not None


_LOGIN = {"at": 0.0, "exe": None, "value": None}
LOGIN_TTL = 30                         # s; the settings dialog asks on every open


def _method(text):
    """Login method from the status line; the line may also name the account."""
    low = text.lower()
    if "chatgpt" in low:
        return "chatgpt"
    if "api key" in low:
        return "api key"
    return ""


def login(fresh=False):
    """`codex login status` -> {"logged_in", "method"}; no tokens spent.

    Only these two fields leave this function: the status text and the auth
    file may carry an e-mail, an account id or a key, none of which is
    passed on. `logged_in` is None when the CLI is missing or does not answer.
    """
    exe = cli()
    unknown = {"logged_in": None, "method": ""}
    if not exe:
        return unknown
    now = time.time()
    if (not fresh and _LOGIN["value"] is not None and _LOGIN["exe"] == exe
            and now - _LOGIN["at"] < LOGIN_TTL):
        return dict(_LOGIN["value"])
    try:
        proc = subprocess.run([exe, "login", "status"], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=LOGIN_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return unknown
    said = ((proc.stdout or "") + (proc.stderr or "")).strip()
    if proc.returncode == 0 and said.lower().startswith("logged in"):
        value = {"logged_in": True, "method": _method(said)}
    elif proc.returncode != 0 and said.lower().startswith("not logged in"):
        value = {"logged_in": False, "method": ""}
    else:
        return unknown
    _LOGIN.update(at=now, exe=exe, value=value)
    return dict(value)


_STALLED = {}                          # cli path -> when its app-server last timed out
STALL_TTL = 60                         # s; skip further app-server asks after a timeout


def _stalled(exe):
    return time.time() - _STALLED.get(exe, -STALL_TTL) < STALL_TTL


def _watchdog(exe, proc, seconds, sig=None):
    """Kill `proc` after `seconds` and remember that this CLI's app-server stalled."""
    def fire():
        _STALLED[exe] = time.time()
        _kill(proc, sig) if sig else _kill(proc)
    timer = threading.Timer(seconds, fire)
    timer.daemon = True
    timer.start()
    return timer


_LIMITS = {"at": 0.0, "exe": None, "value": None}
LIMITS_TTL = 60                        # s; the chat state asks on every refresh
LIMITS_TIMEOUT = 10                    # s; the whole app-server exchange
_WINDOWS = (("primary", "five_hour"), ("secondary", "seven_day"))


def _ask_limits(exe):
    """`codex app-server`: initialize, account/rateLimits/read, close -> result dict or None.

    Never raises: a server that does not start, exits, hangs (killed after
    LIMITS_TIMEOUT) or answers with anything else gives None.
    """
    try:
        proc = subprocess.Popen([exe, "app-server"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, encoding="utf-8", errors="replace",
                                start_new_session=True)
    except OSError:
        return None
    watchdog = _watchdog(exe, proc, LIMITS_TIMEOUT, signal.SIGKILL)
    result = None
    try:
        for msg in ({"id": 1, "method": "initialize", "params": {
                        "clientInfo": {"name": "netloom", "version": "0"}}},
                    {"method": "initialized"},
                    {"id": 2, "method": "account/rateLimits/read"}):
            proc.stdin.write(json.dumps(msg) + "\n")
            proc.stdin.flush()
        for line in proc.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if isinstance(msg, dict) and msg.get("id") == 2:
                result = msg.get("result")
                break
        proc.stdin.close()                        # close: the server ends its session
        proc.wait(timeout=2)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    finally:
        watchdog.cancel()
        _kill(proc, signal.SIGKILL)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    return result if isinstance(result, dict) else None


def _readings(answer, now):
    """The quota_of() readings of one account/rateLimits/read result; [] when unusable."""
    rates = answer.get("rateLimits", answer)
    if (not isinstance(rates, dict) or answer.get("usageUnavailable")
            or rates.get("usageUnavailable")):
        return []
    value = []
    for key, window in _WINDOWS:
        reading = quota_of(rates.get(key), window, now=now, percent=True)
        if reading:
            value.append(reading)
    return value


def limits(fresh=False):
    """Quota readings of a ChatGPT login: a list of quota_of() readings, five_hour first.

    Empty for an API-key login, a missing or failing app-server and an answer
    without windows. Cached for LIMITS_TTL seconds; a turn drops the cache.
    """
    exe = cli()
    if not exe or login().get("method") != "chatgpt":
        return []
    now = time.time()
    if (not fresh and _LIMITS["value"] is not None and _LIMITS["exe"] == exe
            and now - _LIMITS["at"] < LIMITS_TTL):
        return list(_LIMITS["value"])
    if _stalled(exe):
        return []
    try:
        value = _readings(_ask_limits(exe) or {}, now)
    except Exception:
        value = []                     # a reading never breaks the caller
    _LIMITS.update(at=now, exe=exe, value=value)
    return list(value)


def probe():
    """`codex --version` + login -> {ok, reply | error}; spends no tokens."""
    exe = cli()
    if not exe:
        return {"ok": False, "error": "codex CLI not found (install the Codex CLI "
                                      "or set NETLOOM_CODEX_CLI)"}
    started = time.time()
    try:
        proc = subprocess.run([exe, "--version"], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": "codex --version failed: %s" % str(exc)[:120]}
    if proc.returncode != 0:
        return {"ok": False, "error": (proc.stderr or proc.stdout).strip()[-200:]
                or "codex --version failed"}
    who = login(fresh=True)
    if who["logged_in"] is False:
        return {"ok": False, "error": "Codex is not signed in — run "
                                      "`codex login` in a terminal"}
    reply = proc.stdout.strip()[:60]
    if who["logged_in"]:
        reply += ", signed in (%s)" % (who["method"] or "account")
    return {"ok": True, "ms": int((time.time() - started) * 1000), "reply": reply}


_MODELS = {}                           # cli path -> models its app-server listed


def models(fresh=False):
    """The models the installed CLI offers, from `codex app-server` (model/list).

    Each entry is the server's own dict: id, displayName, supportedReasoningEfforts,
    defaultReasoningEffort, isDefault. Asked once per CLI path; `fresh` asks again.
    Whatever goes wrong (no CLI, a crash, garbage, no answer in time) is an empty
    list, never an error: the thread then runs on the CLI's default model.
    """
    exe = cli()
    if not exe:
        return []
    if not fresh and exe in _MODELS:
        return list(_MODELS[exe])
    if _stalled(exe):
        return []
    found = _ask_models(exe)
    _MODELS[exe] = found
    return list(found)


def _ask_models(exe):
    try:
        proc = subprocess.Popen([exe, "app-server"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, encoding="utf-8", errors="replace",
                                start_new_session=True)
    except OSError:
        return []
    watchdog = _watchdog(exe, proc, MODELS_TIMEOUT)
    found = []
    try:
        try:
            for msg in ({"method": "initialize", "id": 1,
                         "params": {"clientInfo": {"name": "netloom", "title": "netloom",
                                                   "version": "0"}}},
                        {"method": "initialized"},
                        {"method": "model/list", "id": 2, "params": {}}):
                proc.stdin.write(json.dumps(msg) + "\n")
            proc.stdin.flush()
        except OSError:
            return []
        for line in proc.stdout:
            try:
                reply = json.loads(line)
            except ValueError:
                return []                         # garbage: give up
            if not isinstance(reply, dict) or reply.get("id") != 2:
                continue
            result = reply.get("result")
            data = result.get("data") if isinstance(result, dict) else None
            if isinstance(data, list):
                found = [m for m in data if isinstance(m, dict) and isinstance(m.get("id"), str)
                         and m["id"]]
            break
    finally:
        watchdog.cancel()
        try:
            proc.stdin.close()
        except OSError:
            pass
        if proc.poll() is None:
            _kill(proc)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
    return found


def efforts_of(model):
    """The reasoning efforts a listed model supports, in the server's order."""
    out = []
    for item in (model or {}).get("supportedReasoningEfforts") or []:
        name = item.get("reasoningEffort") if isinstance(item, dict) else item
        if isinstance(name, str) and name and name not in out:
            out.append(name)
    return out


class CodexError(RuntimeError):
    """Missing CLI, failed start or a turn that ended in an error."""


class CodexPartialError(CodexError):
    """The turn failed AFTER it ran tools.

    Re-running it natively would stage the same ghosts twice, so the worker
    must stop instead of falling back.
    """


def system_prompt(project_dir, ask=False, auto_apply_small=False, apply_mode=None):
    import agent_core
    from agent_claude import _CLAUDE_MODE_TEXT, _mode
    mode = "review" if ask else _mode(auto_apply_small, apply_mode)
    return (agent_core.system_prompt(project_dir, mode, ask=ask) + "\n"
            "You run as Codex with this project's EDA tools only; they are the "
            "tools of the MCP server `%s`, named with dots written as "
            "underscores. %s You cannot apply or dismiss a ghost yourself: say "
            "what happened and let the user decide in the chat panel. %s"
            % (SERVER, _CLAUDE_MODE_TEXT[mode], agent_core.REBUILD_FINAL))


def _toml(value):
    """A TOML literal for strings, lists of strings and string tables."""
    if isinstance(value, dict):
        return "{%s}" % ", ".join("%s = %s" % (json.dumps(k), _toml(v))
                                  for k, v in value.items())
    if isinstance(value, list):
        return "[%s]" % ", ".join(_toml(v) for v in value)
    return json.dumps(value, ensure_ascii=False)


def command(project_dir, ask=False, scope=None, tools=None, model=None,
            auto_apply_small=False, apply_mode=None, effort=None):
    """The `codex exec` command line of one turn.

    ask: the server is started --read-only (whatever the apply mode). The apply
    mode is passed to the server like the Claude harness does. scope: the item ids the turn was
    asked about; the server flags edits outside it. model: passed with -m;
    None leaves the CLI's built-in default (the user's config.toml is not read).
    effort: sent as model_reasoning_effort only when the CLI lists the model (the default one if none is set)
    with that effort; otherwise the flag is left out.
    """
    exe = cli()
    if not exe:
        raise CodexError("Codex CLI not found (install the Codex CLI or set "
                         "NETLOOM_CODEX_CLI)")
    # the server is started by the CLI, not by us: hand it the viewer's NETLOOM_*
    # settings (roots, tool overrides, settings path) and PATH, nothing else
    env = {key: val for key, val in os.environ.items() if key.startswith("NETLOOM_")}
    env["PATH"] = os.environ.get("PATH", "")
    env.pop("NETLOOM_SEARCH_API_KEY", None)   # a secret never goes into argv (ps shows it)
    import common
    env["NETLOOM_ROOTS"] = common.helper_env(project_dir)["NETLOOM_ROOTS"]   # + the open project
    from agent_claude import _mode, server_args
    args = server_args(project_dir, _mode(auto_apply_small, apply_mode), ask, scope, tools)
    import edit_session
    turn = edit_session.current_turn()
    env.pop("NETLOOM_TURN", None)
    if turn and turn.get("turn_id"):
        env["NETLOOM_TURN"] = "%s:%s" % (turn["thread"], turn["turn_id"])
    server = {"command": sys.executable, "args": args, "env": env}
    if os.environ.get("NETLOOM_SEARCH_API_KEY"):   # forwarded by name from our own env
        server["env_vars"] = ["NETLOOM_SEARCH_API_KEY"]
    argv = [exe, "exec", "--json", "-",                  # the prompt comes on stdin
            "--sandbox", "read-only", "-C", project_dir,
            "--skip-git-repo-check",                     # a project is not always a repo
            "--ephemeral",                               # no session left in ~/.codex
            "--ignore-user-config"]                      # no MCP servers from config.toml
    if model:
        argv += ["-m", str(model)]
    if effort:
        listed = models()
        if model:
            chosen = next((m for m in listed if m["id"] == str(model)), None)
        else:   # the same default model view_chat.thread_info offers efforts for
            chosen = next((m for m in listed if m.get("isDefault")), None) or (listed[0] if listed else None)
        if str(effort) in efforts_of(chosen):
            argv += ["-c", "model_reasoning_effort=%s" % json.dumps(str(effort))]
    for key, value in (("features.shell_tool", "false"),
                       ("features.apply_patch_freeform", "false"),
                       ("web_search", '"disabled"'),
                       ("approval_policy", '"never"')):
        argv += ["-c", "%s=%s" % (key, value)]
    for key, value in server.items():
        argv += ["-c", "mcp_servers.%s.%s=%s" % (SERVER, key, _toml(value))]
    return argv


def _args_of(raw):
    """The arguments of a tool call as a dict, or None when unreadable."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict) or BAD_INPUT_KEY in raw:
        return None
    return raw


def _result_line(item, limit=160):
    """Short text of a finished tool call for the transcript."""
    error = item.get("error")
    result = item.get("result")
    if isinstance(error, dict):
        error = error.get("message")
    if isinstance(result, dict):
        result = result.get("content") or result.get("structured_content")
    if isinstance(result, list):
        result = " ".join(str(part.get("text") or "") if isinstance(part, dict)
                          else str(part) for part in result)
    if isinstance(result, (dict, list)):
        result = json.dumps(result, ensure_ascii=False)
    text = str(error or result or "").strip()
    if limit is None:                     # the whole text, lines kept
        return text
    return text.replace("\n", " ")[:limit]


def _handoff_turn(project_dir, prompt, timeout=HANDOFF_TIMEOUT, model=None, effort=None):
    """One short read-only `codex exec` (plan.read the only tool); its reply, or "" when it fails."""
    try:
        proc = subprocess.run(command(project_dir, ask=True, tools=["plan.read"], model=model,
                                      effort=effort),
                              input=prompt, cwd=project_dir, capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, start_new_session=True)
    except (OSError, subprocess.TimeoutExpired, CodexError):
        return ""
    reply = ""
    for line in proc.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        item = event.get("item") if isinstance(event, dict) else None
        if (isinstance(item, dict) and event.get("type") == "item.completed"
                and item.get("type") == "agent_message"):
            reply = str(item.get("text") or "").strip()
    return reply


def _limit_reached(threshold):
    """True when the fullest ChatGPT window is at or above the threshold (percent).
    limits() is cached for LIMITS_TTL, so a turn asks app-server once a minute at most."""
    try:
        return any(r["used"] >= threshold for r in limits())
    except Exception:
        return False                   # a reading never breaks a turn


_FOREIGN = {"command_execution": "a shell command", "file_change": "a file change",
            "web_search": "a web search"}


def run_turn(project_dir, text, channel, emit, on_activity=None, items=None,
             auto_apply_small=False, timeout=TURN_TIMEOUT, ask=False, mentions=None,
             apply_mode=None, scope=None, tools=None, skill=None, model=None, effort=None):
    """One agent turn through Codex; returns {"ok", "text", "harness", "tool_calls"}.

    At the usage limit (settings `limit_threshold`) or at MAX_TOOL_CALLS the open
    tool calls are finished, a read-only handoff run writes notes into the plan and
    the result is {"ok", "status": "paused_limit", "paused": "limit"|"calls",
    "paused_calls": [...]}, as `agent_claude.run` returns.

    `auto_apply_small` and `apply_mode` set what the MCP server applies, like
    `agent_claude.run`. ask=True is a read-only turn.
    model, effort: the model to run (-m) and its reasoning effort, see `command`;
    None is the CLI's default. The event stream
    cannot tell which model that is: `thread.started` carries the thread id only.
    """
    import agent_core
    import agent_scope
    if scope is None and not ask and (items or mentions):
        scope = agent_scope.build_scope(project_dir, text, items, mentions)
    argv = command(project_dir, ask, scope, tools, model, auto_apply_small, apply_mode, effort)
    import settings_store
    threshold = settings_store.agent()["limit_threshold"]
    trail, send = [], emit             # what the run said, for the handoff run

    def emit(line, tool=None):
        trail.append(line)
        if tool is None:
            send(line)
        else:
            agent_core.emit_row(send, line, tool)
    hit = _limit_reached(threshold)    # at the start; later readings come after a tool result
    known = {t["function"]["name"].replace(".", "_"): t["function"]["name"]
             for t in agent_core.tool_schemas(ask=ask)}
    try:
        proc = subprocess.Popen(argv, cwd=project_dir, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace",
                                start_new_session=True)
    except OSError as exc:
        raise CodexError("cannot start codex: %s" % str(exc)[:160]) from exc

    stderr_tail = []
    reader = threading.Thread(
        target=lambda: stderr_tail.extend(proc.stderr.read().splitlines()[-20:]),
        name="netloom-codex-stderr", daemon=True)
    reader.start()
    state = {"timed_out": False}

    def expire():
        state["timed_out"] = True
        _kill(proc)

    watchdog = threading.Timer(timeout, expire)
    watchdog.daemon = True
    watchdog.start()

    header = {"model": str(model) if model else None, "said": False}

    tool_log = agent_core.ToolLog()
    records = {}                       # item id -> its call row's tool object

    def say(line, tool=None):
        if not header["said"]:                    # the header comes first, whatever comes first
            header["said"] = True
            emit("agent (codex, %s)" % (header["model"] or "default model"))
        if tool is None:
            emit(line)
        else:
            agent_core.emit_row(emit, line, tool)

    calls, final, failure, done = 0, None, None, False
    open_calls, paused, capped = {}, False, False   # item id -> (name, args) without a result
    bad, readable = 0, {}              # unreadable calls in a row; call id -> readable?
    try:
        try:
            proc.stdin.write(system_prompt(project_dir, ask, auto_apply_small, apply_mode)
                             + ("\n\n" + skill if skill else "") + "\n\n"
                             + prompt_text(project_dir, text, channel, items, mentions))
            proc.stdin.close()
        except OSError:
            pass                                  # it died early: stderr says why
        for line in proc.stdout:
            try:
                event = json.loads(line)
            except ValueError:
                continue                          # not an event line
            if not isinstance(event, dict):
                continue
            kind = event.get("type")
            if kind in ("item.started", "item.completed"):
                item = event.get("item") if isinstance(event.get("item"), dict) else {}
                itype = item.get("type")
                if itype in _FOREIGN or (itype == "mcp_tool_call"
                                         and item.get("server") != SERVER):
                    failure = "Codex used a tool outside the EDA tools (%s)" % (
                        _FOREIGN.get(itype) or "MCP server %s" % item.get("server"))
                    break
                if itype == "mcp_tool_call":
                    name = str(item.get("tool") or "")
                    name = known.get(name, name)
                    iid = item.get("id")
                    if iid not in readable:       # the begin, or an end whose begin was lost
                        args = _args_of(item.get("arguments"))
                        readable[iid] = args is not None
                        if args is None:
                            # the model wrote arguments that are not JSON. It is
                            # not a tool call: say so once per slip and stop a
                            # model that cannot get out of it.
                            bad += 1
                            bad_row = tool_log.call(name, {}, iid, status="error")
                            tool_log.open.pop(bad_row["id"], None)
                            say("→ %s (the model sent unreadable arguments, "
                                "retry %d of %d)" % (name, bad, MAX_BAD_CALLS),
                                bad_row)
                        else:
                            bad = 0
                            calls += 1
                            records[iid] = tool_log.call(name, args, iid)
                            open_calls[iid] = (name, args)
                            say("→ %s %s" % (name, json.dumps(args, ensure_ascii=False)[:120]),
                                records[iid])
                            if on_activity is not None:
                                try:
                                    on_activity(agent_core.activity_of(name, args))
                                except Exception:
                                    pass          # activity never breaks a turn
                    if kind == "item.completed":
                        open_calls.pop(iid, None)
                        hit = hit or _limit_reached(threshold)
                    if kind == "item.completed" and readable[iid]:
                        record = records.get(iid) or tool_log.call(name, {}, iid)
                        failed = bool(item.get("error")) or item.get("status") == "failed"
                        say("  %s" % _result_line(item),
                            tool_log.result(record["id"], name,
                                            _result_line(item, None),
                                            True if failed else None))
                    if hit and not open_calls and calls:
                        paused = True             # the open call has its result
                        break
                    if calls >= MAX_TOOL_CALLS and (not open_calls
                                                    or calls >= MAX_TOOL_CALLS + 20):
                        paused = capped = True    # the open calls are done (or never end)
                        break
                    if bad >= MAX_BAD_CALLS:
                        failure = ("the model sent unreadable tool arguments %d times "
                                   "in a row - ask again, or pick another model in "
                                   "the settings" % bad)
                        break
                elif itype == "agent_message" and kind == "item.completed":
                    final = str(item.get("text") or "").strip()
            elif kind == "turn.completed":
                done = True
                break
            elif kind in ("turn.failed", "error"):
                err = event.get("error") if kind == "turn.failed" else event.get("message")
                err = err.get("message") if isinstance(err, dict) else err
                failure = str(err or "turn failed")[:200]
                break
    finally:
        watchdog.cancel()
        _LIMITS["value"] = None                   # the turn used quota: read it again
        if proc.poll() is None:
            if not done:
                _kill(proc)
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
        reader.join(timeout=5)

    if paused:
        result = agent_handoff.pause(
            project_dir, text, trail, calls, emit, "codex", MAX_TOOL_CALLS,
            lambda prompt: _handoff_turn(project_dir, prompt, model=model, effort=effort),
            capped, product="Codex")
        result["paused_calls"] = [{"name": n, "arguments": a} for n, a in open_calls.values()]
        return result
    if not (done or failure) and final is not None and proc.returncode == 0:
        done = True                               # a clean exit with an answer is enough
    if not done:
        if state["timed_out"]:
            failure = "no answer within %d s" % timeout
        elif not failure:
            failure = ((" ".join(stderr_tail).strip()[-200:])
                       or "codex ended without an answer (exit %s)" % proc.returncode)
        cls = CodexPartialError if calls else CodexError
        raise cls("codex failed after %d tool call(s): %s" % (calls, failure)
                  if calls else "codex failed: %s" % failure)
    final = final or "(no reply)"
    say(final)
    return {"ok": True, "text": final, "harness": "codex", "tool_calls": calls}


run = run_turn                         # the name the other harnesses use
