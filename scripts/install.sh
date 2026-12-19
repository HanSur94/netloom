#!/bin/bash
# One-command Netloom install for macOS.
#
#   scripts/install.sh [--dry-run]
#
# Steps (a finished step is skipped on a rerun):
#   1. brew bundle (Brewfile: KiCad, ngspice, node, uv)
#   2. Python 3.12 venv ~/.venvs/netloom with requirements-mcp/-pdf/-dxf, and the
#      helper venv ~/.venvs/eda (skidl, kiutils, easyeda2kicad: part import, SKiDL)
#   3. Freerouting 2.5.0 jar (sha256-checked) + Adoptium JRE 25 + wrapper
#      ~/bin/freerouting/freerouting
#   4. web client build (web/dist), rebuilt when the web sources changed
#   5. ~/Netloom and a LaunchAgent (com.netloom.server) serving on port 8765,
#      restarted when this run changed anything (an update)
#   6. open http://127.0.0.1:8765/
#
# NETLOOM_PROJECTS and NETLOOM_PORT override the projects folder and the port.
# --dry-run prints these steps (and the LaunchAgent plist) and changes nothing.
# Homebrew itself is not installed here (the root install.sh offers to). Bash 3.2 compatible.
set -eu

DRY=0
case "${1:-}" in
  "") ;;
  --dry-run) DRY=1 ;;
  -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
  *) echo "usage: install.sh [--dry-run]" >&2; exit 2 ;;
esac

FR_VERSION="2.5.0"
FR_SHA256="f6f51bb02245e8e717f9359bd260cc9c5c0b1bc0acc8b7cb2cd5b8ffeb5de3c7"
FR_URL="https://github.com/freerouting/freerouting/releases/download/v$FR_VERSION/freerouting-$FR_VERSION.jar"
JRE_MAJOR="25"
PORT="${NETLOOM_PORT:-8765}"
LABEL="com.netloom.server"

REPO="$(cd "$(dirname "$0")/.." && pwd)"
VENV="$HOME/.venvs/netloom"
FR_DIR="$HOME/bin/freerouting"
FR_JAR="$FR_DIR/freerouting.jar"
FR_WRAPPER="$FR_DIR/freerouting"
JRE_DIR="$FR_DIR/jre$JRE_MAJOR"
PROJECTS="${NETLOOM_PROJECTS:-$HOME/Netloom}"
HELPER_VENV="$HOME/.venvs/eda"
CHANGED=0
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
URL="http://127.0.0.1:$PORT/"

if [ "$(uname -s)" != "Darwin" ]; then
  echo "install.sh is for macOS; on Linux use docker/ (see README)" >&2
  exit 2
fi

if ! command -v brew >/dev/null 2>&1; then
  echo "Homebrew is not installed. Install it first, then rerun this script:" >&2
  echo '  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"' >&2
  exit 1
fi
BREW_PREFIX="$(brew --prefix)"

step() { echo "==> $*"; }
skip() { echo "    skipped: $*"; }
plan() { echo "    would: $*"; }

sha256_stdin() {
  if command -v shasum >/dev/null 2>&1; then shasum -a 256 | cut -d' ' -f1; else sha256sum | cut -d' ' -f1; fi
}

sha256_of() {
  if command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | cut -d' ' -f1
  else
    sha256sum "$1" | cut -d' ' -f1
  fi
}

# Locate the java of the extracted JRE (macOS Adoptium: Contents/Home/bin/java).
find_java() {
  local c
  for c in "$JRE_DIR/Contents/Home/bin/java" "$JRE_DIR/bin/java"; do
    if [ -x "$c" ]; then echo "$c"; return 0; fi
  done
  return 1
}

# Write stdin to $1 with mode $2. Returns 1 (and leaves $1 alone) when $1 is
# already identical and, for mode 755, executable.
install_if_changed() {
  local dest="$1" mode="$2" tmp
  tmp="$(mktemp "$dest.XXXXXX")"
  cat > "$tmp"
  if [ -f "$dest" ] && cmp -s "$tmp" "$dest" && { [ "$mode" != 755 ] || [ -x "$dest" ]; }; then
    rm -f "$tmp"
    return 1
  fi
  chmod "$mode" "$tmp"
  mv -f "$tmp" "$dest"
}

wrapper_text() {
  printf '#!/bin/sh\nexec "%s" -jar "%s" "$@"\n' "$1" "$FR_JAR"
}

