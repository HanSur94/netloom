#!/bin/sh
# Start the v6 viewer with the in-app EDA agent wired to DeepSeek.
#
# The agent (chat mode "agent") uses OpenAI function calling, so it needs an
# OpenAI-compatible endpoint with tool support. The key lives in
# ~/.netloom-agent.env (chmod 600) and never in this repo:
#
#   DEEPSEEK_API_KEY=sk-...
#
# usage: scripts/netloom/run-viewer.sh <project-dir> [port]
set -e
ENV_FILE="${NETLOOM_AGENT_ENV:-${EDA_AGENT_ENV:-$HOME/.netloom-agent.env}}"
# from before the rename: the key file was ~/.eda-agent.env
[ -f "$ENV_FILE" ] || [ ! -f "$HOME/.eda-agent.env" ] || ENV_FILE="$HOME/.eda-agent.env"
if [ -f "$ENV_FILE" ]; then
    # shellcheck disable=SC1090
    . "$ENV_FILE"
fi
if [ -z "${DEEPSEEK_API_KEY:-}" ]; then
    # not fatal: the settings page can hold the key instead
    echo "run-viewer: no DEEPSEEK_API_KEY in $ENV_FILE — set the key in the viewer's ⚙ settings" >&2
fi
export OPENAI_API_KEY="$DEEPSEEK_API_KEY"
export OPENAI_BASE_URL="${OPENAI_BASE_URL:-https://api.deepseek.com/v1}"
export NETLOOM_AGENT_MODEL="${NETLOOM_AGENT_MODEL:-${EDA_AGENT_MODEL:-deepseek-chat}}"
# the deepagents harness only exists in the isolated venv; prefer it when present
HERE="$(dirname "$0")"
VENV="$HERE/../../.venv-deepagents/bin/python"
if [ -x "$VENV" ]; then
    exec "$VENV" "$HERE/netloom.py" "${1:-.}" "${2:-8765}"
fi
exec python3 "$HERE/netloom.py" "${1:-.}" "${2:-8765}"
