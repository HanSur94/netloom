"""The agent's parts.generate / parts.generate-revise tools.

They call the part generator's job functions (view_partgen) in-process - no
HTTP - and wait for the background job, so the tool result is the finished
draft with the findings of its preview. A draft is only saved in the apply
modes small / all, only when asked (save=true) and only when the preview
reports no errors; in review mode nothing is written, the draft goes to the
owner, who saves it in the part generator. The draft reference is the job id
of view_partgen (an inline draft works too).
"""

import base64
import os
import re
import time

import datasheet
import doc_tools
import edit_session
import view_partgen as vp

WAIT_TIMEOUT = 240          # s a tool call waits for the extraction job
POLL = 0.05
_SOURCES = {}               # job id -> where the draft's datasheet came from
_SOURCES_MAX = 64
_URL_RE = re.compile(r"^https?://", re.I)


def _source_of(project_dir, ref):
    """(extract/save keys of a datasheet reference, ("url"|"cached"|"file", value)):
    a URL, the stored name of a chat attachment, or a cached datasheet."""
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError("source: the name of a chat attachment, a cached "
                         "datasheet (MPN or file) or an http(s) URL")
    ref = ref.strip()
    if _URL_RE.match(ref):
        return {"url": ref}, ("url", ref)
    turn = edit_session.current_turn()
    try:
        path = doc_tools.resolve(project_dir, turn["thread"] if turn else None, ref, "pdf")
    except doc_tools.DocError as exc:
        raise ValueError(str(exc))
    if os.path.dirname(path) == datasheet.sheet_dir(project_dir):
        return {"cached": os.path.basename(path)}, ("cached", os.path.basename(path))
    return _upload(path), ("file", path)


def _upload(path):
    with open(path, "rb") as fh:
        blob = fh.read()
    return {"name": os.path.basename(path), "data": base64.b64encode(blob).decode()}


def _save_keys(origin):
    kind, value = origin
    if kind == "file":
        return _upload(value)
    return {kind: value}


def _wait(jid):
    deadline = time.time() + WAIT_TIMEOUT
    while True:
        out = vp.status(jid)
        if out["status"] == "done":
            return out
        if out["status"] == "failed":
            raise ValueError("the part could not be generated: %s" % out["reason"])
        if time.time() > deadline:
            raise ValueError("the datasheet extraction did not finish within %d s"
                             % WAIT_TIMEOUT)
        time.sleep(POLL)


def _remember(jid, origin):
    if origin is not None:
        while len(_SOURCES) >= _SOURCES_MAX:
            del _SOURCES[next(iter(_SOURCES))]
        _SOURCES[jid] = origin


def _finish(project_dir, jid, origin, want_save, apply_mode):
    done = _wait(jid)
    draft = done["draft"]
    prev = vp.preview({"draft": draft}, project_dir)
    errors, warnings = list(prev["errors"]), list(prev["warnings"])
    pins = [{k: p[k] for k in ("number", "name", "type", "page") if k in p}
            for p in draft.get("pins") or []]
    pages = prev.get("pin_pages") or {}
    out = {"ok": True, "part": draft.get("part"), "package": draft.get("package"),
           "pin_count": len(pins), "pins": pins, "pin_pages": pages,
           "pages": sorted(set(pages.values())), "errors": errors,
           "warnings": warnings, "draft": draft, "draft_ref": jid, "saved": False}
    _remember(jid, origin)
    if not want_save:
        out["note"] = "draft only, nothing was saved"
    elif errors:
        out["note"] = ("not saved: the preview reports errors; fix the draft with "
                       "parts.generate-revise and save again")
    elif apply_mode == "review":
        out["note"] = ("not saved: the apply mode is review, the draft was handed to "
                       "the owner to save in the part generator")
    else:
        body = {"draft": draft}
        if origin is not None:
            body.update(_save_keys(origin))
        with edit_session.project_lock(project_dir):
            try:
                saved = vp.save(body, project_dir)
            except vp.PartGenError as exc:
                raise ValueError("not saved: %s" % exc)
        out.update(saved=True, lib_id=saved["lib_id"], footprint=saved["footprint"],
                   note="saved to the project library as %s; place it with "
                        "design.place-symbol" % saved["lib_id"])
    return out


def _flag(arguments, key):
    value = arguments.get(key, False)
    if not isinstance(value, bool):
        raise ValueError("%s is true or false" % key)
    return value


def generate(project_dir, arguments, apply_mode="review"):
    keys, origin = _source_of(project_dir, arguments.get("source"))
    body = dict(keys, part=arguments.get("part"))
    for key in ("package_hint", "pages"):
        if arguments.get(key) is not None:
            body[key] = arguments[key]
    want_save = _flag(arguments, "save")
    try:
        jid = vp.start(body, project_dir)["job"]
    except vp.PartGenError as exc:
        raise ValueError(str(exc))
    return _finish(project_dir, jid, origin, want_save, apply_mode)


def revise(project_dir, arguments, apply_mode="review"):
    ref, revision = arguments.get("draft"), arguments.get("revision")
    origin = None
    if isinstance(ref, str):
        origin = _SOURCES.get(ref.strip())
        try:
            draft = _wait_ref(ref.strip())
        except vp.PartGenError as exc:
            raise ValueError("draft: %s" % exc)
    elif isinstance(ref, dict):
        draft = ref
    else:
        raise ValueError("draft: the draft_ref of an earlier result, or the draft itself")
    if not isinstance(revision, dict):
        raise ValueError("revision must be an object")
    revision = dict(revision)
    if revision.get("source") is not None:
        keys, origin = _source_of(project_dir, revision.pop("source"))
        revision.update(keys)
    elif origin is not None and (revision.get("pages") or revision.get("package_hint")):
        revision.update(_save_keys(origin))            # re-extract from the same sheet
    want_save = _flag(arguments, "save")
    try:
        jid = vp.revise({"draft": draft, "revision": revision}, project_dir)["job"]
    except vp.PartGenError as exc:
        raise ValueError(str(exc))
    return _finish(project_dir, jid, origin, want_save, apply_mode)


def _wait_ref(jid):
    out = vp.status(jid)
    if out["status"] != "done":
        raise vp.PartGenError(409, "that draft is not finished (%s)" % out["status"])
    return out["draft"]


def call(project_dir, name, arguments, apply_mode="review"):
    run = generate if name == "parts.generate" else revise
    return run(project_dir, arguments, apply_mode)
