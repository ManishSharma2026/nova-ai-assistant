#!/usr/bin/env bash
# Nova launcher.  ./run.sh [check|chat|voice|phone|brief|local]
set -euo pipefail
cd "$(dirname "$0")"

if [ -f .env ]; then
  set -a; source .env; set +a
else
  echo "⚠️  No .env file. Copy .env.example and fill it in."; exit 1
fi

# Use the venv if there is one, otherwise whatever python is on PATH.
if [ -x "venv/bin/python" ]; then PY="venv/bin/python"; else PY="python3"; fi

case "${1:-check}" in
  check)  exec "$PY" doctor.py ;;
  chat)   exec "$PY" brain.py ;;            # text only, no mic
  voice)  exec "$PY" nova.py ;;             # full voice loop
  phone)  exec "$PY" server.py ;;           # HTTP + phone page
  agent)  exec "$PY" mac_agent.py ;;        # drains Mac-only actions
  local)  exec "$PY" ensure_local.py ;;     # make the Ollama floor real
  brief)  exec "$PY" scheduler.py "${2:-morning}" ;;
  seed)   exec "$PY" seed_memory.py ;;
  auth)   exec "$PY" google_auth.py ;;
  *)
    echo "usage: ./run.sh [check|chat|voice|phone|agent|local|brief|seed|auth]"
    exit 1 ;;
esac
