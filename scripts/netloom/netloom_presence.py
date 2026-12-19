#!/usr/bin/env python3
"""netloom_presence - show an agent's cursor in the netloom v6 editors.

Usage:
  netloom_presence.py --actor NAME --file REL --at X,Y [--note TEXT] [--port N]
  netloom_presence.py --actor NAME --leave [--port N]

Posts to the running viewer (POST /api/v1/presence). Every open v6 tab shows
a named cursor at (X, Y) mm on that design file for 20 s; call it again while
working to keep it alive, --leave to remove it. Edits made through
POST /api/v1/{sch,pcb}/commands with {"actor": NAME} are attributed to that
name automatically (change flashes + activity feed), so most agents only
need this for "I'm looking here" hints.

--port defaults to ~/.netloom/last-port. Exit codes: 0 ok | 1 viewer not
reachable or refused | 2 usage.
"""

import argparse
import json
import os
import netloom_legacy  # noqa: F401  (old EDA_* names, ~/.eda-view)
import sys
import urllib.error
import urllib.request


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--actor", required=True)
    ap.add_argument("--file", help="project-relative design file, e.g. board.kicad_pcb")
    ap.add_argument("--at", help="X,Y in mm")
    ap.add_argument("--note", default="")
    ap.add_argument("--leave", action="store_true")
    ap.add_argument("--port", type=int)
    a = ap.parse_args(argv)
    body = {"actor": a.actor}
    if a.leave:
        body["leave"] = True
    else:
        if not a.file or not a.at:
            ap.error("--file and --at are required unless --leave")
        try:
            x, y = (float(v) for v in a.at.split(","))
        except ValueError:
            ap.error("--at must be X,Y")
        body.update(file=a.file, at=[x, y], note=a.note)
    port = a.port
    if port is None:
        try:
            port = int(open(os.path.expanduser("~/.netloom/last-port")).read().strip())
        except (OSError, ValueError):
            print("no --port and no ~/.netloom/last-port", file=sys.stderr)
            return 2
    req = urllib.request.Request("http://127.0.0.1:%d/api/v1/presence" % port,
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            print(resp.read().decode())
    except (urllib.error.URLError, OSError) as exc:
        print("viewer not reachable on port %d: %s" % (port, exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
