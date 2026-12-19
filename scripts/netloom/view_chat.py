"""Agent chat for the v6 client (/api/v1/chat*).

Same files and contracts as the v5 / legacy pages, through netloom's own
helpers, so Hermes and the in-process agent see no difference:

  * transcript: .netloom/chat.jsonl (channel main) or .netloom/chats/<id>.jsonl
  * "hermes" mode: chat_send -> .netloom/inbox/<id>.json + immediate kanban
    dispatch (cron fallback); Hermes narrates back into the transcript
  * "agent" mode: the in-process tool loop (agent_core, needs an LLM key);
    its edits come back as ghosts (Apply / Dismiss) or auto-applied
  * workflow gate questions (.netloom/workflow/gate.json) answered in place

  GET  /api/v1/chat?channel=ID        tail, channels, dispatch, gate, ghosts, modes
  POST /api/v1/chat/send              {text, channel, mode: hermes|agent|ask, scope?, items?, mentions?,
                                       apply_mode?: review|small|all, auto_apply?, steer?: true,
                                       view?: {file, kind: schematic|pcb|3d, area: [x0,y0,x1,y1] mm,
                                       zoom, selection: [refs]}}
  `view` (what the user sees) stays on the message's transcript row for that turn only, for
  view.current; a malformed one is dropped and the message is sent without it.
  POST /api/v1/chat/stop              {channel?}  stop the channel's running agent turn
  An agent-mode send to a channel with a running turn is queued, not started: the response
  carries `queued: true` and the message id; the transcript row has `status: "queued"`, GET
  reports the channel's queued rows oldest first as `queue`, and the agent does not see them.
  When the turn ends (done, stopped or failed) the oldest queued message runs as the next
  turn with the scope, items and apply mode it was sent with.
  A send with `steer: true` on a busy channel stops the running turn (as /chat/stop does) and
  its message runs as the very next turn, ahead of the queued ones (which keep their order);
  the rows the stopped turn wrote stay before it. On an idle channel steer changes nothing.
  POST /api/v1/chat/dequeue           {channel?, id}  cancel a queued message (409 when it is not queued)
  POST /api/v1/chat/resume            {channel?}  continue a thread paused at the usage limit or the tool-call cap from the
                                      plan's handoff notes (state reports `paused: "limit"` or "calls" then)
  POST /api/v1/chat/decline-project   {channel?, id}  decline the agent's new-project proposal
  POST /api/v1/chat/answer           {id, choice, comment?}
  POST /api/v1/chat/ghost             {id, action: apply|dismiss}
  POST /api/v1/chat/ghost-batch       {action: apply-all|dismiss-all, ids?, only_small?}
  POST /api/v1/chat/rewind            {channel?, id, interleaved?: keep|include} undo the AI edits
                                      since that message of yours; its text comes back
  POST /api/v1/chat/switch-version    {channel?, message, version, interleaved?}
                                      (send takes resend_of: the rewound message -> version n+1)
  POST /api/v1/chat/plan              {plan? | patch?, notes?} the user's edit of the design plan
  POST /api/v1/chat/thread            {channel?, model?, effort?} own model/effort of a thread
                                      ('' clears); GET reports the effective ones as `thread`
  POST /api/v1/chat/rename            {channel, name} stores the name trimmed and cut to 80 characters;
                                      an empty name clears it (the derived name shows again) -> {name}
  POST /api/v1/chat/archive           {channel, archived: bool} hide / show a thread in the list (the
                                      transcript is untouched); main cannot be archived (400)
  POST /api/v1/chat/delete            {channel} remove transcript, sidecar and attachments; main (400)
                                      and a busy thread (running turn, scheduler slot or queued rows:
                                      409) are refused; an unknown thread is a 404
  POST /api/v1/chat/attach            {channel?, name, data: base64} -> {attachment: {name, type, size}}
  POST /api/v1/chat/send {mode: "run"}  starts a staged board run from the text (board_run)
  POST /api/v1/chat/run               {action: resume | abort} -> {run}
  GET  /api/v1/chat/attachment?channel=ID&name=STORED   the stored file, bound to its thread

Attachments (png / jpg / pdf, <= 10 MB) live in <project>/.netloom/attachments/<channel>/.
"""

import base64
import binascii
import json
import os
import re
import secrets
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import common  # noqa: E402

TEXT_MAX = 8 * 1024
ATTACH_MAX = 10 * 1024 * 1024
ATTACH_BODY_CAP = 14 * 1024 * 1024        # 10 MiB as base64 (4/3) plus the JSON frame
ATTACH_TYPES = {".png": ("image/png", b"\x89PNG\r\n\x1a\n"),
                ".jpg": ("image/jpeg", b"\xff\xd8\xff"),
                ".jpeg": ("image/jpeg", b"\xff\xd8\xff"),
                ".pdf": ("application/pdf", b"%PDF-")}
ATTACH_ALLOWED = "allowed types: png, jpg, pdf"
STORED_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,200}")


class ChatError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _ev():
    import netloom            # lazy: the viewer module is large
    return netloom


def hermes_backend():
    """True when the Settings panel names Hermes as the agent backend: then every
    message goes to Hermes, whatever mode the chat panel sends."""
    import settings_store
    return settings_store.agent().get("backend") == "hermes"


# ---- plan mode -------------------------------------------------------------- #
# A plan turn is a read-only turn (nothing in the design can change) that ends in a list
# of steps. The server stores that list in the plan card; an edit turn then works through it.

