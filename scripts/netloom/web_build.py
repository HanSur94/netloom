"""Source state of the v6 web client build (web/dist).

One definition, two users: the web build calls this file after `vite build`
to write the record (`python3 scripts/netloom/web_build.py web/dist`), and the
server calls check() to learn whether web/dist still matches the checkout.
Stale = the hash over web/src, web/index.html and web/package-lock.json
differs from the recorded one, or there is no record. The git commit is
recorded for information only. Standard library only.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RECORD_NAME = "build-record.json"
INSTALL_COMMAND = "npm --prefix web install && npm --prefix web run build"
BUILD_COMMAND = "npm --prefix web run build"
_SOURCES = ("web/src", "web/index.html", "web/package-lock.json")


def _source_files(repo):
    for rel in _SOURCES:
        path = os.path.join(repo, *rel.split("/"))
        if os.path.isfile(path):
            yield rel, path
        for base, dirs, files in os.walk(path):
            dirs.sort()
            for name in sorted(files):
                full = os.path.join(base, name)
                yield os.path.relpath(full, repo).replace(os.sep, "/"), full


def source_hash(repo=REPO):
    digest = hashlib.sha256()
    for rel, path in sorted(_source_files(repo)):
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except OSError:
            continue
        digest.update(rel.encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(data).digest())
    return digest.hexdigest()


def git_commit(repo=REPO):
    """HEAD commit of the checkout, None without git or outside a repository."""
    try:
        out = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], capture_output=True,
                             text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    sha = out.stdout.strip()
    return sha if out.returncode == 0 and sha else None


def write_record(dist, repo=REPO):
    record = {"commit": git_commit(repo), "source_hash": source_hash(repo),
              "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    os.makedirs(dist, exist_ok=True)
    with open(os.path.join(dist, RECORD_NAME), "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=2)
        fh.write("\n")
    return record


def check(dist, repo=REPO):
    """{stale, missing, recorded_*/current_*, message} for the build in dist."""
    current = {"commit": git_commit(repo), "hash": source_hash(repo)}
    out = {"stale": False, "missing": False, "recorded_commit": None, "recorded_hash": None,
           "current_commit": current["commit"], "current_hash": current["hash"], "message": ""}
    if not os.path.isfile(os.path.join(dist, "index.html")):
        out.update(missing=True, message="v6 client not built: run `%s`" % INSTALL_COMMAND)
        return out
    try:
        with open(os.path.join(dist, RECORD_NAME), encoding="utf-8") as fh:
            record = json.load(fh)
        out["recorded_commit"] = record.get("commit")
        out["recorded_hash"] = record.get("source_hash")
    except (OSError, ValueError, AttributeError):
        pass
    if not out["recorded_hash"] or out["recorded_hash"] != current["hash"]:
        out["stale"] = True
        out["message"] = ("web/dist is older than the web sources (or has no build record): "
                          "run `%s`" % BUILD_COMMAND)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="write the web build record into a dist folder")
    ap.add_argument("dist")
    ap.add_argument("--repo", default=REPO)
    args = ap.parse_args(argv)
    record = write_record(args.dist, args.repo)
    print("web build record: commit %s, sources %s" % (record["commit"], record["source_hash"][:12]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
