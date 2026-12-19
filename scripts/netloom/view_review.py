"""Schematic review over /api/v1 and the findings a user dismissed.

  POST /api/v1/sch/review           {file?, llm?: bool} -> findings, errors
  POST /api/v1/sch/review/dismiss   {finding: {ref, severity, text}, restore?: bool}

Running the review writes nothing. Dismissals live in <project>/.netloom/review.json,
keyed by ref, severity and text; only dismiss / restore write that one file.
"""

import hashlib
import json
import os
import tempfile
import time

REVIEW_FILE = os.path.join(".netloom", "review.json")


def finding_id(finding):
    key = "\x1f".join(str(finding.get(k) or "") for k in ("ref", "severity", "text"))
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def dismissed(root):
    """{id: {...}} of the dismissed findings; a missing or broken file is empty."""
    try:
        with open(os.path.join(root, REVIEW_FILE), encoding="utf-8") as fh:
            data = json.load(fh)
        got = data.get("dismissed") if isinstance(data, dict) else None
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def run(root, path, rel, llm=True):
    """the review of one schematic, each finding with its id and dismissed flag."""
    import sch_review
    out = sch_review.review(path, project_dir=root, llm=llm)
    gone = dismissed(root)
    for finding in out["findings"]:
        finding["id"] = finding_id(finding)
        finding["dismissed"] = finding["id"] in gone
    return {"ok": True, "file": rel, "findings": out["findings"], "errors": out["errors"],
            "llm": out["llm"],
            "dismissed": sum(1 for f in out["findings"] if f["dismissed"])}


def dismiss(root, body):
    finding = body.get("finding")
    if not isinstance(finding, dict) or not all(
            isinstance(finding.get(k), str) and finding[k] for k in ("ref", "severity", "text")):
        raise ValueError("finding: {ref, severity, text}")
    fid = finding_id(finding)
    gone = dict(dismissed(root))
    if body.get("restore"):
        gone.pop(fid, None)
    else:
        gone[fid] = {"ref": finding["ref"][:120], "severity": finding["severity"][:20],
                     "text": finding["text"][:600], "ts": time.strftime("%Y-%m-%d %H:%M:%S")}
    folder = os.path.join(root, os.path.dirname(REVIEW_FILE))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"dismissed": gone}, fh, ensure_ascii=False, indent=1)
            fh.write("\n")
        os.replace(tmp, os.path.join(root, REVIEW_FILE))
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return {"ok": True, "id": fid, "dismissed": not body.get("restore")}