PLAN_BRIEF = (
    "[Plan mode] You are planning, not doing: change nothing in the design in this turn. "
    "Read what you need (the schematic, the board, the checks, the plan), then answer "
    "with a plan for the request below: what you would do and why, which choices are "
    "open, and what you need from the user. End your answer with a heading 'Plan steps' "
    "followed by a numbered list of the steps, one short line each, in the user's "
    "language. Also record the board's blocks and the role of each part with "
    "plan.update (only its blocks and parts fields; the steps are stored from your "
    "'Plan steps' list), so the plan is complete enough to build the board from. "
    "The user reads the plan and starts it in Edit mode.\n\nRequest: ")
_PLAN_HEAD_RE = re.compile(r"^\s*(?:#{1,6}\s*|\*\*)?\s*plan steps\s*:?\s*(?:\*\*)?\s*:?\s*$", re.I)
_PLAN_ITEM_RE = re.compile(r"^\s*(?:\d+[.)]|[-*\u2022])\s+(.+?)\s*$")
PLAN_STEPS_MAX = 30


def plan_steps(reply):
    """the steps under the last 'Plan steps' heading of an agent reply, as plain texts."""
    lines = str(reply or "").splitlines()
    heads = [i for i, line in enumerate(lines) if _PLAN_HEAD_RE.match(line)]
    if not heads:
        return []
    steps = []
    for line in lines[heads[-1] + 1:]:
        m = _PLAN_ITEM_RE.match(line)
        if m:
            text = re.sub(r"[*_`]+", "", m.group(1)).strip()
            if text:
                steps.append(text[:200])
        elif line.strip() and steps:
            break                          # the list has ended
    return steps[:PLAN_STEPS_MAX]


def store_plan_steps(root, result):
    """turn-end hook of a plan turn: the reply's steps become the plan's waiting steps."""
    steps = plan_steps((result or {}).get("text")) if isinstance(result, dict) else []
    if not steps:
        return
    import agent_plan
    try:
        agent_plan.update(root, {"steps": [{"text": s, "status": "waiting"} for s in steps]})
    except (ValueError, OSError):
        pass                               # a broken stored plan is reported by the card


def agent_available():
    """(available, model) of the in-process agent (an LLM key in the env)."""
    import agent_core
    import settings_store
    if settings_store.agent().get("harness") == "claude":
        import agent_claude              # Claude Code: its own login, no key
        if agent_claude.available():
            return (True, agent_claude.model_setting() or "claude code")
    if settings_store.agent().get("harness") == "codex":
        if settings_store.public()["agent_ready"]:   # CLI found and not signed out
            return (True, "codex")
    cfg = agent_core.llm_config()
    return (cfg is not None, cfg[2] if cfg else None)


def _channel(value):
    ev = _ev()
    channel = str(value or ev.CHAT_MAIN)
    if not ev.valid_channel_id(channel):
        raise ChatError(400, "bad channel")
    return channel


def _attach_dir(root, channel):
    return os.path.join(common.netloom_paths(root)["attachments"], channel)


def _stored_name_ok(name):
    return isinstance(name, str) and bool(STORED_NAME_RE.fullmatch(name)) and ".." not in name


def attachment_info(root, channel, name):
    """{name, type, size} of a stored attachment of this thread, else None."""
    if not _stored_name_ok(name) or not _ev().valid_channel_id(channel):
        return None
    ext = os.path.splitext(name)[1].lower()
    path = os.path.join(_attach_dir(root, channel), name)
    if ext not in ATTACH_TYPES or os.path.islink(path) or not os.path.isfile(path):
        return None
    return {"name": name, "type": ATTACH_TYPES[ext][0], "size": os.path.getsize(path)}


def list_attachments(root, channel):
    """Attachments of one thread as [{name, type, size}], sorted by name."""
    folder = _attach_dir(root, _channel(channel))
    names = sorted(os.listdir(folder)) if os.path.isdir(folder) else []
    return [i for i in (attachment_info(root, channel or _ev().CHAT_MAIN, n) for n in names) if i]


def read_attachment(root, channel, name):
    """(bytes, mime) of a stored attachment; ChatError 400 / 404."""
    channel = _channel(channel)
    if not _stored_name_ok(name):
        raise ChatError(400, "bad attachment name")
    info = attachment_info(root, channel, name)
    if not info:
        raise ChatError(404, "attachment not found")
    try:
        with open(os.path.join(_attach_dir(root, channel), name), "rb") as fh:
            return fh.read(), info["type"]
    except OSError:
        raise ChatError(404, "attachment not found")


def attach(root, body):
    """Validate everything, then write the file; nothing touches the disk before."""
    channel = _channel(body.get("channel"))
    name = body.get("name")
    if (not isinstance(name, str) or not name or len(name) > 200 or ".." in name
            or "/" in name or "\\" in name or "\0" in name):
        raise ChatError(400, "bad file name")
    ext = os.path.splitext(name)[1].lower()
    if ext not in ATTACH_TYPES:
        raise ChatError(415, "file type not accepted (%s)" % ATTACH_ALLOWED)
    data = body.get("data")
    if not isinstance(data, str) or not data.strip():
        raise ChatError(400, "empty file")
    if len(data) // 4 * 3 > ATTACH_MAX + 3:
        raise ChatError(413, "file over 10 MB")
    try:
        blob = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise ChatError(400, "data is not valid base64")
    if len(blob) > ATTACH_MAX:
        raise ChatError(413, "file over 10 MB")
    if not blob.startswith(ATTACH_TYPES[ext][1]):
        raise ChatError(415, "content does not match %s (%s)" % (ext, ATTACH_ALLOWED))
    stem = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.splitext(name)[0]).lstrip("._-")[:60] or "file"
    stored = "%s-%s%s" % (stem, secrets.token_hex(4), ext)
    folder = _attach_dir(root, channel)
    os.makedirs(folder, exist_ok=True)
    tmp = os.path.join(folder, ".tmp-" + secrets.token_hex(8))
    try:
        with open(tmp, "wb") as fh:
            fh.write(blob)
        os.replace(tmp, os.path.join(folder, stored))
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return {"ok": True, "channel": channel,
            "attachment": {"name": stored, "type": ATTACH_TYPES[ext][0], "size": len(blob)}}


