#!/usr/bin/env bash
# Netloom installer. One command, safe to rerun (a rerun updates):
#
#   curl -fsSL https://hansur94.github.io/netloom/install.sh | bash
#
# macOS: installs the tools with Homebrew (KiCad, ngspice, Node, uv), a Python
#   venv, Freerouting, the web client and a login item that serves Netloom on
#   http://127.0.0.1:8765/ (scripts/install.sh does that part).
# Linux, WSL: runs Netloom in Docker (docker/compose.yml).
#
# Options (after `bash -s --` when piped, e.g. `... | bash -s -- --uninstall`):
#   --dir DIR     where the Netloom code lives   (default ~/.local/share/netloom)
#   --ref REF     branch or tag to install       (default: the newest release tag)
#   --docker      use Docker on macOS too
#   --dry-run     print what would happen, change nothing
#   --uninstall   remove Netloom (keeps your projects in ~/Netloom and your settings)
#   -y, --yes     do not ask before installing Homebrew
#
# Environment: NETLOOM_DIR, NETLOOM_REF, NETLOOM_REPO, NETLOOM_PROJECTS, NETLOOM_PORT.
set -euo pipefail

REPO_URL="${NETLOOM_REPO:-https://github.com/HanSur94/netloom.git}"
DIR="${NETLOOM_DIR:-$HOME/.local/share/netloom}"
REF="${NETLOOM_REF:-}"
PINNED_REF=""
PROJECTS="${NETLOOM_PROJECTS:-$HOME/Netloom}"
PORT="${NETLOOM_PORT:-8765}"
BIN_DIR="$HOME/.local/bin"
MODE=""
DRY=0
YES=0
UNINSTALL=0

while [ $# -gt 0 ]; do
  case "$1" in
    --dir) DIR="$2"; shift 2 ;;
    --ref) REF="$2"; PINNED_REF="$2"; shift 2 ;;
    --docker) MODE=docker; shift ;;
    --dry-run) DRY=1; shift ;;
    --uninstall) UNINSTALL=1; shift ;;
    -y|--yes) YES=1; shift ;;
    -h|--help) sed -n '2,22p' "$0" 2>/dev/null || echo "see https://github.com/HanSur94/netloom"; exit 0 ;;
    *) echo "netloom install: unknown option $1 (try --help)" >&2; exit 2 ;;
  esac
done

if [ -t 1 ]; then B=$'\033[1m'; D=$'\033[2m'; G=$'\033[32m'; R=$'\033[31m'; Y=$'\033[33m'; N=$'\033[0m'; else B=""; D=""; G=""; R=""; Y=""; N=""; fi
say()  { printf '%s==>%s %s\n' "$B" "$N" "$*"; }
note() { printf '    %s%s%s\n' "$D" "$*" "$N"; }
warn() { printf '%s!!%s  %s\n' "$Y" "$N" "$*" >&2; }
die()  { printf '%sxx%s  %s\n' "$R" "$N" "$*" >&2; exit 1; }
run()  { if [ "$DRY" = 1 ]; then note "would run: $*"; else "$@"; fi; }

# Ask a yes/no question on the terminal, also when this script comes from a pipe.
ask() {
  [ "$YES" = 1 ] && return 0
  local answer
  if [ -r /dev/tty ]; then
    printf '%s [Y/n] ' "$1" > /dev/tty
    read -r answer < /dev/tty || answer=n
  else
    return 1
  fi
  case "$answer" in ""|y|Y|yes|YES) return 0 ;; *) return 1 ;; esac
}

OS="$(uname -s)"
if [ -z "$MODE" ]; then
  case "$OS" in
    Darwin) MODE=native ;;
    Linux) MODE=docker ;;
    *) die "Netloom runs on macOS, Linux and Windows through WSL. This system is $OS." ;;
  esac
fi

compose() {
  NETLOOM_PROJECTS="$PROJECTS" NETLOOM_PORT="$PORT" docker compose -f "$DIR/docker/compose.yml" "$@"
}