plist_text() {
  cat <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$VENV/bin/python</string>
    <string>$REPO/scripts/netloom/netloom.py</string>
    <string>$PROJECTS</string>
    <string>$PORT</string>
    <string>--fixed-port</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>$BREW_PREFIX/bin:$HOME/.local/bin:$HOME/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>
  <key>WorkingDirectory</key>
  <string>$REPO</string>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>StandardOutPath</key>
  <string>$HOME/Library/Logs/netloom.log</string>
  <key>StandardErrorPath</key>
  <string>$HOME/Library/Logs/netloom.log</string>
</dict>
</plist>
PLIST
}

# 1. brew bundle -------------------------------------------------------------
step "brew bundle ($REPO/Brewfile)"
if [ "$DRY" = 1 ]; then
  plan "brew bundle --file=$REPO/Brewfile"
elif brew bundle check --file="$REPO/Brewfile" >/dev/null 2>&1; then
  skip "brew bundle (all Brewfile entries installed)"
else
  brew bundle --file="$REPO/Brewfile"
fi

# 2. Python venv -------------------------------------------------------------
step "Python venv $VENV (Python 3.12; requirements-mcp, requirements-pdf, requirements-dxf)"
if [ "$DRY" = 1 ]; then
  plan "uv venv --python 3.12 $VENV"
  plan "uv pip install --python $VENV/bin/python -r requirements-mcp.txt -r requirements-pdf.txt -r requirements-dxf.txt"
else
  # The marker holds a hash of the requirement files and is written only after
  # the install succeeded: a rerun skips when nothing changed, installs again
  # after a failed run or when an update changed the requirements.
  DEPS_HASH="$(cat "$REPO/requirements-mcp.txt" "$REPO/requirements-pdf.txt" "$REPO/requirements-dxf.txt" | sha256_stdin)"
  if [ -x "$VENV/bin/python" ] && [ "$(cat "$VENV/.deps-installed" 2>/dev/null)" = "$DEPS_HASH" ]; then
    skip "Python venv ($VENV exists, requirements unchanged)"
  else
    [ -x "$VENV/bin/python" ] || uv venv --python 3.12 "$VENV"
    uv pip install --python "$VENV/bin/python" \
      -r "$REPO/requirements-mcp.txt" -r "$REPO/requirements-pdf.txt" -r "$REPO/requirements-dxf.txt"
    echo "$DEPS_HASH" > "$VENV/.deps-installed"
    CHANGED=1
  fi
fi

step "helper venv $HELPER_VENV (skidl, kiutils, easyeda2kicad)"
if [ "$DRY" = 1 ]; then
  plan "uv venv --python 3.12 $HELPER_VENV && uv pip install skidl kiutils easyeda2kicad"
elif [ -x "$HELPER_VENV/bin/python" ] && "$HELPER_VENV/bin/python" -c "import skidl, kiutils, easyeda2kicad" >/dev/null 2>&1; then
  skip "helper venv ($HELPER_VENV has skidl, kiutils, easyeda2kicad)"
else
  [ -x "$HELPER_VENV/bin/python" ] || uv venv --python 3.12 "$HELPER_VENV"
  uv pip install --python "$HELPER_VENV/bin/python" skidl kiutils easyeda2kicad
fi

# 3. Freerouting -------------------------------------------------------------
step "Freerouting $FR_VERSION (sha256 $FR_SHA256) + JRE $JRE_MAJOR + wrapper in $FR_DIR"
if [ "$DRY" = 1 ]; then
  plan "download $FR_URL -> $FR_JAR (verify sha256)"
  plan "download Adoptium JRE $JRE_MAJOR for $(uname -m) -> $JRE_DIR"
  plan "write wrapper $FR_WRAPPER"