def _quota(harness):
    """Usable quota readings of the active harness, five_hour first; [] when none."""
    import time
    try:
        if harness == "claude":
            import agent_claude
            readings = list(agent_claude.QUOTA.values())
        elif harness == "codex":
            import agent_codex
            readings = agent_codex.limits()
        else:
            return []
        now = time.time()
        return sorted((dict(r) for r in readings
                       if r.get("resets_at") is None or r["resets_at"] > now),
                      key=lambda r: r["window"] != "five_hour")
    except Exception:
        return []                              # a gauge never breaks the chat state


def thread_info(root, channel):
    """Effective model/effort of a channel: its own values, else the global defaults."""
    import chat_threads
    import settings_store
    own = chat_threads.read(root, channel)
    a = settings_store.agent()
    claude = a.get("harness") == "claude"
    provider = settings_store.provider(a)
    if claude:
        import agent_claude
        default_model = str(a.get("claude_model") or "")
        efforts = agent_claude.effort_levels()
    elif a.get("harness") == "codex":          # the models its CLI offers
        import agent_codex
        listed = agent_codex.models()
        default = next((m for m in listed if m.get("isDefault")), None) or (listed[0] if listed else None)
        default_model = default["id"] if default else "default model"
        chosen = next((m for m in listed if m["id"] == (own["model"] or default_model)), None)
        efforts = agent_codex.efforts_of(chosen)
    else:
        cfg = settings_store.resolved()
        default_model = cfg[2] if cfg else ""
        efforts = list(settings_store.EFFORTS) if provider in settings_store.REASONING_PROVIDERS else []
    default_effort = a.get("effort") if a.get("effort") in settings_store.EFFORTS else ""
    if a.get("harness") == "codex" and not claude:
        models = [m["id"] for m in listed]
    else:
        models = next((list(m) for pid, _l, _b, m in settings_store.PROVIDERS if pid == provider), [])
    quota = _quota(a.get("harness"))
    return {**({"quota": quota} if quota else {}),
            "model": own["model"] or default_model,
            "model_source": "thread" if own["model"] else "default",
            "effort": own["effort"] or default_effort,
            "effort_source": "thread" if own["effort"] else "default",
            "model_default": default_model, "effort_default": default_effort,
            "models": models, "efforts": efforts}


def thread(root, body):
    import chat_threads
    channel = _channel(body.get("channel"))
    patch = {}
    for field in chat_threads.FIELDS:
        if field in body:
            patch[field] = body[field]
    try:
        chat_threads.write(root, channel, **patch)
    except ValueError as exc:
        raise ChatError(400, str(exc))
    return {"ok": True, "channel": channel, "thread": thread_info(root, channel)}


def _known_thread(root, body):
    """the body's channel id; 400 when absent or malformed, 404 when neither its
    transcript nor its sidecar exists (main always exists). Creates nothing."""
    import chat_threads
    ev = _ev()
    if not isinstance(body.get("channel"), str):
        raise ChatError(400, "bad channel")
    channel = _channel(body["channel"])
    if channel != ev.CHAT_MAIN and not any(
            os.path.exists(p) for p in (ev.chat_path(root, channel), chat_threads.sidecar_path(root, channel))):
        raise ChatError(404, "unknown thread")
    return channel


def rename(root, body):
    import chat_threads
    channel = _known_thread(root, body)
    try:
        chat_threads.write(root, channel, name=body.get("name"))
    except ValueError as exc:
        raise ChatError(400, str(exc))
    ev = _ev()
    rows, _ = ev.read_chat_rows(ev.chat_path(root, channel), limit=None)
    return {"ok": True, "channel": channel,
            "name": ev.channel_name(channel, chat_threads.read_meta(root, channel)["name"], rows)}


SUMMARY_MAX_CHARS = 24000       # conversation text sent to the model (the recent part)
SUMMARY_ROW_CHARS = 4000        # one long message is cut to this many characters
SUMMARY_INSTRUCTION = (
    "Summarize the chat below in a short note a fresh chat can start from. Cover "
    "exactly three things as brief bullet lists: decisions made, open points still "
    "to do, and files touched. Reply with the note only.\n\n")


def _summary_prompt(rows):
    """rows -> the prompt text; the newest messages win when the thread is long."""
    lines, used = [], 0
    for row in reversed(rows):
        text = str(row.get("text") or "").strip()
        if not text:
            continue
        line = "%s: %s" % (row.get("role") or "user", text[:SUMMARY_ROW_CHARS])
        if lines and used + len(line) > SUMMARY_MAX_CHARS:
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(reversed(lines))


