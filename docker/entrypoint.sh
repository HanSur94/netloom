#!/bin/sh
# Netloom listens on 127.0.0.1 only; socat makes it reachable through the published port.
set -e
ROOT=/projects
first_project() { ls -d "$ROOT"/*/ 2>/dev/null | head -1; }
if [ -z "$(first_project)" ]; then
  # no project folder yet: a sample to look at
  cp -r /opt/netloom/samples/rc_led "$ROOT/rc_led" || {
    echo "netloom: cannot write to $ROOT. Make the projects folder on the host writable for the container's user (uid $(id -u))." >&2
    exit 1
  }
fi
PROJECT="${NETLOOM_PROJECT:-$(first_project)}"
if [ -z "$PROJECT" ] || [ ! -d "$PROJECT" ]; then
  echo "netloom: no project folder found in $ROOT" >&2
  exit 1
fi
# history and snapshots commit under this name unless the project says otherwise
git config --global user.name >/dev/null 2>&1 || git config --global user.name "${NETLOOM_GIT_NAME:-Netloom}"
git config --global user.email >/dev/null 2>&1 || git config --global user.email "${NETLOOM_GIT_EMAIL:-netloom@localhost}"
socat TCP-LISTEN:8765,fork,reuseaddr TCP:127.0.0.1:8766 &
exec python3 /opt/netloom/scripts/netloom/netloom.py "$PROJECT" 8766