else
  mkdir -p "$FR_DIR"
  if [ -f "$FR_JAR" ] && [ "$(sha256_of "$FR_JAR")" = "$FR_SHA256" ]; then
    skip "Freerouting jar ($FR_JAR, sha256 ok)"
  else
    tmpjar="$(mktemp "$FR_DIR/.freerouting.jar.XXXXXX")"
    if ! curl -fsSL -o "$tmpjar" "$FR_URL"; then
      rm -f "$tmpjar"; echo "download failed: $FR_URL" >&2; exit 1
    fi
    if [ "$(sha256_of "$tmpjar")" != "$FR_SHA256" ]; then
      rm -f "$tmpjar"
      echo "sha256 mismatch for $FR_URL (expected $FR_SHA256); jar discarded" >&2
      exit 1
    fi
    mv -f "$tmpjar" "$FR_JAR"
  fi

  if find_java >/dev/null; then
    skip "JRE ($JRE_DIR)"
  else
    case "$(uname -m)" in
      arm64|aarch64) JRE_ARCH="aarch64" ;;
      *) JRE_ARCH="x64" ;;
    esac
    JRE_URL="https://api.adoptium.net/v3/binary/latest/$JRE_MAJOR/ga/mac/$JRE_ARCH/jre/hotspot/normal/eclipse"
    tmpdir="$(mktemp -d "$FR_DIR/.jre.XXXXXX")"
    mkdir "$tmpdir/x"
    if ! curl -fsSL -o "$tmpdir/jre.tar.gz" "$JRE_URL" \
       || ! tar -xzf "$tmpdir/jre.tar.gz" -C "$tmpdir/x" --strip-components=1; then
      rm -rf "$tmpdir"; echo "JRE download/extract failed: $JRE_URL" >&2; exit 1
    fi
    rm -rf "$JRE_DIR"
    mv "$tmpdir/x" "$JRE_DIR"
    rm -rf "$tmpdir"
    find_java >/dev/null || { echo "no java found in $JRE_DIR" >&2; exit 1; }
  fi

  JAVA="$(find_java)"
  if wrapper_text "$JAVA" | install_if_changed "$FR_WRAPPER" 755; then
    echo "    wrote wrapper $FR_WRAPPER"
  else
    skip "wrapper ($FR_WRAPPER unchanged)"
  fi
fi

# 4. web build ---------------------------------------------------------------
step "web build ($REPO/web)"
if [ "$DRY" = 1 ]; then
  plan "npm --prefix $REPO/web ci && npm --prefix $REPO/web run build"
elif [ -f "$REPO/web/dist/index.html" ] && "$VENV/bin/python" -c '
import sys; sys.path.insert(0, sys.argv[1] + "/scripts/netloom")
import web_build; r = web_build.check(sys.argv[1] + "/web/dist")
sys.exit(1 if r["stale"] or r["missing"] else 0)' "$REPO"; then
  skip "web build (web/dist matches the web sources)"
else
  npm --prefix "$REPO/web" ci
  npm --prefix "$REPO/web" run build
  CHANGED=1
fi

# 5. projects folder + LaunchAgent ------------------------------------------
step "LaunchAgent $LABEL on port $PORT (projects in $PROJECTS)"
if [ "$DRY" = 1 ]; then
  plan "mkdir -p $PROJECTS (an empty one gets the examples rc_led and blinker555)"
  plan "write $PLIST:"
  plist_text
  plan "launchctl bootstrap gui/<uid> $PLIST"
else
  mkdir -p "$PROJECTS" "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
  # an empty projects folder gets two examples to look at, as the container does
  if [ -z "$(ls -A "$PROJECTS" 2>/dev/null)" ]; then
    for ex in samples/rc_led demos/blinker555; do
      if [ -d "$REPO/$ex" ]; then
        cp -R "$REPO/$ex" "$PROJECTS/${ex##*/}"
        echo "    copied the example ${ex##*/} into $PROJECTS"
      fi
    done
  fi
  DOMAIN="gui/$(id -u)"
  if plist_text | install_if_changed "$PLIST" 644; then
    launchctl bootout "$DOMAIN/$LABEL" >/dev/null 2>&1 || true
    launchctl bootstrap "$DOMAIN" "$PLIST"
  elif launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; then
    if [ "$CHANGED" = 1 ] || [ -n "${NETLOOM_RESTART:-}" ]; then
      launchctl kickstart -k "$DOMAIN/$LABEL"
      echo "    restarted $LABEL (code or dependencies changed)"
    else
      skip "LaunchAgent ($PLIST unchanged and loaded)"
    fi
  else
    launchctl bootstrap "$DOMAIN" "$PLIST"
  fi
fi

# 6. open the browser --------------------------------------------------------
step "open $URL"
if [ "$DRY" = 1 ]; then
  plan "open $URL"
else
  # the server needs a moment after a (re)start
  up=0
  for _ in $(seq 1 30); do
    if curl -fsS -o /dev/null --max-time 2 "$URL" 2>/dev/null; then up=1; break; fi
    sleep 1
  done
  if [ "$up" = 0 ]; then
    echo "Netloom did not answer on $URL within 30 s. See $HOME/Library/Logs/netloom.log" >&2
    exit 1
  fi
  if [ -n "${NETLOOM_NO_OPEN:-}" ]; then
    skip "open (NETLOOM_NO_OPEN is set)"
  else
    open "$URL"
  fi
fi