def summarize(root, body):
    """POST /api/v1/chat/summarize {channel} -> {ok, summary}. One model call on the
    chat's backend; reads the thread and writes nothing."""
    import view_projects
    ev = _ev()
    channel = _known_thread(root, body)
    if not agent_available()[0]:
        raise ChatError(503, "the in-app agent is not available")
    rows, _ = ev.read_chat_rows(ev.chat_path(root, channel), limit=None)
    conversation = _summary_prompt(rows)
    if not conversation:
        raise ChatError(400, "this thread is empty: nothing to summarize")
    try:
        answer = str(view_projects._complete(SUMMARY_INSTRUCTION + conversation) or "").strip()
    except view_projects.ProjectError as exc:
        raise ChatError(exc.code, str(exc))
    except Exception as exc:                    # any backend failure ends as a readable 502
        raise ChatError(502, "summary failed: %s" % str(exc)[:200])
    if not answer:
        raise ChatError(502, "the model returned an empty summary")
    return {"ok": True, "summary": answer}


def archive(root, body):
    import chat_threads
    channel = _known_thread(root, body)
    if channel == _ev().CHAT_MAIN:
        raise ChatError(400, "the main thread cannot be archived")
    if not isinstance(body.get("archived"), bool):
        raise ChatError(400, "archived must be true or false")
    chat_threads.write(root, channel, archived=body["archived"])
    return {"ok": True, "channel": channel, "archived": body["archived"]}


def delete(root, body):
    import shutil
    import chat_threads
    import chat_versions
    ev = _ev()
    channel = _known_thread(root, body)
    if channel == ev.CHAT_MAIN:
        raise ChatError(400, "the main thread cannot be deleted")
    with ev.AGENT_QUEUE_LOCK:              # no send can queue or start a turn meanwhile
        if ev.agent_turn_busy(root, channel) or channel in ev.agent_turn_states(root) \
                or ev.chat_queue(root, channel):
            raise ChatError(409, "the thread is busy")
        for path in (ev.chat_path(root, channel), chat_threads.sidecar_path(root, channel),
                     chat_versions._path(root, channel)):
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
        shutil.rmtree(_attach_dir(root, channel), ignore_errors=True)
    return {"ok": True, "channel": channel}


def state(root, channel=None):
    ev = _ev()
    channel = _channel(channel)
    busy = ev.agent_turn_busy(root, channel)      # before the rows: idle means the rows are final
    rows, skipped = ev.read_chat_tail(root, channel=channel, talk=ev.CHAT_TALK)
    dispatch, errors = ev.read_dispatch(root)
    ok, model = agent_available()
    import chat_versions
    rows = chat_versions.annotate(rows, chat_versions.load(root, channel))
    paused = {"paused": _paused(rows)} if _paused(rows) else {}   # absent unless a run paused
    return {"ok": True, "channel": channel, "rows": rows, "skipped": skipped,
            "channels": ev.list_channels(root), "dispatch": dispatch,
            "dispatch_errors": errors[:10], "gate": ev.read_gate(root),
            "ghosts": ev.read_ghosts(root), "busy": busy,
            "queue": ev.chat_queue(root, channel),
            "turns": ev.agent_turn_states(root),
            "usage_total": ev.chat_usage_total(root, channel),
            "modes": {"hermes": True, "agent": ok, "agent_model": model,
                      "backend": "hermes" if hermes_backend() else "agent"},
            "thread": thread_info(root, channel), "run": run_state(root),
            "proposal": proposal_read(root, channel),
            **plan_state(root), **paused}


# ---- new-project proposal of the agent (agent.propose-project) ------------ #
# One open proposal per thread, in .workflow/proposals/<channel>.json: the chat
# state hands it to the card; accepting goes through create_project, declining
# through decline_project. Recording a proposal creates nothing.

def _proposal_path(root, channel):
    return os.path.join(_ev().state_path(root, "workflow"), "proposals", "%s.json" % _channel(channel))


def proposal_read(root, channel=None):
    prop = _ev().read_json(_proposal_path(root, channel))
    return prop if isinstance(prop, dict) else None


def proposal_open(root, prop_id, channel=None):
    prop = proposal_read(root, channel)
    return bool(prop) and isinstance(prop_id, str) and prop.get("id") == prop_id


def proposal_close(root, prop_id, channel=None):
    """Close the open proposal `prop_id`; False when it is not open (nothing changes)."""
    if not proposal_open(root, prop_id, channel):
        return False
    try:
        os.remove(_proposal_path(root, channel))
    except OSError:
        pass
    return True


