#!/bin/zsh
set -eu
unsetopt BG_NICE
cd "$(dirname "$0")"
if [[ ! -x .venv/bin/python ]]; then
    python3 -m venv .venv
fi
if ! .venv/bin/python -c 'import anthropic, playwright, pydantic, pypdf, requests, yaml' >/dev/null 2>&1; then
    .venv/bin/python -m pip install -r requirements.txt
fi
if ! .venv/bin/python -c 'from pathlib import Path
from playwright.sync_api import sync_playwright
with sync_playwright() as playwright:
    raise SystemExit(not Path(playwright.chromium.executable_path).is_file())
'; then
    .venv/bin/python -m playwright install chromium
fi
if [[ ! -x frontend/node_modules/.bin/next ]]; then
    npm --prefix frontend ci --no-audit --no-fund
fi

jobbot_portfile="$(mktemp)"
jobbot_api_pid=""
jobbot_next_pid=""
cleanup() {
    [[ -z "$jobbot_next_pid" ]] || kill "$jobbot_next_pid" 2>/dev/null || true
    [[ -z "$jobbot_api_pid" ]] || kill "$jobbot_api_pid" 2>/dev/null || true
    rm -f "$jobbot_portfile"
}
trap cleanup EXIT
trap 'exit 130' INT TERM
.venv/bin/python -m jobbot.local_api "$jobbot_portfile" &
jobbot_api_pid=$!
for _ in {1..100}; do
    [[ ! -s "$jobbot_portfile" ]] || break
    kill -0 "$jobbot_api_pid" 2>/dev/null || exit 1
    sleep 0.1
done
[[ -s "$jobbot_portfile" ]] || { echo "Python API did not start." >&2; exit 1; }
export JOBBOT_LOCAL_WORKSPACE="${JOBBOT_LOCAL_WORKSPACE:-0}"
export JOBBOT_PYTHON_API="http://127.0.0.1:$(cat "$jobbot_portfile")"
echo "Job Search · http://localhost:3000"
cd frontend
./node_modules/.bin/next dev --hostname 127.0.0.1 &
jobbot_next_pid=$!
wait "$jobbot_next_pid"