# --- uninstall ---------------------------------------------------------------
if [ "$UNINSTALL" = 1 ]; then
  say "Removing Netloom"
  INSTALLED_MODE=""
  if [ -f "$DIR/.netloom-install" ]; then
    INSTALLED_MODE="$(sed -n 's/^NETLOOM_MODE=//p' "$DIR/.netloom-install")"
    PROJECTS="$(sed -n 's/^NETLOOM_PROJECTS=//p' "$DIR/.netloom-install")"
    PROJECTS="${PROJECTS:-$HOME/Netloom}"
  fi
  if [ "$OS" = Darwin ]; then
    PLIST="$HOME/Library/LaunchAgents/com.netloom.server.plist"
    if [ -f "$PLIST" ]; then
      run launchctl bootout "gui/$(id -u)/com.netloom.server" 2>/dev/null || true
      run rm -f "$PLIST"
      note "login item removed"
    fi
    for d in "$HOME/.venvs/netloom" "$HOME/.venvs/eda" "$HOME/bin/freerouting"; do
      if [ -e "$d" ]; then run rm -rf "$d"; note "removed $d"; fi
    done
  fi
  if [ "${INSTALLED_MODE:-docker}" = docker ] && command -v docker >/dev/null 2>&1 && [ -f "$DIR/docker/compose.yml" ]; then
    run compose down 2>/dev/null || true
    note "container stopped (its volumes with settings and the Claude sign-in are kept;"
    note "remove them with: docker volume rm netloom_netloom-state netloom_claude-state)"
  fi
  if [ -L "$BIN_DIR/netloom" ]; then run rm -f "$BIN_DIR/netloom"; note "removed $BIN_DIR/netloom"; fi
  if [ -d "$DIR" ]; then run rm -rf "$DIR"; note "removed $DIR"; fi
  say "${G}Netloom is removed.${N}"
  note "Kept: your projects in $PROJECTS and your settings in ~/.netloom (delete them yourself if you want)."
  [ "$OS" = Darwin ] && note "Kept: the Homebrew packages (kicad, ngspice, node, uv); remove them with brew uninstall."
  exit 0
fi

# --- prerequisites -----------------------------------------------------------
say "Installing Netloom ($MODE) into $DIR"
[ "$DRY" = 1 ] && note "dry run: nothing is changed"

if [ "$OS" = Darwin ] && ! xcode-select -p >/dev/null 2>&1; then
  warn "git needs Apple's Command Line Tools."
  run xcode-select --install || true
  die "Finish the Command Line Tools install in the dialog, then run this command again."
fi
command -v git >/dev/null 2>&1 || die "git is missing. Install git, then run this command again."

if [ "$MODE" = native ]; then
  if ! command -v brew >/dev/null 2>&1; then
    for p in /opt/homebrew/bin/brew /usr/local/bin/brew; do
      [ -x "$p" ] && eval "$("$p" shellenv)" && break
    done
  fi
  if ! command -v brew >/dev/null 2>&1; then
    warn "Netloom installs KiCad and its other tools with Homebrew, which is not installed."
    if ask "Install Homebrew now (from brew.sh; it asks for your password)?"; then
      run /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
      for p in /opt/homebrew/bin/brew /usr/local/bin/brew; do
        [ -x "$p" ] && eval "$("$p" shellenv)" && break
      done
      [ "$DRY" = 1 ] || command -v brew >/dev/null 2>&1 || die "Homebrew did not install. See https://brew.sh"
    else
      die "Install Homebrew from https://brew.sh, then run this command again."
    fi
  fi
else
  command -v docker >/dev/null 2>&1 || die "Docker is missing. Install Docker (https://docs.docker.com/engine/install/) or OrbStack, then run this command again."
  docker compose version >/dev/null 2>&1 || die "The Docker Compose plugin is missing ('docker compose version' fails)."
  docker info >/dev/null 2>&1 || die "Docker is installed but not running. Start it, then run this command again."
fi

# --- get or update the code --------------------------------------------------
export GIT_TERMINAL_PROMPT=0
# An existing checkout updates from where it came from.
if [ -d "$DIR/.git" ] && [ -z "${NETLOOM_REPO:-}" ]; then
  REPO_URL="$(git -C "$DIR" remote get-url origin 2>/dev/null || echo "$REPO_URL")"