def proposal_record(root, channel, fields):
    """Store the agent's proposal (replacing an open one) -> the stored dict."""
    import view_projects
    prop = {"id": secrets.token_hex(4)}
    for key in ("name", "folder", "description", "prompt"):
        val = fields.get(key)
        prop[key] = val.strip() if isinstance(val, str) else ""
    prop["description"] = prop["description"][:500]
    prop["prompt"] = prop["prompt"][:TEXT_MAX]
    try:
        prop["base"] = view_projects._base()
    except view_projects.ProjectError:
        prop["base"] = ""
    prop["problem"] = view_projects.card_problem(prop["name"], prop["folder"])
    path = _proposal_path(root, channel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(prop, fh, ensure_ascii=False)
    os.replace(tmp, path)
    return prop


def decline_project(root, body):
    """The user declined the agent's proposal: close it, nothing is created, and the
    agent is told in a new turn (queued when a turn still runs)."""
    channel = _channel(body.get("channel"))
    prop = proposal_read(root, channel)
    if not proposal_close(root, str(body.get("id") or ""), channel):
        raise ChatError(409, "that project proposal is no longer open")
    text = ("I declined the new project '%s': it was not created. Tell me briefly "
            "that it was not created." % prop.get("name", ""))
    try:
        send(root, {"text": text, "channel": channel, "mode": "agent"})
    except ChatError:                      # no agent: the line still goes to the thread
        _ev().chat_append(root, text, secrets.token_hex(4), channel=channel, role="user")
    return {"ok": True}


def _paused(rows):
    """How the thread is paused: "limit" (usage limit) or "calls" (the tool-call
    cap) when its last row is that note, else "". Any later row (a resume, a new
    message) means the pause is over."""
    how = rows[-1].get("paused") if rows else None
    return how if how in ("limit", "calls") else ""


def run_state(root):
    """The project's board run for the stage strip (None when there is none)."""
    import board_run
    try:
        return board_run.state(root)
    except Exception:
        return None


def run_action(root, body):
    """resume a stalled stage | abort the open run."""
    import board_run
    action = str(body.get("action") or "")
    try:
        if action == "resume":
            if not agent_available()[0]:
                raise ChatError(503, "the in-app agent is not available")
            return {"ok": True, "run": board_run.resume(root)}
        if action == "abort":
            return {"ok": True, "run": board_run.abort(root)}
    except board_run.RunError as exc:
        raise ChatError(exc.code, str(exc))
    raise ChatError(400, "action: resume or abort")


def plan_state(root):
    """{"plan", "notes"} of the project; a plan that cannot be read comes as an
    empty one with "plan_error", so the rest of the chat state still arrives."""
    import agent_plan
    out = {"plan": agent_plan.empty_plan(), "notes": ""}
    try:
        out["plan_mtime"] = os.path.getmtime(agent_plan._paths(root)[1])
    except OSError:
        pass                                 # no plan file: the key stays absent
    try:
        out["notes"] = agent_plan.load_notes(root)
        out["plan"] = agent_plan.load_plan(root)
    except (ValueError, OSError) as exc:
        out["plan_error"] = str(exc)[:300]
    return out


def plan(root, body):
    """The user's edit of the plan card: the same validated path as plan.update.

    `plan` replaces the stored plan whole (the card sends what it shows);
    `patch` is a JSON merge patch like the tool's; `notes` the new notes text.
    """
    import agent_plan
    patch, notes = body.get("patch"), body.get("notes")
    try:
        if body.get("plan") is not None:
            if not isinstance(body["plan"], dict):
                raise ValueError("plan must be an object")
            saved, text = agent_plan.replace(root, body["plan"], notes)
        else:
            saved, text = agent_plan.update(root, patch, notes)
    except ValueError as exc:
        raise ChatError(400, str(exc)[:300])
    return {"ok": True, "plan": saved, "notes": text}


def _open_question(root):
    """The agent.ask gate in the slot (answered or not), else None."""
    ev = _ev()
    wf = ev.state_path(root, "workflow")
    gate = ev.read_json(os.path.join(wf, "gate.json"))
    if not isinstance(gate, dict) or gate.get("kind") != "agent_question":
        return None
    reply = ev.read_json(os.path.join(wf, "answer.json"))
    gate["_answered"] = isinstance(reply, dict) and str(reply.get("id")) == str(gate.get("id"))
    return gate


def _withdraw_question(root):
    """A new message instead of an answer: the open question is off the table."""
    gate = _open_question(root)
    if gate and not gate["_answered"]:
        try:
            os.remove(os.path.join(_ev().state_path(root, "workflow"), "gate.json"))
        except OSError:
            pass


def _attachments(root, channel, names):
    """[{name, type, size}] for stored names of this thread; ChatError 400 otherwise."""
    if names is None:
        return []
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise ChatError(400, "attachments: list of stored names")
    infos = [attachment_info(root, channel, n) for n in names]
    if not all(infos):
        raise ChatError(400, "attachment not stored in this thread")
    return infos


def _check_skill(root, body, channel, text, mode):
    """The skill name of a send (None without one); ChatError 400 for one that is
    not there (any more) or cannot be used in this mode. For the in-app agent
    the reason is also said in the thread (a row chat_history skips); a
    dispatched message (hermes) only gets the error, the composer shows it."""
    skill = body.get("skill")
    if skill is None or skill == "":
        return None
    import skills
    import settings_store
    if mode in ("agent", "ask", "plan"):
        reason = skills.resolve(root, skill, text, "ask" if mode == "plan" else mode,
                                settings_store.agent().get("harness") or "native")[1]
    elif mode in skills.MODES:
        reason = skills.resolve(root, skill, text, mode)[1]
        if reason:
            raise ChatError(400, reason)
    else:
        reason = "skills need the in-app agent (agent or ask mode)"
    if reason:
        _ev().chat_append(root, "skill refused: %s" % reason, None, channel=channel,
                          role="agent", extra={"skill_refused": True})
        raise ChatError(400, reason)
    return skill


def plan_run_prompt(root, channel, limit):
    """The prompt of a run started from the plan: the text of the last Plan-mode
    request, then the plan's steps, cut to `limit`."""
    ev = _ev()
    rows, _ = ev.read_chat_tail(root, channel=channel, talk=ev.CHAT_TALK)
    request = next((str(r.get("text") or "").strip() for r in reversed(rows)
                    if r.get("role") == "user" and r.get("plan_mode")), None)
    import board_run
    steps = board_run.plan_steps_text(root)
    if request is None or not steps:
        raise ChatError(400, "ask for a plan in Plan mode first: a board run from the "
                             "plan needs a Plan-mode request and plan steps")
    return ("%s\n\nPlan steps:\n%s" % (request, steps)).strip()[:limit]


def send(root, body):
    ev = _ev()
    text = str(body.get("text") or "").strip()
    if not text and not (body.get("mode") == "run" and body.get("from_plan") is True):
        raise ChatError(400, "empty message")
    if len(text) > TEXT_MAX:
        raise ChatError(413, "message over 8 KB")
    channel = _channel(body.get("channel"))
    scope = ev.clean_scope(body.get("scope") or [])
    attachments = _attachments(root, channel, body.get("attachments"))
    skill = _check_skill(root, body, channel, text, body.get("mode") or "hermes")
    msg_id = secrets.token_hex(4)
    version = None
    if body.get("resend_of") is not None:
        import chat_versions
        if body.get("mode") not in ("agent", "ask", "plan"):
            raise ChatError(400, "resend_of needs the in-app agent")
        if not agent_available()[0]:
            raise ChatError(503, "the in-app agent is not available")
        try:
            version = chat_versions.resend_fields(root, channel, str(body["resend_of"]), msg_id)
        except chat_versions.VersionError as exc:
            raise ChatError(400, str(exc))
    _withdraw_question(root)
    mode = body.get("mode") or "hermes"
    import view_projects
    if view_projects.is_preview_dir(root):
        # a BoardRepo preview is read-only: the in-app agent answers (forced to ask), but a
        # staged board run or an external Hermes backend could write into the cache
        if mode == "run" or hermes_backend():
            raise ChatError(409, view_projects.PREVIEW_READONLY)
        if mode == "hermes":
            mode = "ask"
    if mode in ("agent", "ask", "plan") and hermes_backend():
        mode = "hermes"                     # Hermes is chosen in the settings, not per message
    if mode == "run":                       # a staged whole-board run from this prompt
        if not agent_available()[0]:
            raise ChatError(503, "a board run needs the in-app agent (set a provider in "
                                 "the settings)")
        import board_run
        if (board_run.load(root) or {}).get("status") in ("running", "waiting"):
            raise ChatError(409, "a board run is already open in this project; finish "
                                 "or abort it first")
        from_plan = body.get("from_plan") is True
        if from_plan:
            text = plan_run_prompt(root, channel, board_run.PROMPT_MAX)
        ev.chat_append(root, text, msg_id, channel=channel, role="user",
                       scope=scope, attachments=attachments)
        try:
            board_run.start(root, text, channel, from_plan=from_plan)
        except board_run.RunError as exc:
            raise ChatError(exc.code, str(exc))
        return {"ok": True, "id": msg_id, "channel": channel, "mode": mode}
    if mode in ("agent", "ask", "plan"):
        if not agent_available()[0]:
            raise ChatError(503, "in-app agent needs OPENROUTER_API_KEY or OPENAI_API_KEY "
                                 "(or the Claude Code harness in the settings)")
        items = body.get("items") if isinstance(body.get("items"), list) else []
        items = [str(i) for i in items if ev.MODEL_EDIT_ITEM_ID_RE.fullmatch(str(i))][:64]
        import agent_core
        plan = mode == "plan"
        ask = mode == "ask" or plan         # both are read-only turns
        try:
            apply_mode = agent_core.apply_mode_of(body)
        except ValueError as exc:
            raise ChatError(400, str(exc))
        mentions = ev.clean_mentions(body.get("mentions"))
        import view_current
        view = view_current.clean_view(body.get("view"))
        with ev.AGENT_QUEUE_LOCK:           # busy check + enqueue/start vs. a turn's end
            queue = not ask and ev.agent_turn_busy(root, channel)
            steer = queue and body.get("steer") is True
            extra = dict(version or {}, **({"status": "queued", "apply_mode": apply_mode} if queue else {}),
                         **({"steer": True} if steer else {}),
                         **({"skill": skill} if skill else {}),
                         **({"view": view} if view else {}),
                         **({"plan_mode": True} if plan else {}))
            ev.chat_append(root, text, msg_id, channel=channel, role="user",
                           scope=scope, items=items, mentions=mentions,
                           attachments=attachments, **({"extra": extra} if extra else {}))
            if queue:                       # runs when the running turn has ended
                if steer:                   # ... and first: stop the turn that runs now
                    ev.agent_turn_stop(root, channel)
                return {"ok": True, "id": msg_id, "channel": channel, "mode": mode, "queued": True}
            # a read-only turn applies nothing, whatever mode the panel is in
            ev.start_agent_turn(root, (PLAN_BRIEF + text) if plan else text, msg_id, channel,
                                items, "review" if ask else apply_mode,
                                ask=ask, mentions=mentions, skill=skill, plan=plan,
                                **({"done": lambda result: store_plan_steps(root, result)}
                                   if plan else {}))
    elif mode == "hermes":
        ev.chat_send(root, text, msg_id, channel=channel, scope=scope, attachments=attachments)
    else:
        raise ChatError(400, "mode: agent, ask, plan, run or hermes")
    return {"ok": True, "id": msg_id, "channel": channel, "mode": mode}


RESUME_TEXT = "Resume from the handoff notes"


def resume(root, body):
    """Continue a run that paused at the usage limit or the tool-call cap: a new agent turn on the
    thread, given the handoff notes from the plan. The user row it adds ends the
    paused state."""
    import agent_claude
    import agent_plan
    import agent_core
    ev = _ev()
    channel = _channel(body.get("channel"))
    if not agent_available()[0]:
        raise ChatError(503, "the in-app agent is not available")
    if ev.agent_turn_busy(root, channel):
        raise ChatError(409, "a turn is already running on this thread")
    rows, _ = ev.read_chat_tail(root, channel=channel, talk=ev.CHAT_TALK)
    if not _paused(rows):
        raise ChatError(409, "this thread is not paused")
    notes = agent_plan.load_notes(root)
    handoff = (agent_claude.HANDOFF_HEADING + notes.split(agent_claude.HANDOFF_HEADING, 1)[1]
               if agent_claude.HANDOFF_HEADING in notes else notes).strip()
    import agent_scope
    prompt = ("%s Continue "
              "the work from the handoff notes below, from where they say it stopped; "
              "do not start over.\n\n%s"
              % (agent_scope.RESUME_LEAD, handoff or "(no handoff notes were stored)"))
    msg_id = secrets.token_hex(4)
    ev.chat_append(root, RESUME_TEXT, msg_id, channel=channel, role="user")
    ev.start_agent_turn(root, prompt, msg_id, channel, [],
                        agent_core.apply_mode_of(body))
    return {"ok": True, "id": msg_id, "channel": channel}


def dequeue(root, body):
    """cancel a queued message; 409 when it is not queued (any more)."""
    if not _ev().chat_dequeue(root, _channel(body.get("channel")), str(body.get("id") or "")):
        raise ChatError(409, "that message is not queued")
    return {"ok": True}


def stop(root, body):
    _ev().agent_turn_stop(root, _channel(body.get("channel")))
    return {"ok": True}


def answer(root, body):
    msg_id = str(body.get("id") or "")
    if not re.fullmatch(r"[\w.-]{1,64}", msg_id):
        raise ChatError(400, "bad gate id")
    choice, comment = str(body.get("choice") or ""), str(body.get("comment") or "")[:2000]
    import board_run
    question = _open_question(root)
    if question and str(question.get("id")) == msg_id and question["_answered"]:
        raise ChatError(409, "that question is no longer open")
    ev = _ev()
    wf = ev.state_path(root, "workflow")
    stage_gate = ev.read_json(os.path.join(wf, "gate.json"))
    if board_run.is_gate(stage_gate) and str(stage_gate.get("id")) == msg_id:
        reply = ev.read_json(os.path.join(wf, "answer.json"))
        if isinstance(reply, dict) and str(reply.get("id")) == msg_id:
            raise ChatError(409, "that question is no longer open")
        if choice != "abort" and not agent_available()[0]:
            raise ChatError(503, "the in-app agent is not available")
    out = ev.gate_answer(root, msg_id, choice, comment)
    if out is None:
        raise ChatError(400, "not one of the gate's choices")
    if not out:
        raise ChatError(409, "that question is no longer open")
    if question:
        _continue_after_answer(root, question, choice, comment)
    elif board_run.is_gate(stage_gate) and str(stage_gate.get("id")) == msg_id:
        board_run.on_answer(root, stage_gate, choice, comment)
    return {"ok": True}


def _continue_after_answer(root, gate, choice, comment):
    """The answer to an agent.ask: a user line, then a new turn with it."""
    ev = _ev()
    label = next((str(o.get("label") or choice) for o in gate.get("options") or []
                  if isinstance(o, dict) and o.get("id") == choice), choice)
    text = (label + " - " + comment if label and comment else label or comment)
    channel = gate.get("channel")
    channel = channel if isinstance(channel, str) and ev.valid_channel_id(channel) else ev.CHAT_MAIN
    msg_id = secrets.token_hex(4)
    ev.chat_append(root, text, msg_id, channel=channel, role="user")
    import board_run
    if board_run.pending_question(root, gate.get("id")) and agent_available()[0]:
        board_run.on_question_answer(root, text)     # the stage goes on, not a free turn
        return
    if not agent_available()[0]:
        ev.chat_append(root, "your answer is saved, but no agent is available to "
                             "continue (needs OPENROUTER_API_KEY or OPENAI_API_KEY, "
                             "or the Claude Code harness in the settings)",
                       secrets.token_hex(4), channel=channel, role="agent")
        return
    ev.start_agent_turn(root, text, msg_id, channel, [],
                        gate.get("apply_mode") or bool(gate.get("auto_apply")))


def _versioned(root, body, action):
    """rewind / switch-version: refuse while the thread works; a conflict with
    other edits comes back as {done: false, conflict} for the user to decide."""
    import chat_versions
    ev = _ev()
    channel = _channel(body.get("channel"))
    if ev.agent_turn_busy(root, channel):
        raise ChatError(409, "the agent is still working in this thread; stop it first")
    # the same window as state(): every message the chat shows can be rewound or switched
    rows = ev.read_chat_tail(root, channel=channel, talk=ev.CHAT_TALK)[0]
    try:
        out = action(chat_versions, ev, channel, rows)
    except chat_versions.Conflict as exc:
        return {"ok": True, "done": False, "channel": channel,
                "conflict": {"kind": "interleaved", "edits": exc.edits[:50],
                             "message": "%d edit(s) were made in the design after this "
                                        "message that are not the agent's from this thread."
                                        % len(exc.edits),
                             "choices": [{"id": "keep", "label": "Keep my edits"},
                                         {"id": "include", "label": "Undo them too"}]}}
    except chat_versions.VersionError as exc:
        raise ChatError(400, str(exc))
    return dict({"ok": True, "done": True, "channel": channel}, **out)


def rewind(root, body):
    return _versioned(root, body, lambda cv, ev, channel, rows: cv.rewind(
        root, channel, rows, str(body.get("id") or ""), body.get("interleaved"), ev))


def switch_version(root, body):
    return _versioned(root, body, lambda cv, ev, channel, rows: cv.switch(
        root, channel, rows, str(body.get("message") or ""), body.get("version"),
        body.get("interleaved"), ev))


def rerun(root, ghost_id):
    """A stale ghost again: drop it and ask the agent for that one edit anew,
    on the file as it is now, in the thread it came from. Only this edit is
    asked for, not the whole message it came from: the other edits of that
    message are applied or still staged, asking for them again would stage
    them twice."""
    ev = _ev()
    entry = next((g for g in ev.read_ghosts(root) if g.get("id") == ghost_id), None)
    if entry is None:
        raise ChatError(400, "unknown ghost")
    if entry.get("status") != "stale":
        raise ChatError(400, "only a stale edit can be re-run")
    channel = entry.get("channel")
    channel = channel if isinstance(channel, str) and ev.valid_channel_id(channel) else ev.CHAT_MAIN
    if not agent_available()[0]:
        raise ChatError(503, "the in-app agent is not available")
    args = entry.get("args") or {}
    if entry.get("op") == "board-tool":
        what = "%s %s" % (args.get("tool"), json.dumps(args.get("arguments"), ensure_ascii=False))
    else:
        what = "%s %s" % (entry.get("op"), json.dumps(args, ensure_ascii=False))
    text = ("Redo one staged edit that no longer fits %s: %s\n"
            "Why it did not fit: %s\n"
            "Read the file as it is now, then stage this one edit again so that it does "
            "what it was meant to do, or say that it is no longer needed. Stage nothing else."
            % (entry.get("file"), what[:1500],
               entry.get("stale_reason") or "the file changed since it was proposed"))
    ev.ghost_resolve(root, ghost_id, "dismiss")
    msg_id = secrets.token_hex(4)
    # the skill of the message it came from still applies (when that row is still in reach)
    origin = next((r for r in ev.read_chat_tail(root, limit=5000, channel=channel)[0]
                   if r.get("id") == entry.get("msg") and r.get("role") == "user"), None)
    skill = (origin or {}).get("skill")
    ev.chat_append(root, text, msg_id, channel=channel, role="user",
                   **({"extra": {"skill": skill}} if skill else {}))
    state = ev.start_agent_turn(root, text, msg_id, channel, [], "review", skill=skill)
    return {"ok": True, "id": ghost_id, "status": "rerun", "channel": channel,
            "message": msg_id, "turn": state}


def ghost(root, body):
    if str(body.get("action") or "") == "rerun":
        return rerun(root, str(body.get("id") or ""))
    report, err = _ev().ghost_resolve(root, str(body.get("id") or ""), str(body.get("action") or ""))
    if err:
        raise ChatError(400, err)
    return dict({"ok": True}, **report)


def ghost_batch(root, body):
    """Apply or dismiss all staged edits (or the named ids), in queue order."""
    action = {"apply-all": "apply", "dismiss-all": "dismiss"}.get(str(body.get("action") or ""))
    if action is None:
        raise ChatError(400, "bad action")
    report, err = _ev().ghost_batch(root, action, body.get("ids"), bool(body.get("only_small")))
    if err:
        raise ChatError(400, err)
    return dict({"ok": True}, **report)


def signature(root):
    """Change key of everything the chat panel shows (push channel)."""
    sig = [("turns", _ev().agent_turns_generation(root))]    # busy flags; never repeats
    sp = common.netloom_paths(root)
    wf = sp["workflow"]
    paths = [sp["chat"], sp["chat_thread"], sp["ghosts"],
             os.path.join(wf, "gate.json"), os.path.join(wf, "answer.json"),
             os.path.join(wf, "run.json")]
    paths += [os.path.join(root, ".netloom", n) for n in ("plan.json", "notes.md")]
    for full in (sp["chats"], sp["inbox"], os.path.join(root, ".netloom", "chat-versions")):
        if os.path.isdir(full):
            paths += [os.path.join(full, n) for n in sorted(os.listdir(full))]
    for p in paths:
        try:
            st = os.stat(p)
            sig.append((p, st.st_mtime_ns, st.st_size))
        except OSError:
            pass
    return tuple(sig)


def get(path, qs, root):
    if path == "/api/v1/chat":
        return state(root, (qs.get("channel") or [None])[0])
    if path == "/api/v1/chat/skills":
        import skills
        try:
            return skills.list_skills(root, (qs.get("mode") or [None])[0] or None,
                                      (qs.get("harness") or [None])[0] or None)
        except ValueError as exc:
            raise ChatError(400, str(exc))
    raise ChatError(404, "unknown chat endpoint")


def post(path, body, root):
    if path == "/api/v1/chat/send":
        return send(root, body)
    if path == "/api/v1/chat/resume":
        return resume(root, body)
    if path == "/api/v1/chat/dequeue":
        return dequeue(root, body)
    if path == "/api/v1/chat/stop":
        return stop(root, body)
    if path == "/api/v1/chat/answer":
        return answer(root, body)
    if path == "/api/v1/chat/decline-project":
        return decline_project(root, body)
    if path == "/api/v1/chat/ghost":
        return ghost(root, body)
    if path == "/api/v1/chat/ghost-batch":
        return ghost_batch(root, body)
    if path == "/api/v1/chat/attach":
        return attach(root, body)
    if path == "/api/v1/chat/rewind":
        return rewind(root, body)
    if path == "/api/v1/chat/switch-version":
        return switch_version(root, body)
    if path == "/api/v1/chat/plan":
        return plan(root, body)
    if path == "/api/v1/chat/thread":
        return thread(root, body)
    if path == "/api/v1/chat/summarize":
        return summarize(root, body)
    if path == "/api/v1/chat/rename":
        return rename(root, body)
    if path == "/api/v1/chat/archive":
        return archive(root, body)
    if path == "/api/v1/chat/delete":
        return delete(root, body)
    if path == "/api/v1/chat/run":
        return run_action(root, body)
    raise ChatError(404, "unknown chat endpoint")