fi
[ -n "${NETLOOM_REF:-}" ] && PINNED_REF="$NETLOOM_REF"
if [ -z "$REF" ]; then
  git ls-remote --exit-code "$REPO_URL" HEAD >/dev/null 2>&1 \
    || die "Cannot reach $REPO_URL. Check your network connection, then run this command again."
  REF="$(git ls-remote --tags --refs "$REPO_URL" 'v*' 2>/dev/null \
          | sed 's#.*refs/tags/##' | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' \
          | sort -t. -k1.2,1n -k2,2n -k3,3n | tail -1 || true)"
  if [ -z "$REF" ]; then
    REF="$(git ls-remote --symref "$REPO_URL" HEAD 2>/dev/null | sed -n 's#^ref: refs/heads/\([^[:space:]]*\).*#\1#p' || true)"
    REF="${REF:-master}"
  fi
fi

if [ -d "$DIR/.git" ]; then
  say "Updating to $REF"
  if [ "$DRY" = 0 ] && [ -n "$(git -C "$DIR" status --porcelain --untracked-files=no)" ]; then
    die "$DIR has local changes. Commit or discard them, or install somewhere else with --dir."
  fi
  OLD_HEAD="$(git -C "$DIR" rev-parse HEAD)"
  run git -C "$DIR" fetch --quiet --tags --force origin
  if git -C "$DIR" rev-parse --verify --quiet "origin/$REF" >/dev/null; then
    run git -C "$DIR" checkout --quiet -B "$REF" "origin/$REF"
  else
    run git -C "$DIR" checkout --quiet --detach "$REF"
  fi
else
  say "Downloading Netloom $REF"
  run mkdir -p "$(dirname "$DIR")"
  run git clone --quiet --filter=blob:none --branch "$REF" "$REPO_URL" "$DIR"
fi

if [ -n "${OLD_HEAD:-}" ] && [ "$DRY" = 0 ]; then
  if [ "$OLD_HEAD" != "$(git -C "$DIR" rev-parse HEAD)" ]; then
    export NETLOOM_RESTART=1
    note "updated to $(git -C "$DIR" describe --tags --always)"
  else
    note "already up to date ($(git -C "$DIR" describe --tags --always))"
  fi
fi

# --- the `netloom` command ---------------------------------------------------
run mkdir -p "$BIN_DIR"
run ln -sf "$DIR/bin/netloom" "$BIN_DIR/netloom"
run mkdir -p "$PROJECTS"
# what `netloom update` and `netloom uninstall` need to know (untracked, so updates ignore it)
if [ "$DRY" = 0 ]; then
  {
    printf 'NETLOOM_MODE=%s\nNETLOOM_PROJECTS=%s\nNETLOOM_PORT=%s\n' "$MODE" "$PROJECTS" "$PORT"
    [ -n "$PINNED_REF" ] && printf 'NETLOOM_REF=%s\n' "$PINNED_REF"
  } > "$DIR/.netloom-install"
fi

# --- install -----------------------------------------------------------------
if [ "$MODE" = native ]; then
  args=()
  [ "$DRY" = 1 ] && args+=(--dry-run)
  if [ -x "$DIR/scripts/install.sh" ]; then
    NETLOOM_PROJECTS="$PROJECTS" NETLOOM_PORT="$PORT" "$DIR/scripts/install.sh" ${args[@]+"${args[@]}"}
  else
    note "would run: $DIR/scripts/install.sh (brew bundle, Python venvs, Freerouting, web build, login item)"
  fi
else
  say "Building and starting the container (the first build downloads KiCad and takes a while)"
  run compose up -d --build
fi

URL="http://127.0.0.1:$PORT/"
echo
say "${G}Netloom is ready:${N} $B$URL$N"
note "Projects folder: $PROJECTS"
note "Update later:    netloom update   (or run this install command again)"
note "Remove:          netloom uninstall"
case ":$PATH:" in *":$BIN_DIR:"*) ;; *) note "Add $BIN_DIR to your PATH to use the netloom command." ;; esac
echo
say "Connect an agent (Settings > Agent in the app):"
if [ "$MODE" = native ]; then
  if command -v claude >/dev/null 2>&1; then
    note "Claude Code is installed: pick \"Claude (your subscription, no key)\"."
  else
    note "With a Claude subscription: install Claude Code (https://claude.com/claude-code), run 'claude' once to sign in,"
    note "then pick \"Claude (your subscription, no key)\". Or enter an OpenAI / OpenRouter key, or use Ollama or LM Studio."
  fi
else
  note "Claude subscription: docker exec -it netloom claude auth login, then pick \"Claude (your subscription, no key)\"."
  note "Or enter an OpenAI / OpenRouter key, or point it at Ollama or LM Studio."
fi
